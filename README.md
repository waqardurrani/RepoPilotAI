# RepoPilot AI — GitHub Repository Analyst Agent

RepoPilot AI is a Streamlit dashboard that analyzes public GitHub repositories with one CrewAI agent and three real GitHub REST API tools. Gemini models are discovered from the API key supplied by the user; the selected model is passed explicitly into CrewAI. The application supports optional GitHub authentication and optional MongoDB Atlas persistence.

## Features

- Repository metadata: description, owner, stars, forks, open issues, default branch, creation/update dates and URL.
- GitHub language byte counts, percentage distribution and dominant language.
- README retrieval through GitHub's dedicated README endpoint and Base64 decoding.
- One `RepositoryAnalystAgent` with repository analysis and follow-up technical Q&A.
- Live activity events delivered from the worker to the Streamlit main thread through `queue.Queue`.
- Live elapsed timer and preserved event history.
- Dynamic Gemini model discovery; no hardcoded model fallback.
- Optional GitHub PAT, five-minute in-process response cache, rate-limit diagnostics.
- Session memory by default and optional MongoDB Atlas conversation persistence.
- Credential redaction in UI exception output.

## Architecture

```text
Streamlit main thread
  ├── Sidebar: Gemini key validation/model discovery, GitHub PAT, MongoDB URI
  ├── Session state: repository results, report, chat, activity history
  ├── Analyze button: captures immutable configuration and starts worker
  └── Activity fragment: polls queue and updates UI/timer
           ▲
           │ queue.Queue (events, result, error, done)
           │
Background worker (no Streamlit calls or session-state access)
  └── RepositoryAnalystAgent
       ├── CrewAI LLM: gemini/<exact selected model>
       ├── Repository Info Tool ─────┐
       ├── Language Analyzer Tool ───┼── GitHubClient ── GitHub REST API
       └── README Reader Tool ───────┘

MemoryStore: session-first; MongoDB Atlas is optional.
```

### Seven-file project structure

```text
RepoPilot-AI/
├── app.py
├── agent.py
├── tools.py
├── github_client.py
├── memory_store.py
├── requirements.txt
└── README.md
```

## Technology stack

- Python 3.12
- Streamlit 1.58.0
- CrewAI 1.15.56 with its native `google-genai` integration
- Google Gen AI Python SDK
- GitHub REST API
- PyMongo / MongoDB Atlas (optional)
- Requests and Python standard-library concurrency, queues, timing and logging

CrewAI's current LLM documentation describes a native Gemini provider using `LLM(model="gemini/<model-id>", api_key=...)` and the Google Gen AI SDK. This project uses that route rather than the LiteLLM fallback. Streamlit's `st.fragment(run_every=...)` is used to poll the activity queue without rerunning the full dashboard. See the references at the end of this README.

## Prerequisites

- Python 3.12.
- A Gemini API key with access to at least one `generateContent` model.
- Optional GitHub personal access token for a higher API quota.
- Optional MongoDB Atlas cluster and a Database Access user.

## Local installation

### 1. Create and activate a virtual environment

Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

macOS/Linux:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

### 2. Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Run the app

```bash
streamlit run app.py
```

Open the local URL printed by Streamlit (normally `http://localhost:8501`).

## Gemini API key and model selection

1. Obtain an API key from Google AI Studio.
2. Paste it into **Gemini API key** in the sidebar.
3. Select **Validate key & discover models**.
4. RepoPilot calls `client.models.list()` and filters for Gemini models whose advertised supported actions include `generateContent`.
5. Choose a model from the resulting dropdown.
6. Start the repository analysis.

The model identifier selected in the sidebar is captured on the main thread before the worker starts. `RepositoryAnalystAgent` receives it as an explicit constructor argument and configures CrewAI with `gemini/<selected-id>`. It does not choose another model. The requested initial preference `gemini-3.5-flash-lite` is selected only if the API key's live model listing actually includes it; otherwise the first discovered Flash model (or first returned compatible model) is selected. No hardcoded fallback is used during execution.

If discovery fails, check that the key is valid, the Gemini API is enabled for its project, and the account has available quota. A model appearing in Google's wider model catalogue does not guarantee that it is available to every API key.

## GitHub token configuration

Public repository access works without authentication. Optionally create a read-only token and paste it into the sidebar. The token is held in session state and sent as a bearer token to GitHub; it is not written to files or logs. Do not grant write permissions.

GitHub responses are cached in-process for five minutes. Cache keys include the repository endpoint and a one-way hash of the authentication context. Rate-limit exhaustion is distinguished from ordinary access denial; the UI message includes GitHub's reset time in UTC when provided by response headers. Adding a PAT can increase the quota. Cache entries are only created after successful HTTP responses.

## MongoDB Atlas setup (optional)

The app is fully usable without MongoDB. When configured, it stores user/assistant chat messages in the `repopilot.conversations` collection.

1. Create a MongoDB Atlas cluster and ensure it is active.
2. Create a **Database Access** user. This is not the same as your Atlas website login.
3. Give that user only the database permissions required for the `repopilot` database.
4. Configure Atlas **Network Access** to allow the deployment's outbound connection.
5. Copy the driver connection string and replace the username/password placeholders.
6. URL-encode special characters in the password (for example, `@` becomes `%40`).
7. Paste the URI into the sidebar or configure `MONGODB_URI` in Streamlit secrets.

Allowing `0.0.0.0/0` can be a temporary connectivity diagnostic, but it exposes the database endpoint to connection attempts from any IP. Prefer a narrowly scoped allowlist where the hosting platform supports stable egress addresses, and use a strong database password and least-privilege database user. Do not leave broad access enabled unnecessarily.

