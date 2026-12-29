# RepoPilot AI — GitHub Repository Analyst

RepoPilot AI is a Streamlit chatbot dashboard powered by one CrewAI agent, Gemini, and the unauthenticated GitHub REST API. It inspects public repositories without requiring a GitHub token.

## Features

- **Repository info:** name, description, stars, forks, open issues, owner and metadata.
- **Language analyzer:** GitHub language byte counts and approximate percentage share.
- **README reader:** retrieves and base64-decodes the repository README.
- **RepositoryAnalystAgent:** uses all three tools for an evidence-based report and follow-up Q&A.
- Session-based short-term conversation memory.
- Optional MongoDB Atlas repository history.
- Gemini retry/backoff for transient 429/503 failures and model fallback.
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
   ```
   MongoDB is optional. Alternatively, enter the Gemini key in the app sidebar after launch.
6. Select **Deploy**. Streamlit installs packages from `requirements.txt`. When deployment finishes, open the generated app URL.

Never commit API keys, MongoDB credentials, or a `.env` file to GitHub. If a credential is accidentally committed, revoke/rotate it immediately.

## Optional MongoDB Atlas

Create a free Atlas cluster, create a database user, allow network access for Streamlit Community Cloud, and copy the connection string. Add it as `MONGODB_URI` in Streamlit secrets or paste it into the sidebar. The app checks connectivity and stores repository metadata history. If MongoDB is unset or unavailable, the app continues with session-only memory.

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
- Gemini model availability and quota vary by Google account and region. The agent retries transient 429/503 errors with exponential backoff and then tries the fallback model. The exact model IDs may change as Google retires models.
- Conversation memory is kept in Streamlit session state; it is not a durable user identity system. Optional MongoDB currently stores repository metadata history, not chat transcripts or sensitive credentials.
- This project uses CrewAI/LiteLLM's Gemini provider integration. Dependency APIs can evolve; pin tested versions in production after validating your deployment environment.

## Troubleshooting

- **Gemini 429/503:** wait for quota/service recovery; the agent retries and switches model. Check Google AI Studio quota and model access.
- **GitHub 403:** public unauthenticated rate limit may have been reached.
- **Repository not found:** confirm the URL and that the repository is public.
- **Dependency build failure:** use Python 3.12 and redeploy after reviewing the Streamlit build logs.
