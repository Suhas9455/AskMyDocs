# import logging
# from contextlib import asynccontextmanager

# from fastapi import Depends, FastAPI, Header, HTTPException
# from pydantic import BaseModel, Field

# from . import config
# from .rag import RAG, is_summary_request, pick_document

# logging.basicConfig(level=logging.INFO)
# log = logging.getLogger("chat")
# state: dict = {}




# @asynccontextmanager
# async def lifespan(_: FastAPI):
#     state["rag"] = RAG()
#     yield


# app = FastAPI(title="Docs Chatbot", lifespan=lifespan)



# def is_greeting(question: str) -> bool:
#     """Recognize simple greetings without document retrieval."""
#     normalized = question.strip().lower().rstrip("!.,?").strip()

#     greetings = {
#         "hi",
#         "hello",
#         "hey",
#         "hi there",
#         "hello there",
#         "hey there",
#         "good morning",
#         "good afternoon",
#         "good evening",
#     }
#     return normalized in greetings



# def check_key(x_api_key: str | None = Header(default=None)) -> None:
#     if config.API_KEY and x_api_key != config.API_KEY:
#         raise HTTPException(status_code=401, detail="Invalid API key")


# class Message(BaseModel):
#     role: str = Field(pattern="^(user|assistant)$")
#     content: str


# class ChatRequest(BaseModel):
#     question: str = Field(min_length=1, max_length=2000)
#     history: list[Message] = []


# class CitationOut(BaseModel):
#     document: str
#     page: int  # 0 = whole document (summaries)
#     snippet: str


# class ChatResponse(BaseModel):
#     answer: str
#     answerable: bool
#     citations: list[CitationOut]


# class SummarizeRequest(BaseModel):
#     document: str | None = None
#     instruction: str | None = Field(default=None, max_length=1000)


# @app.get("/health")
# def health():
#     return {"status": "ok"}


# @app.get("/documents", dependencies=[Depends(check_key)])
# def documents():
#     return [{"name": k, **v} for k, v in state["rag"].documents().items()]


# def _summary_response(name: str, instruction: str | None) -> ChatResponse:
#     r = state["rag"].summarize(name, instruction)
#     note = f"Whole-document summary: read all {len(r.pages)} pages (page numbers appear in the text)"
#     return ChatResponse(answer=r.answer, answerable=True, citations=[CitationOut(document=name, page=0, snippet=note)])



# @app.post(
#     "/summarize",
#     response_model=ChatResponse,
#     dependencies=[Depends(check_key)],
#     responses={
#         400: {"description": "Invalid or missing document selection"},
#         401: {"description": "Invalid API key"},
#         500: {"description": "Document summarization failed"},
#     },
# )

# def summarize(req: SummarizeRequest):
#     docs = state["rag"].documents()
#     name = req.document or (next(iter(docs)) if len(docs) == 1 else None)
#     if not name or name not in docs:
#         raise HTTPException(status_code=400, detail=f"Choose a document: {', '.join(docs) or '(none indexed)'}")
#     try:
#         return _summary_response(name, req.instruction)
#     except Exception:
#         log.exception("summarize failed")
#         raise HTTPException(status_code=500, detail="Summarising failed. Please try again.")




# @app.post(
#     "/chat",
#     response_model=ChatResponse,
#     dependencies=[Depends(check_key)],
#     responses={
#         401: {"description": "Invalid API key"},
#         500: {"description": "Chat processing failed"},
#     },
# )

# def chat(req: ChatRequest):
#     rag = state["rag"]

#     if is_greeting(req.question):
#         return ChatResponse(
#             answer="Hello! How can I help you with our internal documents?",
#             answerable=True,
#             citations=[],
#         )

#     try:
#         docs = list(rag.documents())

#         if is_summary_request(req.question, docs):
#             name = pick_document(req.question, docs)

#             if name:
#                 log.info("routing to whole-document summary of %s", name)
#                 return _summary_response(name, req.question)

#             if len(docs) > 1:
#                 return ChatResponse(
#                     answer=(
#                         "Which document should I summarise? Indexed documents: "
#                         + ", ".join(docs)
#                     ),
#                     answerable=False,
#                     citations=[],
#                 )

#         r = rag.ask(
#             req.question,
#             [m.model_dump() for m in req.history],
#         )

#     except Exception:
#         log.exception("chat failed")
#         raise HTTPException(
#             status_code=500,
#             detail="Something went wrong. Please try again.",
#         )

#     log.info(
#         "q=%r answerable=%s sources=%d",
#         req.question[:120],
#         r.answerable,
#         len(r.citations),
#     )

#     return ChatResponse(
#         answer=r.answer,
#         answerable=r.answerable,
#         citations=[
#             CitationOut(
#                 document=c.document,
#                 page=c.page,
#                 snippet=c.snippet,
#             )
#             for c in r.citations
#         ],
#     )

