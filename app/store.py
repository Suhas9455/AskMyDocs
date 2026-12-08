import atexit
import logging

from langchain_qdrant import QdrantVectorStore
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, FieldCondition, Filter, MatchValue, VectorParams

from . import config

log = logging.getLogger("document-search")

_client: QdrantClient | None = None


def get_client() -> QdrantClient:
    """One shared client per process (embedded Qdrant allows only one)."""
    global _client
    if _client is None:
        if config.QDRANT_URL:
            _client = QdrantClient(url=config.QDRANT_URL)
        else:
            _client = QdrantClient(path=config.QDRANT_PATH)  # embedded: no server needed
            atexit.register(_client.close)  # clean shutdown, avoids a harmless traceback on exit
    return _client


def ensure_collection(client: QdrantClient, embeddings, reset: bool = False) -> None:
    name = config.COLLECTION
    if reset and client.collection_exists(name):
        client.delete_collection(name)
    dim = len(embeddings.embed_query("dimension probe"))
    if client.collection_exists(name):
        existing = client.get_collection(name).config.params.vectors.size
        if existing != dim:
            raise RuntimeError(
                f"Collection '{name}' has vector size {existing} but the embedding model produces {dim}. "
                "Re-run ingestion with --reset."
            )
        return
    client.create_collection(name, vectors_config=VectorParams(size=dim, distance=Distance.COSINE))


def get_store(client: QdrantClient, embeddings) -> QdrantVectorStore:
    return QdrantVectorStore(client=client, collection_name=config.COLLECTION, embedding=embeddings)


def _scroll(client: QdrantClient, flt: Filter | None = None):
    offset = None
    while True:
        points, offset = client.scroll(
            config.COLLECTION, scroll_filter=flt, limit=256, offset=offset, with_payload=True, with_vectors=False
        )
        yield from points
        if offset is None:
            break


def list_documents(client: QdrantClient) -> dict[str, dict]:
    docs: dict[str, dict] = {}
    if not client.collection_exists(config.COLLECTION):
        return docs
    for p in _scroll(client):
        m = p.payload.get("metadata", {})
        d = docs.setdefault(m.get("source", "?"), {"chunks": 0, "pages": set()})
        d["chunks"] += 1
        d["pages"].add(m.get("page"))
    return {k: {"chunks": v["chunks"], "pages": len(v["pages"])} for k, v in sorted(docs.items())}


def get_document_chunks(client: QdrantClient, source: str) -> list[tuple[int, str]]:
    """All chunks of one document in reading order, as (page, text)."""
    flt = Filter(must=[FieldCondition(key="metadata.source", match=MatchValue(value=source))])
    rows = []
    for p in _scroll(client, flt):
        m = p.payload.get("metadata", {})
        rows.append((m.get("order", 0), m.get("page", 0), p.payload.get("page_content", "")))
    rows.sort(key=lambda r: r[0])
    return [(pg, txt) for _, pg, txt in rows]

def find_documents_by_phrase(
    client: QdrantClient,
    phrase: str,
) -> dict[str, list[tuple[int, str]]]:
    """
    Find documents containing a phrase in their indexed text.

    Returns:
        {
            "document.pdf": [
                (page_number, matching_snippet),
                ...
            ]
        }
    """
    phrase = phrase.strip().casefold()
    if not phrase or not client.collection_exists(config.COLLECTION):
        return {}

    matches: dict[str, list[tuple[int, str]]] = {}

    for point in _scroll(client):
        payload = point.payload or {}
        metadata = payload.get("metadata", {})
        source = metadata.get("source")

        if not source:
            continue

        content = payload.get("page_content", "")
        if not content:
            continue

        content_lower = content.casefold()
        index = content_lower.find(phrase)

        if index == -1:
            continue

        source = metadata.get("source")
        if not source:
            continue

        start = max(0, index - 120)
        end = min(len(content), index + len(phrase) + 180)

        snippet = " ".join(content[start:end].split())

        log.warning(
            "PHRASE MATCH: term=%r source=%r page=%r snippet=%r",
            phrase,
            source,
            metadata.get("page"),
            snippet,
        )
        

        page = metadata.get("page", 0)
        matches.setdefault(source, []).append((page, snippet))

    return matches

