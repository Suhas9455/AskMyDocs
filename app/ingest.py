# """Ingest PDFs into Qdrant.

# Usage:
#     python -m app.ingest                # add/refresh all PDFs in PDF_DIR
#     python -m app.ingest --reset        # wipe this embedding model's collection first (do this after upgrades)

# What it does per PDF:
#   * extracts text per page with PyMuPDF, dropping repeated headers/footers (they pollute every chunk)
#   * detects tables and keeps each as a Markdown chunk with its header row repeated, so numbers stay with their columns
#   * splits prose into ~1000-character overlapping chunks; stores source, page, kind, order metadata
# Re-running is safe: a file's old chunks are deleted before re-adding, and chunk IDs are deterministic.
# """
# import argparse
# import re
# import uuid
# from collections import Counter
# from pathlib import Path

# import warnings

# warnings.filterwarnings("ignore", category=FutureWarning)
# import fitz  # PyMuPDF
# from langchain_core.documents import Document
# from langchain_text_splitters import RecursiveCharacterTextSplitter
# from qdrant_client.models import FieldCondition, Filter, FilterSelector, MatchValue

# from . import config
# from .models import get_embeddings, preflight
# from .store import ensure_collection, get_client, get_store

# TABLE_CHUNK_CHARS = 1200


# def clean(text: str) -> str:
#     text = re.sub(r"-\n(\w)", r"\1", text)      # re-join words hyphenated across lines
#     text = re.sub(r"[ \t]+", " ", text)
#     text = re.sub(r"\n{3,}", "\n\n", text)
#     return text.strip()


# COL_GAP = 7  # points of horizontal gap that separates two table columns (normal word space is ~3)


# def _row_cells(words, row_bbox) -> list[tuple[float, str]]:
#     """Rebuild one table row from word positions: [(x0, text), ...] left to right (keeps spaces, handles wrapping)."""
#     rb = fitz.Rect(row_bbox)
#     ws = [w for w in words
#           if rb.x0 - 1 <= (w[0] + w[2]) / 2 <= rb.x1 + 1 and rb.y0 - 1 <= (w[1] + w[3]) / 2 <= rb.y1 + 1]
#     ws.sort(key=lambda w: w[0])
#     clusters: list[list] = []
#     for w in ws:
#         if clusters and w[0] - clusters[-1][1] <= COL_GAP:
#             clusters[-1][1] = max(clusters[-1][1], w[2])
#             clusters[-1][2].append(w)
#         else:
#             clusters.append([w[0], w[2], [w]])
#     cells = []
#     for x0, _, cw in clusters:
#         cw.sort(key=lambda w: w[1])
#         lines, last_y = [], None
#         for w in cw:  # group words into visual lines (same y), then read each line left to right
#             if last_y is None or abs(w[1] - last_y) > 3:
#                 lines.append([])
#                 last_y = w[1]
#             lines[-1].append(w)
#         text = " ".join(w[4] for ln in lines for w in sorted(ln, key=lambda w: w[0]))
#         cells.append((x0, text))
#     return cells


# def table_to_docs(words, table, source: str, page: int, headers: dict) -> list[Document]:
#     """One table -> Markdown chunk(s) with the header row repeated in each.

#     `headers` remembers the last real header per column-count so a table that continues on the next page
#     (no header row of its own) still gets the right column names.
#     """
#     raw = [c for c in (_row_cells(words, r.bbox) for r in table.rows) if c]
#     if not raw:
#         return []
#     ncol = max(set(len(c) for c in raw), key=[len(c) for c in raw].count)  # most common column count
#     rows: list[list[tuple[float, str]]] = []
#     for cells in raw:
#         if rows:
#             prev_text = " ".join(t for _, t in rows[-1])
#             # find_tables rows can overlap, so the same wrapped line shows up twice: drop pure repeats
#             if any(len(t) >= 6 for _, t in cells) and all(t in prev_text for _, t in cells):
#                 continue
#         # a wrapped line that find_tables split into its own row: fold it into the row above
#         if rows and len(cells) < ncol and all(
#             any(abs(x - px) < 25 for px, _ in rows[-1]) for x, _ in cells
#         ):
#             prev = [list(c) for c in rows[-1]]
#             for x, t in cells:
#                 j = min(range(len(prev)), key=lambda k: abs(prev[k][0] - x))
#                 if t not in prev[j][1]:
#                     prev[j][1] = (prev[j][1] + " " + t).strip()
#             rows[-1] = [tuple(c) for c in prev]
#         else:
#             rows.append(cells)
#     grid = [[t for _, t in r] for r in rows]
#     n = max(len(r) for r in grid)
#     if len(grid) < 2 or n < 2:
#         return []
#     grid = [r + [""] * (n - len(r)) for r in grid]