# app/main.py
import logging
import re
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from .store import find_documents_by_phrase

from . import config
from . import accounts
from .admin import router as admin_router
from .rag import RAG, SUMMARY_RE, has_page_scope, is_summary_request, match_document, pick_document

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("chat")
state: dict = {}




@asynccontextmanager
async def lifespan(_: FastAPI):
    state["rag"] = RAG()
    yield


app = FastAPI(title="Docs Chatbot", lifespan=lifespan)
app.include_router(admin_router)
app.include_router(accounts.router)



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


CLARIFY = "Which document should I summarise?"

DOCUMENT_SEARCH_RE = re.compile(
    r"\b(?:which|what|find|list|show)\s+"
    r"(?:(?:other|all|any)\s+)?"
    r"documents?\b.*?"
    r"\b(?:"
    r"mention(?:s|ed|ing)?|"
    r"contain(?:s|ed)?|"
    r"include(?:s|d)?|"
    r"refer(?:s|red)?\s+to|"
    r"issued\s+by|"
    r"published\s+by|"
    r"from|"
    r"by"
    r")\s+(.+?)\s*[?.!]*$",
    re.I,
)

IMPORTANT_INSIGHTS_RE = re.compile(
    r"\b(?:"
    r"important\s+(?:things?|points?|details?|information)|"
    r"key\s+(?:points?|takeaways|details?|highlights)|"
    r"main\s+(?:points?|highlights|findings)|"
    r"what\s+else|"
    r"tell\s+me\s+more|"
    r"other\s+(?:important\s+)?(?:things?|points?|details?)|"
    r"anything\s+important"
    r")\b",
    re.I,
)

PRIORITY_INSIGHTS_RE = re.compile(
    r"\b(?:"
    r"most\s+important\s+(?:part|aspect|thing|point|feature|objective)|"
    r"most\s+critical\s+(?:part|aspect|thing|point|feature)|"
    r"key\s+priority|"
    r"central\s+(?:objective|purpose|focus|idea)|"
    r"core\s+(?:purpose|objective|focus|idea)|"
    r"main\s+(?:priority|focus)"
    r")\b",
    re.I,
)

LIST_DOCS_RE = re.compile(
    r"\b(which|what|list|show|tell)\b.*\b(documents?|files?|pdfs?)\b.*\b(you|your|indexed|uploaded|loaded|in the system|in the library)\b"
    r"|\b(documents?|files?|pdfs?)\b.*\b(do|did|can|does)\b.*\byou\b.*\b(have|pos+es+|know|access|hold)\b"
    r"|^\s*(list|show)( me)?( all)?( the)?( your)?( indexed)? (documents?|files?|pdfs?)\s*[?.!]*\s*$",
    re.I,
)
HELP_RE = re.compile(r"\bwhat (can|do) you (help|do)\b|\bhow (can|do) you help\b|\bwhat are you\b|^\s*help\s*[?.!]*\s*$", re.I)


def is_list_documents(question: str) -> bool:
    return bool(LIST_DOCS_RE.search(question) or HELP_RE.search(question))


def documents_overview(docs: dict) -> str:
    if not docs:
        return "No documents have been indexed yet, so I can't answer questions right now."
    lines = [f"- **{name}** ({info['pages']} pages)" for name, info in docs.items()]
    return (
        f"I can answer questions about these {len(docs)} indexed document(s), using only their content, "
        "and I show the document and page for every answer:\n\n" + "\n".join(lines) +
        "\n\nTry asking a specific question, or \"Summarise <document name>\"."
    )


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
    try:
        return answer_question(req.question, [m.model_dump() for m in req.history])
    except Exception:
        log.exception("chat failed")
        raise HTTPException(
            status_code=500,
            detail="Something went wrong. Please try again.",
        )


