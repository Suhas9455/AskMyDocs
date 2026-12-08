# import os

# import requests
# import streamlit as st

# API_URL = os.getenv("API_URL", "http://localhost:8000")
# API_KEY = os.getenv("API_KEY", "")

# st.set_page_config(page_title="Support Assistant", page_icon="💬")
# st.title("💬 Support Assistant")
# st.caption("Answers come only from our internal documents, with sources.")

# if "messages" not in st.session_state:
#     st.session_state.messages = []


# def show_sources(cites):
#     if cites:
#         with st.expander("Sources"):
#             for c in cites:
#                 st.markdown(f"**{c['document']}**, page {c['page']}")
#                 st.caption(c["snippet"])


# for m in st.session_state.messages:
#     with st.chat_message(m["role"]):
#         st.markdown(m["content"])
#         show_sources(m.get("citations"))

# if q := st.chat_input("Ask a question about our products or procedures"):
#     history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages]
#     st.session_state.messages.append({"role": "user", "content": q})
#     with st.chat_message("user"):
#         st.markdown(q)
#     with st.chat_message("assistant"):
#         with st.spinner("Searching documents..."):
#             try:
#                 headers = {"X-API-Key": API_KEY} if API_KEY else {}
#                 r = requests.post(f"{API_URL}/chat", json={"question": q, "history": history},
#                                   headers=headers, timeout=60)
#                 r.raise_for_status()
#                 data = r.json()
#             except Exception as e:
#                 data = {"answer": f"Error contacting the service: {e}", "citations": []}
#         st.markdown(data["answer"])
#         show_sources(data["citations"])
#     st.session_state.messages.append(
#         {"role": "assistant", "content": data["answer"], "citations": data["citations"]}
#     )


# ui\streamlit_app.py
"""Public chat UI: register / log in, ask questions, saved conversations in the sidebar.

    streamlit run ui/streamlit_app.py --server.port 8501
"""
import os

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")

st.set_page_config(page_title="Support Assistant", page_icon="💬")
st.session_state.setdefault("cid", None)   # open conversation id (None = new, unsaved chat)
st.session_state.setdefault("msgs", [])    # messages of the open conversation


class ApiError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def logout() -> None:
    for k in ("token", "user", "cid", "msgs"):
        st.session_state.pop(k, None)
    st.session_state.cid, st.session_state.msgs = None, []


def api(method: str, path: str, timeout: int = 30, **kw):
    headers = {"Authorization": f"Bearer {st.session_state.get('token', '')}"}
    r = requests.request(method, f"{API_URL}{path}", headers=headers, timeout=timeout, **kw)
    if r.status_code == 401 and st.session_state.get("token"):
        logout()
        st.warning("Your session expired. Please log in again.")
        st.rerun()
    if not r.ok:
        try:
            detail = r.json().get("detail", r.text)
        except Exception:
            detail = r.text
        if isinstance(detail, list):  # FastAPI validation errors
            detail = "; ".join(str(d.get("msg", d)) for d in detail)
        raise ApiError(r.status_code, detail)
    return r.json()


def show_sources(cites) -> None:
    if cites:
        with st.expander("Sources"):
            for c in cites:
                page = f", page {c['page']}" if c["page"] else ""
                st.markdown(f"**{c['document']}**{page}")
                st.caption(c["snippet"])


def open_conversation(cid: str) -> None:
    data = api("GET", f"/conversations/{cid}")
    st.session_state.cid, st.session_state.msgs = cid, data["messages"]


# ---------------- login / register ----------------
if "token" not in st.session_state:
    st.title("💬 Support Assistant")
    st.caption("Log in to ask questions about our documents. Your chats are saved to your account.")
    tab_in, tab_up = st.tabs(["Log in", "Create account"])
    with tab_in:
        with st.form("login"):
            email = st.text_input("Email")
            pw = st.text_input("Password", type="password")
            if st.form_submit_button("Log in", type="primary"):
                try:
                    res = api("POST", "/auth/login", json={"email": email, "password": pw})
                    st.session_state.token, st.session_state.user = res["token"], res["user"]
                    st.rerun()
                except requests.RequestException as e:
                    st.error(f"Cannot reach the service: {e}")
                except ApiError as e:
                    if e.status == 403:  # correct password, email not verified yet
                        st.session_state.pending_email = email.strip().lower()
                    st.error(str(e))
    with tab_up:
        with st.form("register"):
            name = st.text_input("Name (optional)")
            email = st.text_input("Email", key="reg_email")
            pw = st.text_input("Password (min 8 characters)", type="password", key="reg_pw")
            if st.form_submit_button("Create account", type="primary"):
                try:
                    res = api("POST", "/auth/register", json={"email": email, "password": pw, "name": name})
                    if res.get("verification_required"):
                        st.session_state.pending_email = res["email"]
                        st.success("Account created. We emailed you a verification link.")
                    else:
                        st.session_state.token, st.session_state.user = res["token"], res["user"]
                        st.rerun()
                except requests.RequestException as e:
                    st.error(f"Cannot reach the service: {e}")
                except ApiError as e:
                    st.error(str(e))
    pending = st.session_state.get("pending_email")
    if pending:
        st.info(f"Verification needed for **{pending}**. Open the link in the email, then log in here.")
        if st.button("Resend verification email"):
            try:
                st.success(api("POST", "/auth/resend", json={"email": pending})["message"])
            except Exception as e:
                st.error(str(e))
    st.stop()

# ---------------- sidebar: conversations ----------------
try:
    convs = api("GET", "/conversations")
except Exception as e:
    st.error(f"Cannot load your chats: {e}")
    st.stop()

with st.sidebar:
    user = st.session_state.get("user", {})
    st.markdown(f"**{user.get('name') or user.get('email', '')}**")
    if st.button("➕ New chat", use_container_width=True):
        st.session_state.cid, st.session_state.msgs = None, []
        st.rerun()
    st.divider()
    if not convs:
        st.caption("No saved chats yet.")
    for c in convs:
        active = c["id"] == st.session_state.cid
        if st.button(c["title"][:38], key=f"c_{c['id']}", use_container_width=True,
                     type="primary" if active else "secondary"):
            open_conversation(c["id"])
            st.rerun()
    st.divider()
    if st.session_state.cid and st.button("🗑️ Delete this chat", use_container_width=True):
        try:
            api("DELETE", f"/conversations/{st.session_state.cid}")
        except Exception as e:
            st.error(str(e))
        st.session_state.cid, st.session_state.msgs = None, []
        st.rerun()
    if st.button("Log out", use_container_width=True):
        logout()
        st.rerun()

# ---------------- chat ----------------
st.title("💬 Support Assistant")
st.caption("Answers come only from our internal documents, with sources.")

for m in st.session_state.msgs:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])
        show_sources(m.get("citations"))

if q := st.chat_input("Ask a question about our documents"):
    with st.chat_message("user"):
        st.markdown(q)
    with st.chat_message("assistant"):
        with st.spinner("Searching documents..."):
            try:
                if not st.session_state.cid:
                    st.session_state.cid = api("POST", "/conversations")["id"]
                    st.session_state.msgs = []
                data = api("POST", f"/conversations/{st.session_state.cid}/chat", timeout=int(os.getenv("API_TIMEOUT", "900")), json={"question": q})
            except Exception as e:
                data = None
                st.error(f"Could not get an answer: {e}")
        if data:
            st.session_state.msgs += [
                {"role": "user", "content": q, "citations": []},
                {"role": "assistant", "content": data["answer"], "citations": data["citations"]},
            ]
            st.rerun()  # redraw from saved state and refresh the sidebar title