#     first = grid[0]
#     numeric = lambda c: bool(re.fullmatch(r"[\d.,]+", c.strip()))
#     ordinal = lambda c: bool(re.match(r"^\d+(\.\d+)*\.?\s", c.strip()))  # "2. User Interface" is data, not a header
#     if not any(numeric(c) or ordinal(c) for c in first if c):  # first row looks like a header
#         header, data = first, grid[1:]
#         headers[n] = header
#     elif n in headers:                                    # continuation of an earlier table
#         header, data = headers[n], grid
#     else:
#         header, data = [f"col{i + 1}" for i in range(n)], grid

#     md = lambda r: "| " + " | ".join(c.replace("|", "/") for c in r) + " |"
#     head = md(header) + "\n" + md(["---"] * n)
#     cols = ", ".join(c for c in header if c)
#     groups, cur, size = [], [], 0
#     for r in data:
#         line = md(r)
#         if cur and size + len(line) > TABLE_CHUNK_CHARS:
#             groups.append(cur)
#             cur, size = [], 0
#         cur.append(line)
#         size += len(line) + 1
#     if cur:
#         groups.append(cur)
#     return [
#         Document(
#             page_content=f"Table from {source}, page {page} (columns: {cols}):\n{head}\n" + "\n".join(g),
#             metadata={"source": source, "page": page, "kind": "table"},
#         )
#         for g in groups
#     ]


# def load_pdf(path: Path) -> list[Document]:
#     """Documents in reading order: prose segments (kind=text) and table chunks (kind=table)."""
#     pdf = fitz.open(str(path))
#     pages = []
#     all_words = {}
#     headers: dict = {}
#     for pno, page in enumerate(pdf, 1):
#         try:
#             tables = list(page.find_tables().tables)
#         except Exception:
#             tables = []
#         boxes = [fitz.Rect(t.bbox) for t in tables]
#         blocks = []
#         for b in page.get_text("blocks"):
#             if b[6] != 0:  # skip images
#                 continue
#             r = fitz.Rect(b[:4])
#             if any(fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) in box for box in boxes):
#                 continue  # this text belongs to a table; the table chunk covers it
#             text = b[4].strip()
#             if text:
#                 blocks.append((r.y0, text))
#         pages.append((pno, blocks, tables))
#         all_words[pno] = page.get_text("words")
#     pdf.close()

#     # drop headers/footers that repeat on most pages
#     repeated = set()
#     if len(pages) >= 4:
#         counts = Counter(clean(t) for _, blocks, _ in pages for t in {t for _, t in blocks})
#         repeated = {t for t, n in counts.items() if n >= max(3, 0.5 * len(pages))}

#     docs: list[Document] = []
#     for pno, blocks, tables in pages:
#         items = [(y, "text", t) for y, t in blocks if clean(t) not in repeated]
#         items += [(t.bbox[1], "table", t) for t in tables]
#         items.sort(key=lambda x: x[0])
#         buf: list[str] = []

#         def flush():
#             text = clean("\n".join(buf))
#             if len(text) >= 20:
#                 docs.append(Document(page_content=text, metadata={"source": path.name, "page": pno, "kind": "text"}))
#             buf.clear()

#         for _, kind, payload in items:
#             if kind == "text":
#                 buf.append(payload)
#             else:
#                 flush()
#                 docs.extend(table_to_docs(all_words[pno], payload, path.name, pno, headers))
#         flush()
#     return docs


# def main() -> None:
#     ap = argparse.ArgumentParser()
#     ap.add_argument("--dir", default=config.PDF_DIR)
#     ap.add_argument("--reset", action="store_true")
#     args = ap.parse_args()

