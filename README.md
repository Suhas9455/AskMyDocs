# Docs Chatbot (RAG over internal PDFs)

Answers support questions **only** from your PDFs, cites document + page, says so when the answer isn't there, and can
summarise a whole document.

**Stack:** Python 3.11+ · LangChain · Qdrant (embedded, no server) · FastAPI · Streamlit ·
models switchable between **Ollama (local, free) / xAI Grok API / OpenAI** from `.env`

## 1. Choose your models

| Situation                                      | `.env`                                                                    |
| ---------------------------------------------- | ------------------------------------------------------------------------- |
| PC too weak for a local chat model (your case) | `LLM_PROVIDER=xai` `EMBEDDING_PROVIDER=ollama` `XAI_API_KEY=xai-...`      |
| Everything local and free                      | `LLM_PROVIDER=ollama` `EMBEDDING_PROVIDER=ollama`                         |
| OpenAI                                         | `LLM_PROVIDER=openai` `EMBEDDING_PROVIDER=openai` `OPENAI_API_KEY=sk-...` |

- **Embeddings stay local** (`nomic-embed-text`, tiny) even when answers come from Grok. xAI is used only for _answers and
  summaries_; the PDF text is not re-embedded when you switch the answer model.
- Changing `LLM_PROVIDER` needs **no re-indexing**. Changing `EMBEDDING_PROVIDER` needs one `python -m app.ingest`
  (each embedding model gets its own collection, so you can flip back and forth).

### Using Grok (xAI)

1. Create a key at https://console.x.ai and put it in `XAI_API_KEY`.
2. Run `python -m app.list_models` to see which model IDs your key can use, then set `XAI_CHAT_MODEL`
   (model names change often; a wrong name produces an error that lists the valid ones).
3. **Free credits are not guaranteed.** xAI's credit programs have changed repeatedly; check your console for what you
   actually have. If a program asks you to share API data for credits, that lets xAI use your prompts for training.
   **Do not opt in for confidential documents.** Even without it, every question sends the retrieved text to xAI's servers.
   For sensitive PDFs use Ollama.

## 2. Setup

```bash
ollama pull nomic-embed-text            # embeddings (small); add `ollama pull qwen2.5:7b` only if you use local answers
python -m venv .venv
.venv\Scripts\activate                  # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env                  # macOS/Linux: cp .env.example .env   - then edit .env
```

## 3. Index your PDFs (re-run with `--reset` after upgrading this project)

Put PDFs in `data/pdfs/`, then:

```bash
python -m app.ingest --reset
```

Ingestion does three things beyond plain text extraction:

- **Strips repeated headers/footers** (e.g. "Confidential - Prepared for ..." on every page), which otherwise pollute every chunk.
- **Reads tables properly.** Each table becomes a Markdown chunk with its header row repeated, and tables that continue
  on the next page keep their column names, so a number stays attached to the right column ("TOTAL | 1,656 | 207").
- Stores `source`, `page`, `kind` (text/table) and reading order per chunk.

Scanned (image-only) PDFs are flagged and skipped; they need OCR first (e.g. `ocrmypdf`).

## 4. Check retrieval and tune the threshold

```bash
python -m app.debug "How many hours is Phase 2?"
python -m app.debug "What is the capital of France?"
```

Shows top chunks with similarity scores and KEEP/drop. Set `MIN_SCORE` so answerable questions keep chunks and unrelated ones drop all.

## 5. Run (two terminals)

```bash
uvicorn app.main:app --port 8000
streamlit run ui/streamlit_app.py       # http://localhost:8501
```

## Whole-document summaries

Normal questions only see the top-K matching chunks, so "summarise the proposal" would cover just part of it. Summaries
therefore use a separate path that **reads every chunk** (map-reduce: notes per batch, then one final answer):

- Type "Summarise the proposal in under 20 sentences" in the chat; it is detected and routed automatically
  (with several documents indexed, name the one you mean, or it asks).
- Or use the **sidebar** "Summarise a document" in the UI, or `POST /summarize {"document": "...", "instruction": "..."}`.
- With Grok the whole document usually fits in one call (fast). With a small local model it runs ~10 calls and is slow.
- Topic questions ("summarise the backup plan") still use normal search.

## API

```bash
curl -X POST localhost:8000/chat -H "Content-Type: application/json" -d "{\"question\":\"How do I reset my password?\",\"history\":[]}"
curl localhost:8000/documents
```

`/chat` returns `{answer, answerable, citations:[{document,page,snippet}]}`; `page` is 0 for whole-document summaries.
Set `API_KEY` to require an `X-API-Key` header.

## How it prevents hallucinations

1. **Relevance gate:** chunks below `MIN_SCORE` are dropped; if none remain, the bot refuses _without calling the LLM_.
2. **Strict prompt + structured output:** the model returns `answerable`, `answer`, and which passages it used.
3. **Citations are built by the server** from those passages, so document/page can't be invented.
4. No cited passages, `answerable=false`, or unparseable output -> fixed fallback message.
5. Simple arithmetic/unit conversion on numbers in the text is allowed; **conflicting figures must be reported with pages.**
6. Retrieved text is treated as data (basic prompt-injection guard).

## Evaluation

`eval/questions.json` holds 20 ready questions (17 answerable, 3 not) for the sample Sringeri proposal; replace with your own.

```bash
python -m eval.evaluate eval/questions.json      # stop the API first (embedded Qdrant is single-process)
```

Reports correctness, citation hit rate, false-refusal rate and refusal accuracy in `eval/REPORT.md`, which ends with a
full table (question / expected / bot answer / judge note) so you can spot-check the judge.

**Use a strong judge.** A small local model is a poor grader. Judge defaults to the chat model; to grade a local model
with Grok set `JUDGE_PROVIDER=xai` (and optionally `JUDGE_MODEL`). Still read the failures by hand.

## Tuning

| Symptom                     | Knob                                                   |
| --------------------------- | ------------------------------------------------------ |
| Wrongly says "not found"    | lower `MIN_SCORE`, raise `TOP_K`, use a stronger model |
| Answers things it shouldn't | raise `MIN_SCORE`                                      |
| Procedures cut off mid-way  | `CHUNK_SIZE=1500`, re-ingest with `--reset`            |
| Timeouts in the UI          | raise `API_TIMEOUT` in `.env`                          |

## Troubleshooting

- `XAI_API_KEY is empty` / `xAI rejected the API key` -> check the key at console.x.ai.
- `xAI model '...' is not available` -> set `XAI_CHAT_MODEL` to one of the IDs printed in the error / `python -m app.list_models`.
- `Cannot reach Ollama` -> start Ollama. `model ... is not downloaded` -> run the `ollama pull` it prints.
- `already accessed by another instance of Qdrant` -> only one process may use embedded Qdrant; stop the API before ingest/eval.
- `vector size ... Re-run with --reset` -> you changed the embedding model; run `python -m app.ingest --reset`.

## Later: Docker / server

`docker-compose.yml` is provided but not needed for testing. Set `QDRANT_URL`, put HTTPS in front, and set `API_KEY`
before exposing it.
