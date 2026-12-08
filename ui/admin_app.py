# ui\admin_app.py

"""Admin UI for uploading and indexing documents.   streamlit run ui/admin_app.py --server.port 8502"""
import os
import time

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")

st.set_page_config(page_title="Admin - Documents", page_icon="🛠️", layout="wide")
st.session_state.setdefault("uploader_key", 0)


def api(method: str, path: str, timeout: int = 120, **kw):
    headers = {"Authorization": f"Bearer {st.session_state.get('token', '')}"}
    r = requests.request(method, f"{API_URL}/admin{path}", headers=headers, timeout=timeout, **kw)
    if r.status_code == 401 and "token" in st.session_state:
        st.session_state.pop("token")
        st.warning("Session expired. Please log in again.")
        st.rerun()
    if not r.ok:
        try:
            detail = r.json().get("detail", r.text)
        except Exception:
            detail = r.text
        raise RuntimeError(detail)
    return r.json()


# ---------------- login ----------------
if "token" not in st.session_state:
    st.title("🛠️ Admin login")
    with st.form("login"):
        user = st.text_input("Username")
        pw = st.text_input("Password", type="password")
        if st.form_submit_button("Log in", type="primary"):
            try:
                r = requests.post(f"{API_URL}/admin/login", json={"username": user, "password": pw}, timeout=30)
                if r.ok:
                    st.session_state.token = r.json()["token"]
                    st.rerun()
                st.error(r.json().get("detail", "Login failed"))
            except requests.RequestException as e:
                st.error(f"Cannot reach the API at {API_URL}: {e}")
    st.stop()

# ---------------- main ----------------
st.title("🛠️ Document admin")
with st.sidebar:
    st.caption(f"API: {API_URL}")
    if st.button("Log out"):
        st.session_state.pop("token")
        st.rerun()

st.subheader("Upload PDFs")
files = st.file_uploader("PDF files", type="pdf", accept_multiple_files=True,
                         key=f"up{st.session_state.uploader_key}")
auto = st.checkbox("Index immediately after upload", value=True)
if st.button("Upload", type="primary", disabled=not files):
    for f in files:
        try:
            res = api("POST", "/upload", params={"index": auto},
                      files={"file": (f.name, f.getvalue(), "application/pdf")})
            st.success(f"Uploaded {res['document']}" + (" - indexing started" if res["job_id"] else ""))
        except Exception as e:
            st.error(f"{f.name}: {e}")
    st.session_state.uploader_key += 1
    time.sleep(1)
    st.rerun()

st.subheader("Documents")
try:
    docs = api("GET", "/documents")
    jobs = api("GET", "/jobs")
except Exception as e:
    st.error(str(e))
    st.stop()

if not docs:
    st.info("No documents yet. Upload a PDF above.")
for d in docs:
    c1, c2, c3, c4 = st.columns([4, 3, 1.3, 1.3])
    c1.markdown(f"**{d['name']}**" + (f"  \n{d['size_kb']} KB" if d["size_kb"] is not None else ""))
    if not d["file_present"]:
        c2.warning(f"Indexed, but file missing ({d['chunks']} chunks)")
    elif d["indexed"]:
        c2.success(f"Indexed: {d['pages']} pages, {d['chunks']} chunks")
    else:
        c2.warning("Not indexed")
    if d["file_present"] and c3.button("Re-index", key=f"ri_{d['name']}"):
        try:
            api("POST", f"/documents/{d['name']}/index")
            st.rerun()
        except Exception as e:
            st.error(str(e))
    if c4.button("Delete", key=f"del_{d['name']}"):
        st.session_state.confirm_delete = d["name"]
    if st.session_state.get("confirm_delete") == d["name"]:
        st.error(f"Delete {d['name']} and remove it from search? This cannot be undone.")
        y, n = st.columns(2)
        if y.button("Yes, delete", key=f"y_{d['name']}", type="primary"):
            try:
                api("DELETE", f"/documents/{d['name']}")
            except Exception as e:
                st.error(str(e))
            st.session_state.pop("confirm_delete")
            st.rerun()
        if n.button("Cancel", key=f"n_{d['name']}"):
            st.session_state.pop("confirm_delete")
            st.rerun()

st.subheader("Indexing jobs")
if not jobs:
    st.caption("No jobs yet.")
icons = {"queued": "⏳", "running": "⚙️", "done": "✅", "failed": "❌"}
for j in jobs[:10]:
    st.write(f"{icons.get(j['status'], '')} **{j['document']}** - {j['status']} {j['message']}")

if any(j["status"] in ("queued", "running") for j in jobs):
    time.sleep(2)  # poll while something is indexing
    st.rerun()
else:
    st.button("Refresh")
