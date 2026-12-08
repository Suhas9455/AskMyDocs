"""Admin API (mounted at /admin): login, upload PDFs, index / re-index, delete, job status.

Runs inside the API process on purpose: embedded Qdrant allows only one process, so indexing from here
means you no longer have to stop the API to ingest.
"""
import hmac
import logging
import re
import threading
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Header, HTTPException, Request, UploadFile
from pydantic import BaseModel
from qdrant_client.models import FieldCondition, Filter, FilterSelector, MatchValue

from . import config
from .auth import make_token, read_token, throttle_check, throttle_clear, throttle_record, verify_password
from .ingest import ingest_file, make_splitter
from .models import get_embeddings, preflight
from .store import ensure_collection, get_client, get_store, list_documents

log = logging.getLogger("admin")
router = APIRouter(prefix="/admin", tags=["admin"])


# ---------- auth (token / password helpers live in auth.py) ----------
def require_admin(authorization: str | None = Header(default=None)) -> str:
    if not config.ADMIN_SECRET:
        raise HTTPException(503, "Admin is not configured (set ADMIN_SECRET and ADMIN_PASSWORD_HASH).")
    token = (authorization or "").removeprefix("Bearer ").strip()
    data = read_token(token) if token else None
    if not data or data.get("role") != "admin":
        raise HTTPException(401, "Not logged in or session expired")
    return data["sub"]


class LoginRequest(BaseModel):
    username: str
    password: str


@router.post("/login")
def login(req: LoginRequest, request: Request):
    if not (config.ADMIN_SECRET and config.ADMIN_PASSWORD_HASH):
        raise HTTPException(503, "Admin is not configured (set ADMIN_SECRET and ADMIN_PASSWORD_HASH).")
    key = f"admin:{request.client.host if request.client else '?'}"
    throttle_check(key, 5)
    user_ok = hmac.compare_digest(req.username, config.ADMIN_USERNAME)
    pass_ok = verify_password(req.password, config.ADMIN_PASSWORD_HASH)  # always run: constant-ish timing
    if not (user_ok and pass_ok):
        throttle_record(key)
        raise HTTPException(401, "Wrong username or password")
    throttle_clear(key)
    return {"token": make_token(req.username, "admin", config.ADMIN_TOKEN_TTL), "expires_in": config.ADMIN_TOKEN_TTL}


# ---------- files ----------
def _safe_name(raw: str) -> str:
    name = Path(raw.replace("\\", "/")).name
    name = re.sub(r"[^\w.\- ]", "_", name).strip()
    if not name.lower().endswith(".pdf") or name.startswith(".") or len(name) < 5:
        raise HTTPException(400, "Only .pdf files are accepted")
    return name


# ---------- indexing jobs ----------
_jobs: dict[str, dict] = {}
_ingest_lock = threading.Lock()  # one indexing/delete operation at a time


def _run_job(job_id: str, name: str) -> None:
    job = _jobs[job_id]
    with _ingest_lock:
        job["status"] = "running"
        try:
            preflight()
            embeddings = get_embeddings()
            client = get_client()
            ensure_collection(client, embeddings)
            pages, n, tables = ingest_file(
                Path(config.PDF_DIR) / name, client, get_store(client, embeddings), make_splitter()
            )
            job.update(status="done", message=f"{pages} pages -> {n} chunks ({tables} table chunks)")
        except ValueError as e:
            job.update(status="failed", message=str(e))
        except Exception as e:
            log.exception("indexing %s failed", name)
            job.update(status="failed", message=f"{type(e).__name__}: {e}")
        finally:
            job["finished"] = time.time()


def _start_job(background: BackgroundTasks, name: str) -> str:
    job_id = uuid.uuid4().hex[:8]
    _jobs[job_id] = {"id": job_id, "document": name, "status": "queued", "message": "", "started": time.time()}
    for old in sorted(_jobs.values(), key=lambda j: j["started"])[:-50]:  # keep the last 50
        _jobs.pop(old["id"], None)
    background.add_task(_run_job, job_id, name)
    return job_id


# ---------- endpoints ----------
@router.post("/upload")
def upload(background: BackgroundTasks, file: UploadFile = File(...), index: bool = True,
           _: str = Depends(require_admin)):
    name = _safe_name(file.filename or "")
    folder = Path(config.PDF_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{uuid.uuid4().hex}.part"
    limit = config.MAX_UPLOAD_MB * 1024 * 1024
    try:
        with tmp.open("wb") as f:
            head = file.file.read(5)
            if head != b"%PDF-":
                raise HTTPException(400, f"{name} is not a valid PDF")
            f.write(head)
            size = len(head)
            while chunk := file.file.read(1 << 20):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"{name} exceeds {config.MAX_UPLOAD_MB} MB")
                f.write(chunk)
        tmp.replace(folder / name)  # an existing file with the same name is replaced
    finally:
        tmp.unlink(missing_ok=True)
    log.info("uploaded %s (%d bytes)", name, size)
    return {"document": name, "job_id": _start_job(background, name) if index else None}


@router.post("/documents/{name}/index")
def reindex(name: str, background: BackgroundTasks, _: str = Depends(require_admin)):
    name = _safe_name(name)
    if not (Path(config.PDF_DIR) / name).is_file():
        raise HTTPException(404, "File not found")
    return {"document": name, "job_id": _start_job(background, name)}


@router.get("/documents")
def documents(_: str = Depends(require_admin)):
    indexed = list_documents(get_client())
    files = {p.name: p for p in Path(config.PDF_DIR).glob("*.pdf")}
    out = []
    for n in sorted(set(files) | set(indexed)):
        info = indexed.get(n, {})
        out.append({
            "name": n,
            "size_kb": round(files[n].stat().st_size / 1024) if n in files else None,
            "file_present": n in files,
            "indexed": n in indexed,
            "chunks": info.get("chunks", 0),
            "pages": info.get("pages", 0),
        })
    return out


@router.delete("/documents/{name}")
def delete(name: str, _: str = Depends(require_admin)):
    name = _safe_name(name)
    with _ingest_lock:
        client = get_client()
        if client.collection_exists(config.COLLECTION):
            client.delete(
                config.COLLECTION,
                points_selector=FilterSelector(
                    filter=Filter(must=[FieldCondition(key="metadata.source", match=MatchValue(value=name))])
                ),
            )
        (Path(config.PDF_DIR) / name).unlink(missing_ok=True)
    log.info("deleted %s", name)
    return {"deleted": name}


@router.get("/jobs")
def jobs(_: str = Depends(require_admin)):
    return sorted(_jobs.values(), key=lambda j: j["started"], reverse=True)
