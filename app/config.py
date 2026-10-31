import os
import re

from dotenv import load_dotenv

load_dotenv()

LLM_PROVIDERS = ("ollama", "openai", "xai", "groq")
EMBEDDING_PROVIDERS = ("ollama", "openai")

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "ollama").lower()
EMBEDDING_PROVIDER = os.getenv("EMBEDDING_PROVIDER", "ollama").lower()
JUDGE_PROVIDER = os.getenv("JUDGE_PROVIDER", LLM_PROVIDER).lower()
if LLM_PROVIDER not in LLM_PROVIDERS or JUDGE_PROVIDER not in LLM_PROVIDERS:
    raise ValueError(f"LLM_PROVIDER / JUDGE_PROVIDER must be one of {LLM_PROVIDERS}")
if EMBEDDING_PROVIDER not in EMBEDDING_PROVIDERS:
    raise ValueError(f"EMBEDDING_PROVIDER must be one of {EMBEDDING_PROVIDERS}")

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "8192"))  # Ollama's default (2048) truncates RAG prompts
XAI_BASE_URL = os.getenv("XAI_BASE_URL", "https://api.x.ai/v1")
GROQ_BASE_URL = os.getenv(
    "GROQ_BASE_URL",
    "https://api.groq.com/openai/v1",
)

CHAT_MODELS = {
    "ollama": os.getenv("OLLAMA_CHAT_MODEL", "qwen2.5:7b"),
    "openai": os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini"),
    "xai": os.getenv("XAI_CHAT_MODEL", "grok-4.1-fast-non-reasoning"),
    "groq": os.getenv("GROQ_CHAT_MODEL", "llama-3.3-70b-versatile"),
}
CHAT_MODEL = CHAT_MODELS[LLM_PROVIDER]
JUDGE_MODEL = os.getenv("JUDGE_MODEL") or CHAT_MODELS[JUDGE_PROVIDER]
EMBEDDING_MODEL = (
    os.getenv("OLLAMA_EMBEDDING_MODEL", "nomic-embed-text")
    if EMBEDDING_PROVIDER == "ollama"
    else os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
)

QDRANT_URL = os.getenv("QDRANT_URL", "")          # empty -> embedded/local mode
QDRANT_PATH = os.getenv("QDRANT_PATH", "qdrant_data")
# One collection per embedding model, so switching models never mixes incompatible vectors.
_slug = re.sub(r"[^a-z0-9]+", "_", f"{EMBEDDING_PROVIDER}_{EMBEDDING_MODEL}".lower()).strip("_")
COLLECTION = f"{os.getenv('QDRANT_COLLECTION', 'company_docs')}__{_slug}"

PDF_DIR = os.getenv("PDF_DIR", "data/pdfs")
CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "1000"))
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "150"))
TOP_K = int(os.getenv("TOP_K", "8"))
MIN_SCORE = float(os.getenv("MIN_SCORE", "0.25" if EMBEDDING_PROVIDER == "openai" else "0.35"))
SUMMARY_BATCH_CHARS = int(os.getenv("SUMMARY_BATCH_CHARS") or ("5000" if LLM_PROVIDER == "ollama" else "60000"))
API_KEY = os.getenv("API_KEY", "")

FALLBACK = (
    "I couldn't find this in our documents. Please contact the support team "
    "so they can help you directly."
)
