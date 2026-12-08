# Admin backend: setup

Files: `app/admin.py` (new), `app/make_admin_hash.py` (new), `ui/admin_app.py` (new),
`app/main.py`, `app/ingest.py`, `app/config.py` (modified: copy over your versions).

1. `pip install python-multipart` (add `python-multipart` to requirements.txt; needed for file uploads)
2. `python -m app.make_admin_hash` and paste the 3 printed lines into `.env`
3. Run:
   uvicorn app.main:app --port 8000
   streamlit run ui/admin_app.py --server.port 8502 # http://localhost:8502

Notes

- Indexing runs inside the API process, so you do NOT stop the API to ingest anymore.
  (The CLI `python -m app.ingest` still needs the API stopped.)
- `--reset` / changing EMBEDDING_PROVIDER is still a CLI job.
- Before exposing publicly: HTTPS in front, keep the admin UI on an internal network/VPN,
  and run a single uvicorn worker (embedded Qdrant is single-process).

## Public accounts + saved chats (added later)

New files: `app/auth.py`, `app/db.py`, `app/accounts.py`. Changed: `app/main.py`, `app/admin.py`, `app/config.py`,
`ui/streamlit_app.py`. No new pip packages (SQLite is built in).

Optional `.env` settings:
AUTH_SECRET=... # defaults to ADMIN_SECRET
ALLOW_REGISTRATION=true # set false to close sign-ups
USER_TOKEN_TTL=86400 # seconds
DB_PATH=data/app.db # users + chats live here (back it up)
GROQ_CHAT_MODEL=openai/gpt-oss-120b

Set `API_KEY` in .env to close the anonymous /chat endpoint; the public UI no longer needs it.
Admin tokens made before this update stop working once: just log in to the admin UI again.

## Email verification (added later)

New file: `app/mailer.py`. Changed: `app/accounts.py`, `app/db.py`, `app/config.py`, `app/main.py`, `ui/streamlit_app.py`.

.env settings:
REQUIRE_EMAIL_VERIFICATION=true # default
ALLOWED_EMAIL_DOMAINS=yourcompany.com # optional: only these domains may register (comma separated)
PUBLIC_API_URL=http://localhost:8000 # base URL put in the emailed link (use your real https URL later)
SMTP_HOST=smtp.gmail.com # leave empty for dev mode: the link is printed in the API console
SMTP_PORT=587 # 465 + SMTP_SSL=true for implicit TLS
SMTP_USER=you@gmail.com
SMTP_PASSWORD=<app password>
SMTP_FROM=you@gmail.com

Existing accounts in data/app.db are treated as verified. Set REQUIRE_EMAIL_VERIFICATION=false to skip it while testing.
The chat assistant now answers "which documents do you have / what can you help with" from the real index list.
