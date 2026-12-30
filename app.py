"""RepoPilot AI — Streamlit GitHub repository analyst."""
from __future__ import annotations

import os
import hashlib
import time
import queue
import concurrent.futures
from datetime import datetime, timezone

import pandas as pd
import plotly.express as px
import streamlit as st

from agent import RepositoryAnalystAgent
from github_client import GitHubClient
from memory_store import MongoMemoryStore


st.set_page_config(page_title="RepoPilot AI", page_icon="🐙", layout="wide")
st.markdown("""
<style>
.stApp {background: #0d1117; color: #e6edf3;}
[data-testid="stSidebar"] {background: #161b22;}
.block-container {padding-top: 1.7rem; max-width: 1450px;}
div[data-testid="stMetric"] {background:#161b22;border:1px solid #30363d;padding:14px;border-radius:12px;}
.stButton button {border-radius:8px;font-weight:600;}
.repo-card {background:#161b22;border:1px solid #30363d;border-radius:12px;padding:18px;}
.muted {color:#8b949e;}
</style>
""", unsafe_allow_html=True)

for key, default in {
    "messages": [], "activity": [], "analysis": None, "repo_info": None,
    "languages": {}, "repo_url": "", "readme": "", "last_error": None,
    "available_gemini_models": [],
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


def log_activity(message: str) -> None:
    """Log activity from the Streamlit script thread."""
    if "activity" not in st.session_state:
        st.session_state["activity"] = []
    st.session_state["activity"].append({
        "time": datetime.now().strftime("%H:%M:%S"),
        "message": message,
    })


def get_agent(
    api_key: str,
    activity_callback=None,
    selected_model: str | None = None,
    selected_github_token: str | None = None,
) -> RepositoryAnalystAgent:
    """Construct the agent using values captured on Streamlit's script thread."""
    if not selected_model:
        raise ValueError(
            "No Gemini model was selected. Choose a model in the sidebar and retry."
        )
    return RepositoryAnalystAgent(
        api_key,
        activity_callback,
        model=selected_model,
        github_token=selected_github_token,
    )


def run_agent_with_live_progress(api_key: str, operation, label: str) -> str:
    """Run CrewAI off-thread; consume and render worker events on the UI thread.

    The worker never reads or writes Streamlit session state. The script thread
    owns timestamps, persistent activity history, the live activity panel and timer.
    """
    events = queue.Queue()

    def publish_activity(message: str) -> None:
        events.put(message)

    # Read Streamlit state BEFORE starting the worker. Accessing
    # st.session_state from the worker can lose the selected dropdown value
    # and accidentally trigger a model default.
    selected_model = st.session_state.get("selected_gemini_model")
    selected_github_token = github_token

    started = time.monotonic()
    latest = f"Preparing CrewAI with selected Gemini model: {selected_model or '(none)'}"
    activity_view = st.empty()

    def record_event(message: str) -> None:
        event = {"time": datetime.now().strftime("%H:%M:%S"), "message": str(message)}
        st.session_state.activity.append(event)
        activity_view.markdown("\n\n".join(
            f"`{item['time']}` · {item['message']}"
            for item in reversed(st.session_state.activity[-30:])
        ))

    with st.status(label, expanded=True) as status:
        detail = st.empty()
        clock = st.empty()
        activity_view.caption("Live agent activity · waiting for first event…")
        record_event(latest)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                lambda: operation(
                    get_agent(
                        api_key,
                        publish_activity,
                        selected_model=selected_model,
                        selected_github_token=selected_github_token,
                    )
                )
            )
            while not future.done():
                try:
                    while True:
                        latest = events.get_nowait()
                        record_event(latest)
                except queue.Empty:
                    pass
                elapsed = int(time.monotonic() - started)
                detail.markdown(f"**Currently:** {latest}")
                clock.caption(f"Elapsed time: {elapsed // 60:02d}:{elapsed % 60:02d}")
                time.sleep(0.5)

            # Drain any final tool/retry events before collecting the result.
            try:
                while True:
                    latest = events.get_nowait()
                    record_event(latest)
            except queue.Empty:
                pass
            try:
                result = future.result()
            except Exception as exc:
                record_event(f"Agent failed: {type(exc).__name__}: {exc}")
                status.update(label="Agent run failed", state="error")
                raise
            elapsed = int(time.monotonic() - started)
            detail.markdown(f"**Currently:** Report generation completed.")
            clock.caption(f"Total time: {elapsed // 60:02d}:{elapsed % 60:02d}")
            record_event(f"Completed successfully in {elapsed // 60:02d}:{elapsed % 60:02d}.")
            status.update(label=f"Technical report ready · {elapsed // 60:02d}:{elapsed % 60:02d}", state="complete")
            return result


