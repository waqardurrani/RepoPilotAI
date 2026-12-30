"""RepoPilot AI — Streamlit GitHub repository analyst dashboard."""
from __future__ import annotations

import logging
import os
import queue
import threading
import time
import uuid
from datetime import datetime, timezone

import streamlit as st
from google import genai
from google.genai import errors as genai_errors

from agent import RepositoryAnalystAgent
from github_client import GitHubAPIError, GitHubClient, parse_repository_url
from memory_store import MemoryStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("repopilot")

st.set_page_config(page_title="RepoPilot AI", page_icon="🧭", layout="wide")


def secret_value(name: str, default: str = "") -> str:
    try:
        return str(st.secrets.get(name, default) or default)
    except Exception:
        return os.getenv(name, default)


def discover_gemini_models(api_key: str) -> list[str]:
    """Validate the key and return generateContent models discoverable for this key."""
    if not api_key.strip():
        raise ValueError("Enter a Gemini API key.")
    client = genai.Client(api_key=api_key.strip())
    models: list[str] = []
    try:
        for model in client.models.list():
            name = (getattr(model, "name", None) or "").removeprefix("models/")
            actions = getattr(model, "supported_actions", None) or []
            if name.startswith("gemini-") and any(str(action).lower() == "generatecontent" for action in actions):
                models.append(name)
    finally:
        client.close()
    if not models:
        raise RuntimeError("The API key was accepted, but no Gemini generateContent models compatible with the app were returned.")
    return sorted(set(models), key=lambda x: ("flash" not in x.lower(), x))


@st.cache_resource(show_spinner=False)
def get_memory_store(uri: str) -> MemoryStore:
    return MemoryStore(uri or None)


def safe_error(exc: Exception) -> str:
    message = str(exc)
    # Never expose secrets even if a provider includes request details in its exception.
    for secret in (st.session_state.get("gemini_key", ""), st.session_state.get("github_token", ""), st.session_state.get("mongo_uri", "")):
        if secret:
            message = message.replace(secret, "[redacted]")
    return message[:1200]


def worker(queue_obj: queue.Queue, api_key: str, model: str, github_token: str,
           repository_url: str, run_id: str) -> None:
    """Background worker: no Streamlit calls and no session-state access."""
    try:
        queue_obj.put({"type": "activity", "event": "worker_started", "detail": "Background execution started.", "status": "running"})
        analyst = RepositoryAnalystAgent(api_key=api_key, selected_model=model,
                                         github_token=github_token or None, activity_queue=queue_obj)
        result = analyst.analyze(repository_url)
        queue_obj.put({"type": "result", "result": result})
        queue_obj.put({"type": "done", "status": "success"})
    except Exception as exc:
        logger.exception("Repository analysis failed (run_id=%s)", run_id)
        queue_obj.put({"type": "error", "message": str(exc)[:1200]})
        queue_obj.put({"type": "done", "status": "failed"})


