"""GitHub REST client with optional authentication, shared TTL cache, and clear rate-limit errors."""
from __future__ import annotations

import base64
import hashlib
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import requests


class GitHubAPIError(RuntimeError):
    """Raised when GitHub returns an unsuccessful response."""


class GitHubClient:
    BASE_URL = "https://api.github.com"
    _cache: dict[str, tuple[float, Any]] = {}
    _cache_lock = threading.Lock()
    CACHE_TTL_SECONDS = 300

    def __init__(self, timeout: int = 20, token: str | None = None) -> None:
        self.session = requests.Session()
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "RepoPilot-AI",
        }
        if token and token.strip():
            headers["Authorization"] = f"Bearer {token.strip()}"
        self.session.headers.update(headers)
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

    @staticmethod
    def _rate_limit_message(response: requests.Response) -> str:
        remaining = response.headers.get("X-RateLimit-Remaining", "unknown")
        reset = response.headers.get("X-RateLimit-Reset")
        resource = response.headers.get("X-RateLimit-Resource", "core")
        reset_text = "reset time unavailable"
        if reset and reset.isdigit():
            reset_dt = datetime.fromtimestamp(int(reset), tz=timezone.utc)
            reset_text = f"resets at {reset_dt.strftime('%Y-%m-%d %H:%M:%S UTC')}"
        detail = ""
        try:
            detail = (response.json().get("message") or "").strip()
        except (ValueError, AttributeError):
            pass
        if response.status_code == 429 or remaining == "0":
            return (
                f"GitHub {resource} API rate limit exhausted (remaining: {remaining}; {reset_text}). "
                "Add a GitHub token in the sidebar or wait until the reset time."
            )
        return f"GitHub denied this request (HTTP 403). {detail or 'Check token permissions and repository access.'}"

    def _get(self, path: str) -> Any:
        auth = self.session.headers.get("Authorization", "")
        # Avoid sharing cached private/rate-limited responses between distinct PATs.
        auth_key = hashlib.sha256(auth.encode("utf-8")).hexdigest()[:12] if auth else "anonymous"
        cache_key = f"{auth_key}:{path}"
        now = time.monotonic()
        with self._cache_lock:
            cached = self._cache.get(cache_key)
            if cached and now - cached[0] < self.CACHE_TTL_SECONDS:
                return cached[1]
            if cached:
                self._cache.pop(cache_key, None)

        try:
            response = self.session.get(f"{self.BASE_URL}{path}", timeout=self.timeout)
        except requests.RequestException as exc:
            raise GitHubAPIError(f"Could not reach GitHub: {exc}") from exc

        if response.status_code == 404:
            raise GitHubAPIError("Repository or resource not found. Confirm the repository is public and the URL is correct.")
        if response.status_code in (403, 429):
            message = self._rate_limit_message(response)
            if response.status_code == 403 and response.headers.get("X-RateLimit-Remaining") != "0":
                message += " This may be a secondary abuse/rate limit; do not retry repeatedly. Wait before trying again."
            raise GitHubAPIError(message)
        try:
            response.raise_for_status()
            data = response.json()
        except (requests.RequestException, ValueError) as exc:
            raise GitHubAPIError(f"GitHub API request failed: {exc}") from exc

        with self._cache_lock:
            self._cache[cache_key] = (time.monotonic(), data)
        return data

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
