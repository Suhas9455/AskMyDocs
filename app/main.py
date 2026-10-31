import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from . import config
from .rag import RAG, is_summary_request, pick_document

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("chat")
state: dict = {}




@asynccontextmanager
async def lifespan(_: FastAPI):
    state["rag"] = RAG()
    yield


app = FastAPI(title="Docs Chatbot", lifespan=lifespan)



def is_greeting(question: str) -> bool:
    """Recognize simple greetings without document retrieval."""
    normalized = question.strip().lower().rstrip("!.,?").strip()

    greetings = {
        "hi",
        "hello",
        "hey",
        "hi there",
        "hello there",
        "hey there",
        "good morning",
        "good afternoon",
        "good evening",
    }
    return normalized in greetings



def check_key(x_api_key: str | None = Header(default=None)) -> None:
    if config.API_KEY and x_api_key != config.API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")


class Message(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    history: list[Message] = []


class CitationOut(BaseModel):
    document: str
    page: int  # 0 = whole document (summaries)
    snippet: str


class ChatResponse(BaseModel):
    answer: str
    answerable: bool
    citations: list[CitationOut]


class SummarizeRequest(BaseModel):
    document: str | None = None
    instruction: str | None = Field(default=None, max_length=1000)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/documents", dependencies=[Depends(check_key)])
def documents():
    return [{"name": k, **v} for k, v in state["rag"].documents().items()]


def _summary_response(name: str, instruction: str | None) -> ChatResponse:
    r = state["rag"].summarize(name, instruction)
    note = f"Whole-document summary: read all {len(r.pages)} pages (page numbers appear in the text)"
    return ChatResponse(answer=r.answer, answerable=True, citations=[CitationOut(document=name, page=0, snippet=note)])



@app.post(
    "/summarize",
    response_model=ChatResponse,
    dependencies=[Depends(check_key)],
    responses={
        400: {"description": "Invalid or missing document selection"},
        401: {"description": "Invalid API key"},
        500: {"description": "Document summarization failed"},
    },
)

def summarize(req: SummarizeRequest):
    docs = state["rag"].documents()
    name = req.document or (next(iter(docs)) if len(docs) == 1 else None)
    if not name or name not in docs:
        raise HTTPException(status_code=400, detail=f"Choose a document: {', '.join(docs) or '(none indexed)'}")
    try:
        return _summary_response(name, req.instruction)
    except Exception:
        log.exception("summarize failed")
        raise HTTPException(status_code=500, detail="Summarising failed. Please try again.")




@app.post(
    "/chat",
    response_model=ChatResponse,
    dependencies=[Depends(check_key)],
    responses={
        401: {"description": "Invalid API key"},
        500: {"description": "Chat processing failed"},
    },
)

def chat(req: ChatRequest):
    rag = state["rag"]

    if is_greeting(req.question):
        return ChatResponse(
            answer="Hello! How can I help you with our internal documents?",
            answerable=True,
            citations=[],
        )

    try:
        docs = list(rag.documents())

        if is_summary_request(req.question, docs):
            name = pick_document(req.question, docs)

            if name:
                log.info("routing to whole-document summary of %s", name)
                return _summary_response(name, req.question)

            if len(docs) > 1:
                return ChatResponse(
                    answer=(
                        "Which document should I summarise? Indexed documents: "
                        + ", ".join(docs)
                    ),
                    answerable=False,
                    citations=[],
                )

        r = rag.ask(
            req.question,
            [m.model_dump() for m in req.history],
        )

    except Exception:
        log.exception("chat failed")
        raise HTTPException(
            status_code=500,
            detail="Something went wrong. Please try again.",
        )

    log.info(
        "q=%r answerable=%s sources=%d",
        req.question[:120],
        r.answerable,
        len(r.citations),
    )

    return ChatResponse(
        answer=r.answer,
        answerable=r.answerable,
        citations=[
            CitationOut(
                document=c.document,
                page=c.page,
                snippet=c.snippet,
            )
            for c in r.citations
        ],
    )

