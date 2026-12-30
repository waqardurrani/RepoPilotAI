"""Single-agent CrewAI orchestration for RepoPilot AI."""
from __future__ import annotations

import logging
import queue
import time
from typing import Any

from crewai import Agent, Crew, LLM, Process, Task

from github_client import GitHubClient, parse_repository_url
from tools import LanguageAnalyzerTool, ReadmeReaderTool, RepositoryInfoTool

logger = logging.getLogger("repopilot")


class RepositoryAnalystAgent:
    """Build and run exactly one repository analyst using the explicitly selected model."""

    def __init__(self, api_key: str, selected_model: str, github_token: str | None = None,
                 activity_queue: queue.Queue | None = None, timeout: int = 240):
        if not api_key or not api_key.strip():
            raise ValueError("A Gemini API key is required.")
        if not selected_model or not selected_model.strip():
            raise ValueError("Select a Gemini model before starting the agent.")
        self.api_key = api_key.strip()
        self.selected_model = selected_model.strip().removeprefix("models/")
        self.activity_queue = activity_queue
        self.timeout = timeout
        self.github = GitHubClient(github_token)
        self._emit("agent_initialized", "RepositoryAnalystAgent initialized.")
        # This exact selected ID is passed through; there is deliberately no fallback.
        crewai_model = f"gemini/{self.selected_model}"
        logger.info("Starting RepositoryAnalystAgent with selected Gemini model: %s", crewai_model)
        self._emit("model_confirmed", f"Selected Gemini model confirmed: {self.selected_model}.")
        llm = LLM(model=crewai_model, api_key=self.api_key, timeout=self.timeout,
                  max_output_tokens=8192, temperature=0.2)
        self.tools = [
            RepositoryInfoTool(client=self.github, activity_queue=self.activity_queue),
            LanguageAnalyzerTool(client=self.github, activity_queue=self.activity_queue),
            ReadmeReaderTool(client=self.github, activity_queue=self.activity_queue),
        ]
        self.agent = Agent(
            role="GitHub Repository Analyst",
            goal="Produce accurate, evidence-grounded technical analysis of GitHub repositories.",
            backstory=("You are a careful senior software architect. You inspect repository metadata, "
                       "language statistics and README content using the supplied GitHub tools. "
                       "You distinguish retrieved facts from reasoned assessment and state limitations."),
            llm=llm, tools=self.tools, allow_delegation=False, verbose=False, max_iter=10,
        )

    def _emit(self, event: str, detail: str, status: str = "info") -> None:
        if self.activity_queue is not None:
            self.activity_queue.put({"type": "activity", "event": event, "detail": detail, "status": status})

    @staticmethod
    def _is_transient_llm_error(exc: Exception) -> bool:
        message = str(exc).lower()
        return any(token in message for token in ("429", "503", "resource_exhausted", "unavailable", "too many requests"))

    def _run_crew(self, task_description: str, expected_output: str, repository_url: str,
                  context: str | None = None) -> str:
        task = Task(
            description=task_description,
            expected_output=expected_output,
            agent=self.agent,
            context=[] if not context else None,
            callback=lambda _output: self._emit("task_completed", "Agent task completed.", "success"),
        )
        if context:
            task.description += "\n\nPreviously retrieved repository context and conversation:\n" + context
        crew = Crew(agents=[self.agent], tasks=[task], process=Process.sequential, verbose=False)
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                self._emit("analysis_request", "Sending the task to the selected Gemini model.", "running")
                output = crew.kickoff(inputs={"repository_url": repository_url})
                raw = getattr(output, "raw", None) or str(output)
                if not raw.strip():
                    raise RuntimeError("Gemini returned an empty analysis.")
                return raw
            except Exception as exc:
                last_error = exc
                if attempt < 2 and self._is_transient_llm_error(exc):
                    delay = 2 ** attempt
                    self._emit("retry", f"Transient Gemini service/rate-limit error; retrying in {delay} seconds (attempt {attempt + 2}/3).", "warning")
                    time.sleep(delay)
                    continue
                raise
        raise RuntimeError("Agent execution failed.") from last_error

    def analyze(self, repository_url: str) -> dict[str, Any]:
        owner, repo, canonical = parse_repository_url(repository_url)
        self._emit("repository_validated", f"Validated repository address: {canonical}.")
        self._emit("analysis_started", "Preparing repository analysis.", "running")
        prompt = (
            f"Analyze {canonical}. You MUST use all three supplied tools: Repository Info Tool, "
            "Language Analyzer Tool, and README Reader Tool. Pass repository_url='{canonical}' "
            "to each tool. Then write a structured report with: repository purpose and overview; "
            "metadata; language distribution with percentages; technologies/frameworks only when "
            "supported by retrieved documentation or metadata; architecture and structure only "
            "when evidenced; strengths; limitations/risks; and unanswered questions. Clearly label "
            "inferences and never claim to have inspected source files or dependencies unless retrieved."
        )
        report = self._run_crew(
            prompt,
            "A concise but substantive technical repository report grounded in the three tool outputs.",
            canonical,
        )
        # These calls use the same 5-minute response cache populated by the real tools.
        info = self.github.repository_info(owner, repo)
        languages = self.github.languages(owner, repo)
        try:
            readme = self.github.readme(owner, repo)
        except Exception:
            readme = {"content": "No README content could be retrieved."}
        self._emit("report_completed", "Technical report completed.", "success")
        return {"repository_url": canonical, "repository_info": info,
                "languages": languages, "readme": readme, "report": report,
                "model": self.selected_model}

    def answer_question(self, repository_url: str, repository_context: str,
                        conversation: list[dict[str, str]], question: str) -> str:
        history = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in conversation[-8:])
        context = repository_context + "\n\nRecent conversation:\n" + history
        prompt = (
            "Answer the user's technical question using the retrieved repository context. "
            "Use the GitHub tools if the context does not contain sufficient evidence. "
            "Do not invent source-code or dependency details. State uncertainty explicitly.\n\n"
            f"User question: {question}"
        )
        return self._run_crew(prompt, "A direct, evidence-grounded answer.", repository_url, context)
