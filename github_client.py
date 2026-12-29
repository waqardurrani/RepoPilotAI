"""Small, unauthenticated GitHub REST API client for public repositories."""
from __future__ import annotations

import base64
import re
from typing import Any
from urllib.parse import urlparse

import requests


class GitHubAPIError(RuntimeError):
    """Raised when GitHub returns an unsuccessful response."""


class GitHubClient:
    BASE_URL = "https://api.github.com"

    def __init__(self, timeout: int = 20) -> None:
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "RepoPilot-AI",
        })
        self.timeout = timeout

    @staticmethod
    def parse_repo_url(url: str) -> tuple[str, str]:
        value = url.strip()
        if not value:
            raise ValueError("Enter a GitHub repository URL.")
        if "://" not in value:
            value = "https://" + value
        parsed = urlparse(value)
        if parsed.netloc.lower() not in {"github.com", "www.github.com"}:
            raise ValueError("URL must point to github.com.")
        parts = [p for p in parsed.path.strip("/").split("/") if p]
        if len(parts) < 2:
            raise ValueError("Use a repository URL such as https://github.com/owner/repo.")
        owner, repo = parts[0], re.sub(r"\.git$", "", parts[1])
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", owner) or not re.fullmatch(r"[A-Za-z0-9_.-]+", repo):
            raise ValueError("The repository URL contains invalid owner or repository characters.")
        return owner, repo

    def _get(self, path: str) -> Any:
        response = self.session.get(f"{self.BASE_URL}{path}", timeout=self.timeout)
        if response.status_code == 404:
            raise GitHubAPIError("Repository or resource not found. Confirm it is public.")
        if response.status_code == 403:
            remaining = response.headers.get("X-RateLimit-Remaining")
            raise GitHubAPIError(
                "GitHub rate limit or access restriction reached"
                + (f" (remaining: {remaining})" if remaining is not None else "")
                + ". Wait and retry."
            )
        try:
            response.raise_for_status()
        except requests.RequestException as exc:
            raise GitHubAPIError(f"GitHub API request failed: {exc}") from exc
        return response.json()

    def repository_info(self, owner: str, repo: str) -> dict[str, Any]:
        data = self._get(f"/repos/{owner}/{repo}")
        return {
            "name": data.get("full_name", f"{owner}/{repo}"),
            "description": data.get("description") or "No description provided.",
            "stars": data.get("stargazers_count", 0),
            "forks": data.get("forks_count", 0),
            "open_issues": data.get("open_issues_count", 0),
            "owner": (data.get("owner") or {}).get("login", owner),
            "url": data.get("html_url", f"https://github.com/{owner}/{repo}"),
            "default_branch": data.get("default_branch", "main"),
            "updated_at": data.get("updated_at"),
            "license": (data.get("license") or {}).get("spdx_id"),
        }

    def languages(self, owner: str, repo: str) -> dict[str, int]:
        result = self._get(f"/repos/{owner}/{repo}/languages")
        return {str(k): int(v) for k, v in result.items()}

    def readme(self, owner: str, repo: str) -> str:
        data = self._get(f"/repos/{owner}/{repo}/readme")
        encoded = data.get("content", "")
        if not encoded:
            return "This repository does not have a readable README."
        try:
            content = base64.b64decode(encoded).decode("utf-8", errors="replace")
        except (ValueError, TypeError) as exc:
            raise GitHubAPIError("GitHub returned an invalid README encoding.") from exc
        return content[:30000]