#     preflight()
#     print(f"Embeddings: {config.EMBEDDING_PROVIDER}/{config.EMBEDDING_MODEL}  ->  collection '{config.COLLECTION}'")
#     embeddings = get_embeddings()
#     client = get_client()
#     ensure_collection(client, embeddings, reset=args.reset)
#     store = get_store(client, embeddings)
#     splitter = RecursiveCharacterTextSplitter(
#         chunk_size=config.CHUNK_SIZE,
#         chunk_overlap=config.CHUNK_OVERLAP,
#         separators=["\n\n", "\n", ". ", " ", ""],
#     )

#     pdfs = sorted(Path(args.dir).glob("*.pdf"))
#     if not pdfs:
#         print(f"No PDFs found in {args.dir}")
#         return

#     total = 0
#     for pdf in pdfs:
#         segments = load_pdf(pdf)
#         if not segments:
#             print(f"[WARN] {pdf.name}: no extractable text (scanned PDF? needs OCR) - skipped")
#             continue
#         chunks: list[Document] = []
#         for seg in segments:
#             chunks.extend([seg] if seg.metadata["kind"] == "table" else splitter.split_documents([seg]))
#         ids = []
#         for i, c in enumerate(chunks):
#             c.metadata["order"] = i
#             c.metadata["chunk"] = i
#             ids.append(str(uuid.uuid5(uuid.NAMESPACE_URL, f"{pdf.name}:{c.metadata['page']}:{i}")))
#         client.delete(
#             config.COLLECTION,
#             points_selector=FilterSelector(
#                 filter=Filter(must=[FieldCondition(key="metadata.source", match=MatchValue(value=pdf.name))])
#             ),
#         )
#         store.add_documents(chunks, ids=ids)
#         n_tables = sum(1 for c in chunks if c.metadata["kind"] == "table")
#         total += len(chunks)
#         print(f"[OK] {pdf.name}: {len({c.metadata['page'] for c in chunks})} pages -> {len(chunks)} chunks ({n_tables} table chunks)")
#     print(f"Done. {total} chunks indexed from {len(pdfs)} files.")


# if __name__ == "__main__":
#     main()



"""Ingest PDFs into Qdrant.

Usage:
    python -m app.ingest                # add/refresh all PDFs in PDF_DIR
    python -m app.ingest --reset        # wipe this embedding model's collection first (do this after upgrades)

What it does per PDF:
  * extracts text per page with PyMuPDF, dropping repeated headers/footers (they pollute every chunk)
  * detects tables and keeps each as a Markdown chunk with its header row repeated, so numbers stay with their columns
  * splits prose into ~1000-character overlapping chunks; stores source, page, kind, order metadata
Re-running is safe: a file's old chunks are deleted before re-adding, and chunk IDs are deterministic.
"""
import argparse
import re
import uuid
from collections import Counter
from pathlib import Path

import warnings

warnings.filterwarnings("ignore", category=FutureWarning)
import fitz  # PyMuPDF
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from qdrant_client.models import FieldCondition, Filter, FilterSelector, MatchValue

from . import config
from .models import get_embeddings, preflight
from .store import ensure_collection, get_client, get_store

TABLE_CHUNK_CHARS = 1200
PAGE_NO_RE = re.compile(r"(page\s*)?\d{1,4}(\s*(of|/)\s*\d{1,4})?", re.I)  # "59", "Page 5", "5 / 172"


def clean(text: str) -> str:
    text = re.sub(r"-\n(\w)", r"\1", text)      # re-join words hyphenated across lines
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


COL_GAP = 7  # points of horizontal gap that separates two table columns (normal word space is ~3)


