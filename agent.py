"""CrewAI repository analyst with Gemini selected-model retry handling."""
from __future__ import annotations

import os
import random
import time
from typing import Callable

from crewai import Agent, Crew, Process, Task, LLM

from github_client import GitHubClient
from tools import LanguageAnalyzerTool, READMEReaderTool, RepositoryInfoTool


def _is_retryable(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(token in message for token in ("503", "429", "resource_exhausted", "unavailable", "rate limit", "overloaded"))


class RepositoryAnalystAgent:
    """Builds a single CrewAI agent and delegates repository inspection to three real tools."""

    def __init__(self, api_key: str, activity: Callable[[str], None] | None = None,
                 model: str | None = None, github_token: str | None = None):
        if not api_key or not api_key.strip():
            raise ValueError("A Gemini API key is required to ask the analyst.")
        self.api_key = api_key.strip()
        self.selected_model = (model or "").strip().removeprefix("models/").removeprefix("gemini/")
        if not self.selected_model:
            raise ValueError("Select a Gemini model in the sidebar before running the analyst.")
        self.activity = activity or (lambda _message: None)
        self.client = GitHubClient(token=github_token)
        self.tools = [
            RepositoryInfoTool(self.client, self.activity),
            LanguageAnalyzerTool(self.client, self.activity),
            READMEReaderTool(self.client, self.activity),
        ]

    def analyze(self, repository_url: str) -> str:
        prompt = (
            f"Analyze this public GitHub repository: {repository_url}\n"
            "Use all three tools: repository_info, language_analyzer, and readme_reader. "
            "Then provide a concise technical report with: purpose and project overview; "
            "repository health signals (stars, forks, open issues); language mix; README-based "
            "setup/usage and architecture clues; strengths, risks, and useful next steps. "
            "Clearly distinguish evidence from reasonable inference. Do not invent files, "
            "dependencies, benchmarks, or features not supported by the tool output."
        )
        return self._run_with_fallback(prompt)

    def ask(self, repository_url: str, question: str, conversation: list[dict[str, str]]) -> str:
        history = "\n".join(
            f"{item.get('role', 'user')}: {item.get('content', '')}" for item in conversation[-12:]
        )
        prompt = (
            f"Repository: {repository_url}\nRecent conversation:\n{history}\n\n"
            f"User's technical question: {question}\n"
            "Use the GitHub tools when current repository facts or documentation are needed. "
            "Answer accurately, explain uncertainty, and keep the answer focused."
        )
        return self._run_with_fallback(prompt)

    def _run_with_fallback(self, prompt: str) -> str:
        """Run CrewAI with exactly the model selected in the Streamlit sidebar.

        Retry transient service/quota failures, but never silently switch models:
        the sidebar selection is the single source of truth.
        """
        last_error: Exception | None = None
        model = self.selected_model
        for attempt in range(3):
            try:
                self.activity(
                    f"Starting RepositoryAnalystAgent with selected model {model} "
                    f"(attempt {attempt + 1}/3)"
                )
                llm = LLM(
                    model=f"gemini/{model}",
                    api_key=self.api_key,
                    temperature=0.2,
                    max_tokens=4096,
                )
                analyst = Agent(
                    role="GitHub Repository Analyst",
                    goal="Inspect public GitHub repositories and answer technical questions with verifiable evidence.",
                    backstory="You are a careful senior software engineer and open-source maintainer.",
                    tools=self.tools,
                    llm=llm,
                    verbose=False,
                    allow_delegation=False,
                )
                task = Task(
                    description=prompt,
                    expected_output="A clear, structured, evidence-based technical answer in Markdown.",
                    agent=analyst,
                )
                crew = Crew(agents=[analyst], tasks=[task], process=Process.sequential, verbose=False)
                self.activity("CrewAI is running the repository analysis task; tool events will appear as they execute.")
                result = crew.kickoff()
                self.activity("CrewAI task finished; formatting the final technical answer.")
                return str(getattr(result, "raw", result))
            except Exception as exc:
                last_error = exc
                if not _is_retryable(exc) or attempt == 2:
                    raise RuntimeError(
                        f"Gemini/CrewAI request failed using the selected model "
                        f"'{model}': {exc}. Choose a currently available model in the sidebar, "
                        "then retry."
                    ) from exc
                delay = min(2 ** attempt + random.random(), 8)
                self.activity(f"Gemini temporarily unavailable; retrying selected model in {delay:.1f}s")
                time.sleep(delay)
        raise RuntimeError(
            f"Selected Gemini model '{model}' failed after retries: {last_error}"
        ) from last_error