with st.sidebar:
    st.markdown("## 🐙 RepoPilot AI")
    st.caption("Your AI-powered GitHub repository analyst")
    st.markdown("---")
    try:
        secret_gemini_key = st.secrets.get("GEMINI_API_KEY", "")
        secret_mongo_uri = st.secrets.get("MONGODB_URI", "")
        secret_github_token = st.secrets.get("GITHUB_TOKEN", "")
    except Exception:
        secret_gemini_key, secret_mongo_uri, secret_github_token = "", "", ""
    gemini_default = os.getenv("GEMINI_API_KEY", "") or secret_gemini_key
    mongo_default = os.getenv("MONGODB_URI", "") or secret_mongo_uri
    github_token_default = os.getenv("GITHUB_TOKEN", "") or secret_github_token
    gemini_key = st.text_input("Gemini API key", type="password", value=gemini_default,
                               help="Used only for this Streamlit session. Never stored in source code.")
    key_fingerprint = hashlib.sha256(gemini_key.strip().encode("utf-8")).hexdigest() if gemini_key.strip() else ""
    if st.session_state.get("gemini_key_fingerprint") != key_fingerprint:
        st.session_state.gemini_key_fingerprint = key_fingerprint
        st.session_state.available_gemini_models = []
        st.session_state.selected_gemini_model = None

    if st.button("Load available Gemini models", use_container_width=True):
        if not gemini_key.strip():
            st.warning("Enter your Gemini API key before loading models.")
        else:
            try:
                from google import genai
                model_client = genai.Client(api_key=gemini_key.strip())
                discovered = []
                for model_info in model_client.models.list():
                    model_name = str(getattr(model_info, "name", "") or "")
                    actions = getattr(model_info, "supported_actions", None) or []
                    short_name = model_name.removeprefix("models/")
                    if short_name.startswith("gemini-") and (
                        not actions or "generateContent" in actions
                    ):
                        discovered.append(short_name)
                st.session_state.available_gemini_models = sorted(set(discovered))
                if discovered:
                    st.success(f"Loaded {len(discovered)} Gemini models available to this API key.")
                else:
                    st.warning("No Gemini models supporting content generation were returned for this key.")
            except Exception as exc:
                st.error(f"Could not load models: {exc}")

    # Use only model IDs returned by Google's API for this key. Never silently
    # substitute a hardcoded model that may be retired or inaccessible.
    model_options = st.session_state.available_gemini_models
    if model_options:
        preferred_model = st.session_state.get("selected_gemini_model")
        if preferred_model not in model_options:
            preferred_model = model_options[0]
        selected_gemini_model = st.selectbox(
            "Gemini model", options=model_options,
            index=model_options.index(preferred_model),
            help="Models returned by Google's API for the key entered above."
        )
        st.session_state.selected_gemini_model = selected_gemini_model
    else:
        st.info("Load available Gemini models to select one before running the agent.")
        selected_gemini_model = None
        st.session_state.selected_gemini_model = None

    if st.button("Validate Gemini key", use_container_width=True):
        if not gemini_key.strip():
            st.error("Enter a Gemini API key first.")
        elif not selected_gemini_model:
            st.warning("Load available Gemini models and select one before validating the key.")
        else:
            from google import genai
            client = genai.Client(api_key=gemini_key.strip())
            validation_model = selected_gemini_model
            validation_error = None
            for attempt in range(4):
                try:
                    client.models.generate_content(
                        model=validation_model,
                        contents="Reply with OK.",
                    )
                    validation_error = None
                    break
                except Exception as exc:
                    validation_error = exc
                    error_text = str(exc).lower()
                    is_temporary = any(
                        marker in error_text
                        for marker in ("503", "unavailable", "429", "resource_exhausted", "rate limit")
                    )
                    if not is_temporary or attempt == 3:
                        break
                    delay = 2 ** attempt
                    st.info(f"Gemini is temporarily busy. Retrying validation in {delay} seconds…")
                    time.sleep(delay)

            if validation_error is None:
                st.success(f"Gemini key validated with {validation_model}.")
            elif any(marker in str(validation_error).lower() for marker in ("503", "unavailable")):
                st.warning(
                    "Gemini is temporarily overloaded (503). Your key has not been confirmed invalid. "
                    "Please wait a little and validate again."
                )
            elif any(marker in str(validation_error).lower() for marker in ("429", "resource_exhausted", "rate limit")):
                st.warning(
                    "Gemini rate limit or quota reached (429). Your key has not been confirmed invalid. "
                    "Check your Google AI Studio quota and try again later."
                )
            else:
                st.error(f"Validation failed: {validation_error}")
    github_token = st.text_input(
        "GitHub Personal Access Token (optional)",
        type="password",
        value=github_token_default,
        help="Raises the GitHub REST API limit. Use a fine-grained token with read-only access to public repository metadata and contents. Never commit it.",
    )
    st.caption("Without a token, GitHub's unauthenticated API limit is much lower.")
    st.markdown("---")
    mongo_uri = st.text_input(
        "MongoDB Atlas standard URI (optional)",
        type="password",
        value=mongo_default,
        help="Use the standard mongodb+srv:// URI from Atlas → Connect → Drivers → Python. Do not use Legacy URI.",
    )
    if mongo_uri.strip():
        with st.spinner("Checking MongoDB Atlas connection…"):
            store = MongoMemoryStore(mongo_uri)
        if store.available:
            st.success("MongoDB Atlas connected · Long-term repository history enabled.")
        else:
            st.warning("MongoDB unavailable; session memory is still active.")
            st.error(store.error or "Connection could not be established.")
            with st.expander("MongoDB troubleshooting", expanded=True):
                st.markdown(
                    "- **Atlas URI:** use the standard `mongodb+srv://` connection string from "
                    "**Database → Connect → Drivers → Python**.\n"
                    "- **Database user:** use a user created under **Security → Database Access**, "
                    "not your Atlas website login.\n"
                    "- **Password:** URL-encode reserved characters such as `@`, `:`, `/`, `#`, "
                    "`?` and `%` in the password.\n"
                    "- **Network Access:** confirm the Streamlit Cloud app can reach Atlas. "
                    "For diagnosis only, `0.0.0.0/0` allows all IPv4 sources; this is less secure.\n"
                    "- **Cluster:** confirm the Atlas cluster is active and not paused."
                )
    else:
        store = MongoMemoryStore(None)
        st.caption("Long-term memory: off · Session memory: on")
    st.markdown("---")
    st.caption("Public repositories only · GitHub token is optional but recommended for higher API limits")


