"""CrewAI tools backed by the public GitHub REST API."""
from __future__ import annotations

import json
from typing import Any, Callable, Type

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from github_client import GitHubClient


class RepoInput(BaseModel):
    repository_url: str = Field(..., description="Public GitHub repository URL")


class RepositoryInfoTool(BaseTool):
    name: str = "repository_info"
    description: str = "Fetch repository name, description, stars, forks, open issues, owner and metadata from GitHub."
    args_schema: Type[BaseModel] = RepoInput
    client: Any = None
    activity: Any = None

    def __init__(self, client: GitHubClient | None = None, activity: Callable[[str], None] | None = None):
        super().__init__(client=client or GitHubClient(), activity=activity)

    def _run(self, repository_url: str) -> str:
        owner, repo = self.client.parse_repo_url(repository_url)
        if self.activity:
            self.activity(f"repository_info started → GET /repos/{owner}/{repo}")
        try:
            result = self.client.repository_info(owner, repo)
            if self.activity:
                self.activity("repository_info completed successfully")
            return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            if self.activity:
                self.activity(f"repository_info failed: {type(exc).__name__}: {exc}")
            raise


class LanguageAnalyzerTool(BaseTool):
    name: str = "language_analyzer"
    description: str = "Retrieve programming languages and their byte counts from GitHub. Explain relative usage."
    args_schema: Type[BaseModel] = RepoInput
    client: Any = None
    activity: Any = None

    def __init__(self, client: GitHubClient | None = None, activity: Callable[[str], None] | None = None):
        super().__init__(client=client or GitHubClient(), activity=activity)

    def _run(self, repository_url: str) -> str:
        owner, repo = self.client.parse_repo_url(repository_url)
        if self.activity:
            self.activity(f"language_analyzer started → GET /repos/{owner}/{repo}/languages")
        try:
            values = self.client.languages(owner, repo)
        except Exception as exc:
            if self.activity:
                self.activity(f"language_analyzer failed: {type(exc).__name__}: {exc}")
            raise
        total = sum(values.values())
        result = {
            "bytes_by_language": values,
            "percent_by_language": {
                key: round(value / total * 100, 2) if total else 0
                for key, value in values.items()
            },
            "note": "GitHub language byte counts are an approximation, not a source-file count.",
        }
        if self.activity:
            self.activity("language_analyzer completed successfully")
        return json.dumps(result, ensure_ascii=False)


class ReadmeInput(RepoInput):
    max_characters: int = Field(12000, ge=1000, le=30000, description="Maximum README characters returned")


class READMEReaderTool(BaseTool):
    name: str = "readme_reader"
    description: str = "Fetch and decode the repository README markdown from GitHub for documentation analysis."
    args_schema: Type[BaseModel] = ReadmeInput
    client: Any = None
    activity: Any = None

    def __init__(self, client: GitHubClient | None = None, activity: Callable[[str], None] | None = None):
        super().__init__(client=client or GitHubClient(), activity=activity)

    def _run(self, repository_url: str, max_characters: int = 12000) -> str:
        owner, repo = self.client.parse_repo_url(repository_url)
        if self.activity:
            self.activity(f"readme_reader started → GET /repos/{owner}/{repo}/readme")
        try:
            content = self.client.readme(owner, repo)
            if self.activity:
                self.activity("readme_reader completed successfully")
            return content[:max_characters]
        except Exception as exc:
            if self.activity:
                self.activity(f"readme_reader failed: {type(exc).__name__}: {exc}")
            raise