def init_state() -> None:
    defaults = {
        "gemini_key": "", "gemini_models": [], "selected_model": "", "gemini_validated": False,
        "github_token": secret_value("GITHUB_TOKEN"), "mongo_uri": secret_value("MONGODB_URI"),
        "session_id": str(uuid.uuid4()), "repo_url": "", "repo_result": None,
        "analysis_report": "", "conversation": [], "activity_history": [],
        "run_queue": None, "run_thread": None, "run_active": False, "run_started": None,
        "run_finished": None, "run_status": "idle", "run_id": None, "run_error": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


init_state()

# Sidebar configuration
with st.sidebar:
    st.markdown("# 🧭 RepoPilot AI")
    st.caption("GitHub Repository Analyst Agent")
    st.divider()
    st.subheader("Gemini configuration")
    st.text_input("Gemini API key", type="password", key="gemini_key", help="Your key is used only for this session.")
    if st.button("Validate key & discover models", use_container_width=True):
        st.session_state.gemini_validated = False
        st.session_state.gemini_models = []
        try:
            models = discover_gemini_models(st.session_state.gemini_key)
            st.session_state.gemini_models = models
            st.session_state.gemini_validated = True
            preferred = "gemini-3.5-flash-lite"
            if not st.session_state.selected_model or st.session_state.selected_model not in models:
                st.session_state.selected_model = preferred if preferred in models else models[0]
            st.success(f"Connected. Found {len(models)} compatible model(s).")
        except Exception as exc:
            st.error(safe_error(exc))
    if st.session_state.gemini_validated and st.session_state.gemini_models:
        st.selectbox("Gemini model", st.session_state.gemini_models, key="selected_model")
        st.success("Gemini model discovery validated")
    else:
        st.info("Validate your API key to load the models available to it.")

    st.divider()
    st.subheader("GitHub configuration")
    st.text_input("GitHub Personal Access Token (optional)", type="password", key="github_token")
    st.caption("Public repositories work without a token. A token increases the API rate limit.")

    st.divider()
    st.subheader("Persistent memory (optional)")
    st.text_input("MongoDB Atlas URI", type="password", key="mongo_uri")
    memory = get_memory_store(st.session_state.mongo_uri or "")
    if memory.connected:
        st.success(memory.diagnostic)
    else:
        st.caption(memory.diagnostic)
    st.caption("Without MongoDB, session memory remains fully available.")
    if st.button("Clear session data", use_container_width=True):
        keep = {"gemini_key", "gemini_models", "selected_model", "gemini_validated", "github_token", "mongo_uri"}
        for key in list(st.session_state.keys()):
            if key not in keep:
                del st.session_state[key]
        st.rerun()

st.title("RepoPilot AI")
st.markdown("Analyze GitHub repositories, understand their technology stack, and ask evidence-grounded technical questions.")

with st.container(border=True):
    c1, c2 = st.columns([5, 1])
    with c1:
        st.text_input("GitHub repository URL", key="repo_url", placeholder="https://github.com/owner/repository")
    with c2:
        st.write("")
        st.write("")
        start_clicked = st.button("Analyze repository", type="primary", use_container_width=True,
                                  disabled=st.session_state.run_active)
    if start_clicked:
        try:
            _, _, canonical = parse_repository_url(st.session_state.repo_url)
            if not st.session_state.gemini_validated or not st.session_state.selected_model:
                raise ValueError("Validate your Gemini API key and select a model in the sidebar first.")
            if st.session_state.run_active:
                raise ValueError("An analysis is already running in this session.")
            q: queue.Queue = queue.Queue()
            run_id = str(uuid.uuid4())
            # Capture immutable configuration on the main Streamlit thread.
            api_key = str(st.session_state.gemini_key)
            selected_model = str(st.session_state.selected_model)
            github_token = str(st.session_state.github_token or "")
            st.session_state.activity_history = []
            st.session_state.repo_result = None
            st.session_state.analysis_report = ""
            st.session_state.run_queue = q
            st.session_state.run_started = time.monotonic()
            st.session_state.run_finished = None
            st.session_state.run_active = True
            st.session_state.run_status = "running"
            st.session_state.run_error = None
            st.session_state.run_id = run_id
            thread = threading.Thread(target=worker, args=(q, api_key, selected_model, github_token, canonical, run_id), daemon=True)
            st.session_state.run_thread = thread
            thread.start()
            st.session_state.repo_url = canonical
        except Exception as exc:
            st.error(safe_error(exc))

# Main results and activity panels
overview_tab, report_tab, activity_tab, chat_tab = st.tabs(["Overview", "Technical report", "Agent activity", "Technical Q&A"])

with overview_tab:
    result = st.session_state.repo_result
    if result:
        info = result["repository_info"]
        st.subheader(f"{info.get('owner')}/{info.get('name')}")
        st.write(info.get("description") or "No repository description supplied.")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Stars", f"{info.get('stars', 0):,}")
        m2.metric("Forks", f"{info.get('forks', 0):,}")
        m3.metric("Open issues", f"{info.get('open_issues', 0):,}")
        m4.metric("Default branch", info.get("default_branch") or "—")
        st.link_button("Open repository on GitHub", info.get("url") or result["repository_url"])
        st.subheader("Language distribution")
        language_data = result.get("languages", {}).get("languages", {})
        if language_data:
            st.bar_chart({name: value["percentage"] for name, value in language_data.items()}, horizontal=True)
            st.dataframe([{"Language": name, "Bytes": v["bytes"], "Share": f"{v['percentage']:.2f}%"} for name, v in language_data.items()], hide_index=True, use_container_width=True)
            st.caption(f"Dominant language: {result['languages'].get('dominant_language') or 'Not available'}")
        else:
            st.info("GitHub did not report language statistics for this repository.")
        with st.expander("Repository README"):
            readme = result.get("readme", {}).get("content", "")
            st.markdown(readme[:50000] if readme else "No README content retrieved.")
    else:
        st.info("Run an analysis to see repository metadata, language distribution, and README content here.")

with report_tab:
    if st.session_state.analysis_report:
        st.markdown(st.session_state.analysis_report)
    elif st.session_state.run_active:
        st.info("The agent is working. Follow live execution in the Agent activity tab.")
    else:
        st.info("Your technical analysis report will appear here after a successful run.")

with activity_tab:
    st.subheader("Live Agent Activity")
    # This fragment polls the thread-safe queue on Streamlit's main thread.
    @st.fragment(run_every=1 if st.session_state.run_active else None)
    def render_activity() -> None:
        q = st.session_state.run_queue
        if q is not None:
            while True:
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    break
                if item["type"] == "activity":
                    st.session_state.activity_history.append(item)
                elif item["type"] == "result":
                    st.session_state.repo_result = item["result"]
                    st.session_state.analysis_report = item["result"]["report"]
                elif item["type"] == "error":
                    st.session_state.run_error = item.get("message", "Unknown execution error")
                elif item["type"] == "done":
                    st.session_state.run_status = item.get("status", "failed")
                    st.session_state.run_active = False
                    st.session_state.run_finished = time.monotonic()
        started = st.session_state.run_started
        ended = st.session_state.run_finished
        elapsed = max(0, (ended or time.monotonic()) - started) if started else 0
        mm, ss = divmod(int(elapsed), 60)
        a, b, c = st.columns(3)
        a.metric("Status", st.session_state.run_status.title())
        b.metric("Selected model", st.session_state.selected_model or "—")
        c.metric("Elapsed", f"{mm:02d}:{ss:02d}")
        if st.session_state.run_active:
            st.progress(min(0.95, elapsed / 240), text="Agent execution in progress — no completion estimate")
        elif st.session_state.run_status == "success":
            st.success(f"Analysis completed in {mm:02d}:{ss:02d}.")
        elif st.session_state.run_status == "failed":
            if st.session_state.run_error:
                st.error(st.session_state.run_error)
            elif st.session_state.run_started:
                st.error("The analysis failed. Review the activity events above.")
        if st.session_state.activity_history:
            for event in st.session_state.activity_history:
                icon = {"success": "✅", "running": "🔄", "error": "❌", "warning": "⚠️"}.get(event.get("status"), "•")
                st.markdown(f"{icon} **{event.get('event', 'activity')}** — {event.get('detail', '')}")
        else:
            st.caption("No execution events yet. Start an analysis to see real tool and agent activity.")
    render_activity()

with chat_tab:
    st.subheader("Ask about this repository")
    if not st.session_state.repo_result:
        st.info("Analyze a repository first. Follow-up questions will then use its retrieved context.")
    else:
        for message in st.session_state.conversation:
            with st.chat_message(message["role"]):
                st.markdown(message["content"])
        question = st.chat_input("Ask a technical question about the analyzed repository…")
        if question:
            st.session_state.conversation.append({"role": "user", "content": question})
            with st.chat_message("user"):
                st.markdown(question)
            result = st.session_state.repo_result
            context = (f"Repository metadata: {result['repository_info']}\n"
                       f"Language statistics: {result['languages']}\n"
                       f"README excerpt: {result['readme'].get('content', '')[:18000]}\n"
                       f"Previous analysis: {result['report'][:18000]}")
            try:
                with st.chat_message("assistant"):
                    with st.spinner("Consulting the repository context…"):
                        analyst = RepositoryAnalystAgent(
                            api_key=st.session_state.gemini_key,
                            selected_model=st.session_state.selected_model,
                            github_token=st.session_state.github_token,
                        )
                        answer = analyst.answer_question(
                            result["repository_url"], context,
                            st.session_state.conversation[:-1], question,
                        )
                    st.markdown(answer)
                st.session_state.conversation.append({"role": "assistant", "content": answer})
                memory.save_message(st.session_state.session_id, result["repository_url"], "user", question)
                memory.save_message(st.session_state.session_id, result["repository_url"], "assistant", answer)
            except Exception as exc:
                st.error(safe_error(exc))
