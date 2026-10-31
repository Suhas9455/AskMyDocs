import os

import requests
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")
API_KEY = os.getenv("API_KEY", "")

st.set_page_config(page_title="Support Assistant", page_icon="💬")
st.title("💬 Support Assistant")
st.caption("Answers come only from our internal documents, with sources.")

if "messages" not in st.session_state:
    st.session_state.messages = []


def show_sources(cites):
    if cites:
        with st.expander("Sources"):
            for c in cites:
                st.markdown(f"**{c['document']}**, page {c['page']}")
                st.caption(c["snippet"])


for m in st.session_state.messages:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])
        show_sources(m.get("citations"))

if q := st.chat_input("Ask a question about our products or procedures"):
    history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages]
    st.session_state.messages.append({"role": "user", "content": q})
    with st.chat_message("user"):
        st.markdown(q)
    with st.chat_message("assistant"):
        with st.spinner("Searching documents..."):
            try:
                headers = {"X-API-Key": API_KEY} if API_KEY else {}
                r = requests.post(f"{API_URL}/chat", json={"question": q, "history": history},
                                  headers=headers, timeout=60)
                r.raise_for_status()
                data = r.json()
            except Exception as e:
                data = {"answer": f"Error contacting the service: {e}", "citations": []}
        st.markdown(data["answer"])
        show_sources(data["citations"])
    st.session_state.messages.append(
        {"role": "assistant", "content": data["answer"], "citations": data["citations"]}
    )