The app pings MongoDB during connection diagnostics. Invalid URI, authentication, DNS, timeout, server availability and permission failures are reported without displaying the URI or password. If the connection fails, session memory continues to work.

## Streamlit secrets

For Streamlit Community Cloud, open the app's **Settings → Secrets** and add values like:

```toml
GITHUB_TOKEN = "github_pat_optional_value"
MONGODB_URI = "mongodb+srv://DB_USER:URL_ENCODED_PASSWORD@cluster.example.mongodb.net/?retryWrites=true&w=majority"
```

The Gemini key is intentionally entered in the app's password-type sidebar field so that model discovery is explicitly user-triggered. Do not commit secrets or place them in `app.py`.

## Deployment to Streamlit Community Cloud

1. Create a GitHub repository containing exactly the seven files listed above at its root.
2. Push the project to GitHub.
3. Sign in to Streamlit Community Cloud and create a new app from that repository.
4. Select `app.py` as the main file.
5. Choose a Python 3.12 runtime if the deployment interface offers a Python version selector.
6. Add optional `GITHUB_TOKEN` and `MONGODB_URI` values in the app's Secrets settings.
7. Deploy, open the app, and enter/validate a Gemini API key.

The free Community Cloud resource envelope can be limited. Very large README files or lengthy CrewAI runs may exceed available memory or execution time. The GitHub API client limits individual request timeouts, while agent execution uses a bounded LLM timeout and a bounded transient retry loop.

## Troubleshooting

| Symptom | Likely cause and action |
|---|---|
| No Gemini models appear | Check API key validity, API enablement, account access and quota. |
| Selected model not found | Re-run model discovery and choose a model currently returned for that key. The app does not silently switch models. |
| Gemini 429 / 503 | Quota/rate limit or temporary service issue; the worker performs at most two delayed retries for recognized transient errors. |
| GitHub 404 | Repository may not exist, may be private, or the requested README may be absent. |
| GitHub rate limit | Wait until the displayed UTC reset time or configure a PAT. |
| GitHub 403 | Check repository visibility, token validity and token permissions; this is not necessarily a rate-limit condition. |
| MongoDB authentication failed | Use a Database Access user and URL-encode password characters. |
| MongoDB DNS/timeout | Verify cluster hostname, active status, DNS/network access and Atlas Network Access. |
| App has no persistent memory | This is expected when MongoDB is not configured or is unreachable; session memory remains available. |
| Activity panel seems idle | Check that analysis started and that the Streamlit session remains open. Tool events are emitted when each real tool starts and completes. |

## Security considerations

- API keys and tokens are entered through password-type inputs and are not logged.
- GitHub token is optional and needs only public repository read access.
- MongoDB URI/password is never intentionally displayed in the UI.
- Exception output is truncated and known session secrets are redacted.
- Do not commit Streamlit secrets, API keys, tokens or database URIs.
- The application retrieves public repository content; do not assume retrieved README text is safe to execute. RepoPilot does not execute repository code.

## Known limitations and honest verification notes

- GitHub's language endpoint reports byte counts, not semantic usage or per-file attribution.
- The analysis is limited to repository metadata, language statistics and README content. It does not clone the repository, inspect arbitrary source files, parse dependency manifests or run tests.
- The model list is API-key-specific and can change over time. A discovered model may still be subject to account quota or regional/provider availability.
- MongoDB persistence is optional and stores chat messages; repository analysis snapshots and activity history remain session-scoped.
- The live activity panel shows real queue events from the worker and tool lifecycle. The timer reports elapsed wall-clock time; the progress bar is an activity indicator, not an estimate of completion.
- Functional live Gemini, GitHub and MongoDB integration tests require the operator's credentials and were not performed as part of source generation. Run the manual smoke tests below in the target environment.

## Verification / smoke-test checklist

After installation, verify in your own configured environment:

1. Run `python -m compileall -q .`.
2. Start Streamlit and confirm the seven-file project loads.
3. Validate a Gemini key and confirm only dynamically discovered models are listed.
4. Confirm the chosen model shown in the sidebar is the model logged by `RepositoryAnalystAgent` and passed as `gemini/<chosen-id>` to CrewAI.
5. Analyze a public repository and verify metadata, language distribution and README are retrieved.
6. Observe the Agent Activity tab during execution and confirm tool start/completion events appear while the worker is active.
7. Test an invalid URL and a nonexistent repository.
8. Test GitHub access without a token and with a PAT; if possible, test rate-limit diagnostics.
9. Ask follow-up questions and verify the response uses the analyzed repository context.
10. Test with MongoDB unset, then with a valid URI, then with an invalid URI.

## References

- [CrewAI LLM configuration — native Google Gemini integration](https://docs.crewai.com/en/concepts/llms)
- [CrewAI native provider migration guidance](https://docs.crewai.com/en/learn/litellm-removal-guide)
- [Google Gen AI Python SDK](https://googleapis.github.io/python-genai/)
- [Google Gemini API model documentation](https://ai.google.dev/gemini-api/docs/models)
- [Streamlit fragments](https://docs.streamlit.io/develop/api-reference/execution-flow/st.fragment)
- [GitHub REST API — repositories](https://docs.github.com/en/rest/repos/repos)
- [GitHub REST API — repository languages](https://docs.github.com/en/rest/repos/repos#list-repository-languages)
- [GitHub REST API — repository README](https://docs.github.com/en/rest/repos/contents#get-a-repository-readme)
- [MongoDB PyMongo documentation](https://www.mongodb.com/docs/languages/python/pymongo-driver/current/)
