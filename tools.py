"""CrewAI-compatible GitHub repository tools."""
from __future__ import annotations

import queue
from typing import Any, Type

from pydantic import BaseModel, Field, PrivateAttr
from crewai.tools import BaseTool

from github_client import GitHubClient, parse_repository_url


class RepositoryURLInput(BaseModel):
    repository_url: str = Field(..., description="Canonical or standard GitHub repository URL, e.g. https://github.com/owner/repo")


class _GitHubTool(BaseTool):
    client: Any = Field(exclude=True)
    activity_queue: Any = Field(default=None, exclude=True)

    def _emit(self, event: str, detail: str, status: str = "info") -> None:
        if self.activity_queue is not None:
            self.activity_queue.put({"type": "activity", "event": event, "detail": detail, "status": status})

    def _target(self, repository_url: str) -> tuple[str, str]:
        owner, repo, _ = parse_repository_url(repository_url)
        return owner, repo


class RepositoryInfoTool(_GitHubTool):
    name: str = "Repository Info Tool"
    description: str = "Fetch repository metadata from the GitHub REST API: owner, description, stars, forks, open issues, branch, dates and URL."
    args_schema: Type[BaseModel] = RepositoryURLInput

    def _run(self, repository_url: str) -> str:
        self._emit("tool_started", "Fetching repository metadata with Repository Info Tool.", "running")
        try:
            owner, repo = self._target(repository_url)
            result = self.client.repository_info(owner, repo)
            self._emit("tool_completed", "Repository Info Tool completed successfully.", "success")
            return str(result)
        except Exception as exc:
            self._emit("tool_failed", f"Repository Info Tool failed: {exc}", "error")
            raise


class LanguageAnalyzerTool(_GitHubTool):
    name: str = "Language Analyzer Tool"
    description: str = "Retrieve GitHub language byte statistics and calculate each language's percentage and the dominant language."
    args_schema: Type[BaseModel] = RepositoryURLInput

    def _run(self, repository_url: str) -> str:
        self._emit("tool_started", "Retrieving programming language statistics.", "running")
        try:
            owner, repo = self._target(repository_url)
            result = self.client.languages(owner, repo)
            self._emit("tool_completed", "Language Analyzer Tool completed successfully.", "success")
            return str(result)
        except Exception as exc:
            self._emit("tool_failed", f"Language Analyzer Tool failed: {exc}", "error")
            raise


class ReadmeReaderTool(_GitHubTool):
    name: str = "README Reader Tool"
    description: str = "Retrieve and decode the repository README using GitHub's dedicated REST API endpoint."
    args_schema: Type[BaseModel] = RepositoryURLInput

    def _run(self, repository_url: str) -> str:
        self._emit("tool_started", "Retrieving repository README.", "running")
        try:
            owner, repo = self._target(repository_url)
            result = self.client.readme(owner, repo)
            self._emit("tool_completed", "README Reader Tool completed successfully.", "success")
            return str(result)
        except Exception as exc:
            # A missing README is a legitimate repository condition; explain it to the agent.
            from github_client import GitHubAPIError
            if isinstance(exc, GitHubAPIError) and exc.status_code == 404:
                self._emit("tool_completed", "README endpoint returned 404; repository has no accessible README.", "warning")
                return "No README is available for this repository. Do not infer documentation content."
            self._emit("tool_failed", f"README Reader Tool failed: {exc}", "error")
            raise