st.title("Repository intelligence, at a glance.")
st.markdown("<p class='muted'>Inspect a public GitHub repository, understand its stack, and ask technical follow-up questions.</p>", unsafe_allow_html=True)

url_col, action_col = st.columns([5, 1.25], vertical_alignment="bottom")
with url_col:
    repo_url = st.text_input("GitHub repository URL", placeholder="https://github.com/owner/repository",
                             value=st.session_state.repo_url, label_visibility="visible")
with action_col:
    analyze_clicked = st.button("Analyze repository", type="primary", use_container_width=True)

if analyze_clicked:
    st.session_state.activity = []
    st.session_state.last_error = None
    try:
        owner, repo = GitHubClient.parse_repo_url(repo_url)
        client = GitHubClient(token=github_token)
        log_activity(f"repository_info → GET /repos/{owner}/{repo}")
        info = client.repository_info(owner, repo)
        log_activity(f"language_analyzer → GET /repos/{owner}/{repo}/languages")
        languages = client.languages(owner, repo)
        log_activity(f"readme_reader → GET /repos/{owner}/{repo}/readme")
        readme = client.readme(owner, repo)
        st.session_state.repo_url = repo_url.strip()
        st.session_state.repo_info = info
        st.session_state.languages = languages
        st.session_state.readme = readme
        st.session_state.analysis = None
        st.session_state.messages = []
        if not gemini_key.strip():
            st.warning("Repository data loaded. Add a Gemini key in the sidebar to generate the AI analysis.")
        elif not selected_gemini_model:
            st.warning("Repository data loaded. Load available Gemini models and select one to generate the AI analysis.")
        else:
            st.session_state.analysis = run_agent_with_live_progress(
                gemini_key,
                lambda analyst: analyst.analyze(repo_url),
                "RepositoryAnalystAgent is preparing the technical report…",
            )
        if store.available:
            store.save("streamlit-user", repo_url.strip(), info)
    except Exception as exc:
        st.session_state.last_error = str(exc)

if st.session_state.last_error:
    st.error(st.session_state.last_error)