def _row_cells(words, row_bbox) -> list[tuple[float, str]]:
    """Rebuild one table row from word positions: [(x0, text), ...] left to right (keeps spaces, handles wrapping)."""
    rb = fitz.Rect(row_bbox)
    ws = [w for w in words
          if rb.x0 - 1 <= (w[0] + w[2]) / 2 <= rb.x1 + 1 and rb.y0 - 1 <= (w[1] + w[3]) / 2 <= rb.y1 + 1]
    ws.sort(key=lambda w: w[0])
    clusters: list[list] = []
    for w in ws:
        if clusters and w[0] - clusters[-1][1] <= COL_GAP:
            clusters[-1][1] = max(clusters[-1][1], w[2])
            clusters[-1][2].append(w)
        else:
            clusters.append([w[0], w[2], [w]])
    cells = []
    for x0, _, cw in clusters:
        cw.sort(key=lambda w: w[1])
        lines, last_y = [], None
        for w in cw:  # group words into visual lines (same y), then read each line left to right
            if last_y is None or abs(w[1] - last_y) > 3:
                lines.append([])
                last_y = w[1]
            lines[-1].append(w)
        text = " ".join(w[4] for ln in lines for w in sorted(ln, key=lambda w: w[0]))
        cells.append((x0, text))
    return cells


def table_to_docs(words, table, source: str, page: int, headers: dict) -> list[Document]:
    """One table -> Markdown chunk(s) with the header row repeated in each.

    `headers` remembers the last real header per column-count so a table that continues on the next page
    (no header row of its own) still gets the right column names.
    """
    raw = [c for c in (_row_cells(words, r.bbox) for r in table.rows) if c]
    if not raw:
        return []
    ncol = max(set(len(c) for c in raw), key=[len(c) for c in raw].count)  # most common column count
    rows: list[list[tuple[float, str]]] = []
    for cells in raw:
        if rows:
            prev_text = " ".join(t for _, t in rows[-1])
            # find_tables rows can overlap, so the same wrapped line shows up twice: drop pure repeats
            if any(len(t) >= 6 for _, t in cells) and all(t in prev_text for _, t in cells):
                continue
        # a wrapped line that find_tables split into its own row: fold it into the row above
        if rows and len(cells) < ncol and all(
            any(abs(x - px) < 25 for px, _ in rows[-1]) for x, _ in cells
        ):
            prev = [list(c) for c in rows[-1]]
            for x, t in cells:
                j = min(range(len(prev)), key=lambda k: abs(prev[k][0] - x))
                if t not in prev[j][1]:
                    prev[j][1] = (prev[j][1] + " " + t).strip()
            rows[-1] = [tuple(c) for c in prev]
        else:
            rows.append(cells)
    grid = [[t for _, t in r] for r in rows]
    n = max(len(r) for r in grid)
    if len(grid) < 2 or n < 2:
        return []
    grid = [r + [""] * (n - len(r)) for r in grid]

    first = grid[0]
    numeric = lambda c: bool(re.fullmatch(r"[\d.,]+", c.strip()))
    ordinal = lambda c: bool(re.match(r"^\d+(\.\d+)*\.?\s", c.strip()))  # "2. User Interface" is data, not a header
    if not any(numeric(c) or ordinal(c) for c in first if c):  # first row looks like a header
        header, data = first, grid[1:]
        headers[n] = header
    elif n in headers:                                    # continuation of an earlier table
        header, data = headers[n], grid
    else:
        header, data = [f"col{i + 1}" for i in range(n)], grid

    md = lambda r: "| " + " | ".join(c.replace("|", "/") for c in r) + " |"
    head = md(header) + "\n" + md(["---"] * n)
    cols = ", ".join(c for c in header if c)
    groups, cur, size = [], [], 0
    for r in data:
        line = md(r)
        if cur and size + len(line) > TABLE_CHUNK_CHARS:
            groups.append(cur)
            cur, size = [], 0
        cur.append(line)
        size += len(line) + 1
    if cur:
        groups.append(cur)
    return [
        Document(
            page_content=f"Table from {source}, page {page} (columns: {cols}):\n{head}\n" + "\n".join(g),
            metadata={"source": source, "page": page, "kind": "table"},
        )
        for g in groups
    ]


