# RepoPilot AI — GitHub Repository Analyst

RepoPilot AI is a Streamlit chatbot dashboard powered by one CrewAI agent, Gemini, and the GitHub REST API. It inspects public repositories without requiring a GitHub token; an optional fine-grained token increases the API rate limit.

## Features

- **Repository info:** name, description, stars, forks, open issues, owner and metadata.
- **Language analyzer:** GitHub language byte counts and approximate percentage share.
- **README reader:** retrieves and base64-decodes the repository README.
- **RepositoryAnalystAgent:** uses all three tools for an evidence-based report and follow-up Q&A.
- Session-based short-term conversation memory.
- Optional MongoDB Atlas repository history.
- Optional GitHub token authentication, 5-minute in-process API response cache, and clear rate-limit reset messages.
- Gemini retry/backoff for transient 429/503 failures using the exact model selected in the sidebar.
- Gemini model discovery from the Google API; no silent hardcoded model substitution.
- Live Agent Activity events, a running elapsed-time display, and persistent per-session activity history.
- Streamlit dashboard with repository metrics, language chart, chat and activity log.

## Requirements

- Python 3.12
- Gemini API key from Google AI Studio
- Internet access to GitHub and Gemini
- MongoDB Atlas is optional

## Run locally

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
source .venv/bin/activate

python -m pip install --upgrade pip
pip install -r requirements.txt
streamlit run app.py
```

Open the local URL printed by Streamlit (normally `http://localhost:8501`). Paste your Gemini API key in the sidebar. The key is held in Streamlit session memory and is not written to the project files. You can also set `GEMINI_API_KEY` in your environment before launching.

Paste a public repository URL, for example `https://github.com/streamlit/streamlit`, and choose **Analyze repository**.

## Deploy using a browser (Streamlit Community Cloud)

1. Create or sign in to a GitHub account and create a **public** repository, e.g. `repopilot-ai`.
2. On GitHub, choose **Add file → Upload files** and upload the seven project files from this ZIP into the repository root. Commit the files.
3. Visit [Streamlit Community Cloud](https://share.streamlit.io/) and sign in with GitHub.
4. Select **Create app**, choose the repository, branch (usually `main`), and `app.py` as the main file.
5. Open **Advanced settings** before deploying if you want to add secrets. Add:
   ```toml
   GEMINI_API_KEY = "your-gemini-api-key"
   MONGODB_URI = "your-mongodb-atlas-connection-string"
   GITHUB_TOKEN = "your-read-only-github-token"
   ```
   MongoDB is optional. Alternatively, enter the Gemini key in the app sidebar after launch.
6. Select **Deploy**. Streamlit installs packages from `requirements.txt`. When deployment finishes, open the generated app URL.

In GitHub, create a fine-grained Personal Access Token with access limited to public repositories and read-only **Metadata** and **Contents** permissions. Paste it into the optional GitHub token field in the sidebar, or add it as `GITHUB_TOKEN` in Streamlit secrets. Do not grant write permissions. Never commit API keys, GitHub tokens, MongoDB credentials, or a `.env` file to GitHub. If a credential is accidentally committed, revoke/rotate it immediately.

## Optional MongoDB Atlas

Create a free Atlas cluster, create a database user, and allow network access for Streamlit Community Cloud. In Atlas choose **Database → Connect → Drivers → Python** and copy the standard `mongodb+srv://` URI (not Legacy URI). Use the database user's username/password, not your Atlas website login. URL-encode reserved characters in the password. Add the URI as `MONGODB_URI` in Streamlit secrets or paste it into the sidebar. Streamlit Community Cloud outbound IPs may vary; `0.0.0.0/0` can be used only as a temporary diagnostic allowlist because it permits all IPv4 addresses. The app now displays a sanitized diagnosis when a connection fails. The app checks connectivity and stores repository metadata history. If MongoDB is unset or unavailable, the app continues with session-only memory.

## Architecture

```text
Streamlit UI (app.py)
   ├── GitHub REST client (github_client.py)
   ├── RepositoryAnalystAgent (agent.py)
   │      └── CrewAI tools (tools.py)
   │             ├── repository_info
   │             ├── language_analyzer
   │             └── readme_reader
   └── Optional MongoDB memory (memory_store.py)
```

## Notes and limitations

- GitHub public unauthenticated API rate limits apply. The app surfaces rate-limit errors and asks you to retry later.
- GitHub language values are bytes attributed by GitHub, not exact lines or file counts.
- README input is capped to avoid excessively large prompts.
- Gemini model availability and quota vary by Google account and region. Use **Load available Gemini models** to retrieve model IDs available to your key. The agent uses exactly the selected model and retries transient 429/503 errors with exponential backoff; it does not silently switch models.
- Conversation memory is kept in Streamlit session state; it is not a durable user identity system. Optional MongoDB currently stores repository metadata history, not chat transcripts or sensitive credentials.
- This project uses CrewAI/LiteLLM's Gemini provider integration. Dependency APIs can evolve; pin tested versions in production after validating your deployment environment.

## Troubleshooting

- **No Gemini model selected:** enter your API key, choose **Load available Gemini models**, and select one of the returned models.
- **Gemini 429/503:** wait for quota/service recovery; the agent retries the selected model. Check Google AI Studio quota and model access.
- **GitHub 403/429:** add a fine-grained `GITHUB_TOKEN` with read-only public repository access; otherwise wait until the reset time shown in the error. Responses are cached in-process for five minutes to reduce repeated requests.
- **Repository not found:** confirm the URL and that the repository is public.
- **Dependency build failure:** use Python 3.12 and redeploy after reviewing the Streamlit build logs.