info = st.session_state.repo_info
if info:
    st.markdown(f"### [{info['name']}]({info['url']})")
    st.caption(info["description"])
    metrics = st.columns(4)
    metrics[0].metric("⭐ Stars", f"{info['stars']:,}")
    metrics[1].metric("⑂ Forks", f"{info['forks']:,}")
    metrics[2].metric("◉ Open issues", f"{info['open_issues']:,}")
    metrics[3].metric("Owner", info["owner"])

    left, right = st.columns([1.05, 1.4], gap="large")
    with left:
        st.markdown("### Language breakdown")
        if st.session_state.languages:
            df = pd.DataFrame([
                {"Language": name, "Bytes": count}
                for name, count in st.session_state.languages.items()
            ]).sort_values("Bytes", ascending=False)
            fig = px.pie(df, names="Language", values="Bytes", hole=0.52,
                         template="plotly_dark")
            fig.update_layout(margin=dict(t=10, b=10, l=10, r=10), paper_bgcolor="rgba(0,0,0,0)")
            st.plotly_chart(fig, use_container_width=True)
            total = int(df["Bytes"].sum())
            st.dataframe(pd.DataFrame({
                "Language": df["Language"],
                "Approx. share": [f"{v / total:.1%}" if total else "0%" for v in df["Bytes"]]
            }), hide_index=True, use_container_width=True)
            st.caption("Based on GitHub's language byte counts; not a line-of-code measurement.")
        else:
            st.info("No language data returned.")
    with right:
        st.markdown("### AI technical analysis")
        if st.session_state.analysis:
            st.markdown(st.session_state.analysis)
        elif gemini_key.strip() and selected_gemini_model:
            if st.button("Generate AI analysis"):
                try:
                    repository_url_for_worker = st.session_state.repo_url
                    st.session_state.analysis = run_agent_with_live_progress(
                        gemini_key,
                        lambda analyst: analyst.analyze(repository_url_for_worker),
                        "RepositoryAnalystAgent is preparing the technical report…",
                    )
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
        elif gemini_key.strip():
            st.info("Load available Gemini models and select one in the sidebar to generate an AI report.")
        else:
            st.info("Add a Gemini API key in the sidebar to generate an AI report.")
        with st.expander("README source", expanded=False):
            st.markdown(st.session_state.readme[:12000] or "No README available.")

    st.markdown("---")
    st.markdown("### Ask about this repository")
    for item in st.session_state.messages:
        with st.chat_message(item["role"]):
            st.markdown(item["content"])
    question = st.chat_input("Ask about architecture, setup, code organization, or trade-offs…")
    if question:
        st.session_state.messages.append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.markdown(question)
        if not gemini_key.strip():
            answer = "Add your Gemini API key in the sidebar to enable AI follow-up questions."
        elif not selected_gemini_model:
            answer = "Load available Gemini models and select one in the sidebar before asking a question."
        else:
            try:
                with st.chat_message("assistant"):
                    repository_url_for_worker = st.session_state.repo_url
                    conversation_for_worker = list(st.session_state.messages[:-1])
                    answer = run_agent_with_live_progress(
                        gemini_key,
                        lambda analyst: analyst.ask(
                            repository_url_for_worker, question, conversation_for_worker
                        ),
                        "RepositoryAnalystAgent is answering your question…",
                    )
                    st.markdown(answer)
            except Exception as exc:
                answer = f"Sorry, I couldn't complete that request: {exc}"
        st.session_state.messages.append({"role": "assistant", "content": answer})
        if not gemini_key.strip():
            with st.chat_message("assistant"):
                st.markdown(answer)

else:
    st.markdown("""
    <div class="repo-card">
      <h3>Start with a public repository</h3>
      <p class="muted">Enter a GitHub URL above to retrieve live repository metadata, language statistics, and README documentation.</p>
      <p>🧭 Repository overview &nbsp; · &nbsp; 📊 Language mix &nbsp; · &nbsp; 💬 Technical Q&amp;A</p>
    </div>
    """, unsafe_allow_html=True)

with st.expander("Agent activity", expanded=bool(st.session_state.activity)):
    if st.session_state.activity:
        for event in reversed(st.session_state.activity[-30:]):
            st.markdown(f"`{event['time']}` · {event['message']}")
    else:
        st.caption("Tool executions and model retries will appear here.")

button_col1, button_col2 = st.columns(2)
with button_col1:
    if st.button("＋ New chat", use_container_width=True):
        st.session_state.messages = []
        st.rerun()
with button_col2:
    if st.button("Clear analysis", use_container_width=True):
        for key in ("analysis", "repo_info", "languages", "readme", "messages", "activity", "repo_url", "last_error"):
            st.session_state[key] = [] if key in ("messages", "activity") else ({} if key == "languages" else (None if key in ("analysis", "repo_info", "last_error") else ""))
        st.rerun()