def answer_question(question: str, history: list[dict]) -> ChatResponse:
    """Shared by /chat and the logged-in conversation endpoints. Raises on failure."""
    rag = state["rag"]

    if is_greeting(question):
        return ChatResponse(
            answer="Hello! How can I help you with our internal documents?",
            answerable=True,
            citations=[],
        )

    if is_list_documents(question):
        return ChatResponse(answer=documents_overview(rag.documents()), answerable=True, citations=[])

    docs = list(rag.documents())

    # Document discovery: search indexed text instead of relying on vector similarity.
    # Document discovery: return matching document names, not RAG passages.
    search_term = document_search_term(question)

    if search_term:
        log.info(
            "routing to document discovery for term=%r",
            search_term,
        )
        return find_related_documents(search_term)

    # 1) The user is answering our "which document?" question: summarise using their ORIGINAL request
    last_bot = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
    if (
    last_bot.startswith(CLARIFY)
    and len(docs) > 1
    and not has_page_scope(question)
    and not any(
        has_page_scope(m["content"])
        for m in history
        if m["role"] == "user"
    )
):
        name = pick_document(question, docs)
        if name:
            earlier = [m["content"] for m in history if m["role"] == "user"]
            log.info("routing to whole-document summary of %s (answer to clarification)", name)
            return _summary_response(name, earlier[-1] if earlier else None)

    # 2) A summary request. If it doesn't name a document ("summarise that pdf"), use what the chat was about.
    if is_summary_request(question, docs):
        name = pick_document(question, docs)
        if not name and len(docs) > 1:
            recent = " ".join(m["content"] for m in history[-6:] if m["role"] == "user")
            name = match_document(recent, docs)
        if name:
            log.info("routing to whole-document summary of %s", name)
            # only pass the wording on if it is really an instruction (not just a file name)
            return _summary_response(name, question if SUMMARY_RE.search(question) else None)
        if len(docs) > 1:
            return ChatResponse(
                answer=CLARIFY + " Indexed documents: " + ", ".join(docs),
                answerable=False,
                citations=[],
            )

    # 3) Identify the most important aspects of a document.
    if PRIORITY_INSIGHTS_RE.search(question) and not has_page_scope(question):

        name = pick_document(question, docs)

        if not name and history:
            recent = " ".join(
                m["content"]
                for m in history[-8:]
            )
            name = match_document(recent, docs)

        if not name:
            return ChatResponse(
                answer=(
                    "Which document would you like me to analyse? "
                    "Please specify one of these indexed documents:\n\n"
                    + "\n".join(f"- {doc}" for doc in docs)
                ),
                answerable=False,
                citations=[],
            )

        instruction = (
            "Analyse the entire document and identify its single most "
            "important part or central idea. Explain why it is the most "
            "important, what problem it addresses, and how the other "
            "sections support it. Distinguish the core objective from "
            "supporting features, technical implementation, security "
            "measures, and project-management details. Also identify "
            "any other critical considerations that could affect the "
            "success of the proposed project. Support the explanation "
            "with relevant page references. Use only information in "
            "the document and do not invent assumptions."
        )

        log.info(
            "routing to full-document priority analysis for %s",
            name,
        )

        return _summary_response(name, instruction)

    # 3) Broad document insights: examine the entire document.
    if IMPORTANT_INSIGHTS_RE.search(question) and not has_page_scope(question):

        name = pick_document(question, docs)

        if not name and history:
            recent = " ".join(
                m["content"]
                for m in history[-8:]
            )
            name = match_document(recent, docs)

        if name:
            log.info(
                "routing to full-document insights for %s",
                name,
            )

            instruction = (
                "Identify and explain the important information in this "
                "document. Cover its purpose, objectives, major features, "
                "functional requirements, technical architecture, security "
                "considerations, implementation approach, deliverables, "
                "costs or commercial details, risks, and recommendations "
                "where these are actually discussed. Organise the findings "
                "under meaningful headings. Explain why each point matters. "
                "Include relevant details and page references. Do not invent "
                "information or introduce assumptions. Do not limit the "
                "answer to a few introductory points."
            )

            return _summary_response(name, instruction)

    r = rag.ask(question, history)
    log.info("q=%r answerable=%s sources=%d", question[:120], r.answerable, len(r.citations))

    return ChatResponse(
        answer=r.answer,
        answerable=r.answerable,
        citations=[CitationOut(document=c.document, page=c.page, snippet=c.snippet) for c in r.citations],
    )

def document_search_term(question: str) -> str | None:
    match = DOCUMENT_SEARCH_RE.search(question.strip())

    if not match:
        return None

    return match.group(1).strip().strip("\"'`") or None


def find_related_documents(phrase: str) -> ChatResponse:
    rag = state["rag"]
    matches = find_documents_by_phrase(rag.client, phrase)

    if not matches:
        return ChatResponse(
            answer=f"I couldn't find any indexed documents containing '{phrase}'.",
            answerable=False,
            citations=[],
        )

    lines = [
        f"I found {len(matches)} indexed document(s) containing "
        f"'{phrase}':"
    ]

    citations = []

    for document, occurrences in sorted(matches.items()):
        pages = sorted({page for page, _ in occurrences})

        lines.append(
            f"\n- **{document}** — found on page(s): "
            f"{', '.join(map(str, pages))}"
        )

        for page, snippet in occurrences[:2]:
            citations.append(
                CitationOut(
                    document=document,
                    page=page,
                    snippet=snippet,
                )
            )

    lines.append(
        "\nThese results show where the phrase appears in the indexed text. "
        "They do not, by themselves, establish that the organisation issued "
        "or published each document."
    )

    return ChatResponse(
        answer="\n".join(lines),
        answerable=True,
        citations=citations,
    )


accounts.set_answer(answer_question)