def load_pdf(path: Path) -> list[Document]:
    """Documents in reading order: prose segments (kind=text) and table chunks (kind=table)."""
    pdf = fitz.open(str(path))
    pages = []
    all_words = {}
    headers: dict = {}
    for pno, page in enumerate(pdf, 1):
        try:
            tables = list(page.find_tables().tables)
        except Exception:
            tables = []
        boxes = [fitz.Rect(t.bbox) for t in tables]
        blocks = []
        for b in page.get_text("blocks"):
            if b[6] != 0:  # skip images
                continue
            r = fitz.Rect(b[:4])
            if any(fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) in box for box in boxes):
                continue  # this text belongs to a table; the table chunk covers it
            text = b[4].strip()
            if text and not PAGE_NO_RE.fullmatch(text):  # skip bare page numbers
                blocks.append((r.y0, text))
        pages.append((pno, blocks, tables))
        all_words[pno] = page.get_text("words")
    pdf.close()

    # drop headers/footers that repeat on most pages
    repeated = set()
    if len(pages) >= 4:
        counts = Counter(clean(t) for _, blocks, _ in pages for t in {t for _, t in blocks})
        repeated = {t for t, n in counts.items() if n >= max(3, 0.5 * len(pages))}

    docs: list[Document] = []
    for pno, blocks, tables in pages:
        items = [(y, "text", t) for y, t in blocks if clean(t) not in repeated]
        items += [(t.bbox[1], "table", t) for t in tables]
        items.sort(key=lambda x: x[0])
        buf: list[str] = []

        def flush():
            text = clean("\n".join(buf))
            if len(text) >= 20:
                docs.append(Document(page_content=text, metadata={"source": path.name, "page": pno, "kind": "text"}))
            buf.clear()

        for _, kind, payload in items:
            if kind == "text":
                buf.append(payload)
            else:
                flush()
                docs.extend(table_to_docs(all_words[pno], payload, path.name, pno, headers))
        flush()
    return docs


def make_splitter() -> RecursiveCharacterTextSplitter:
    return RecursiveCharacterTextSplitter(
        chunk_size=config.CHUNK_SIZE,
        chunk_overlap=config.CHUNK_OVERLAP,
        separators=["\n\n", "\n", ". ", " ", ""],
    )


def ingest_file(pdf: Path, client, store, splitter) -> tuple[int, int, int]:
    """Index one PDF, replacing its old chunks. Returns (pages, chunks, table_chunks).

    Raises ValueError if the PDF has no extractable text (scanned PDF).
    """
    segments = load_pdf(pdf)
    if not segments:
        raise ValueError("no extractable text (scanned PDF? needs OCR)")
    chunks: list[Document] = []
    for seg in segments:
        chunks.extend([seg] if seg.metadata["kind"] == "table" else splitter.split_documents([seg]))
    ids = []
    for i, c in enumerate(chunks):
        c.metadata["order"] = i
        c.metadata["chunk"] = i
        ids.append(str(uuid.uuid5(uuid.NAMESPACE_URL, f"{pdf.name}:{c.metadata['page']}:{i}")))
    client.delete(
        config.COLLECTION,
        points_selector=FilterSelector(
            filter=Filter(must=[FieldCondition(key="metadata.source", match=MatchValue(value=pdf.name))])
        ),
    )
    store.add_documents(chunks, ids=ids)
    n_tables = sum(1 for c in chunks if c.metadata["kind"] == "table")
    return len({c.metadata["page"] for c in chunks}), len(chunks), n_tables


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=config.PDF_DIR)
    ap.add_argument("--reset", action="store_true")
    args = ap.parse_args()

    preflight()
    print(f"Embeddings: {config.EMBEDDING_PROVIDER}/{config.EMBEDDING_MODEL}  ->  collection '{config.COLLECTION}'")
    embeddings = get_embeddings()
    client = get_client()
    ensure_collection(client, embeddings, reset=args.reset)
    store = get_store(client, embeddings)
    splitter = make_splitter()

    pdfs = sorted(Path(args.dir).glob("*.pdf"))
    if not pdfs:
        print(f"No PDFs found in {args.dir}")
        return

    total = 0
    for pdf in pdfs:
        try:
            pages, n, n_tables = ingest_file(pdf, client, store, splitter)
        except ValueError as e:
            print(f"[WARN] {pdf.name}: {e} - skipped")
            continue
        total += n
        print(f"[OK] {pdf.name}: {pages} pages -> {n} chunks ({n_tables} table chunks)")
    print(f"Done. {total} chunks indexed from {len(pdfs)} files.")


if __name__ == "__main__":
    main()