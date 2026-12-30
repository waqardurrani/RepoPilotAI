"""GitHub REST API client with bounded retries and in-memory response caching."""
from __future__ import annotations

import hashlib
import threading
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import requests


class GitHubAPIError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None, reset_at: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.reset_at = reset_at


class GitHubRateLimitError(GitHubAPIError):
    pass


def parse_repository_url(value: str) -> tuple[str, str, str]:
    """Return (owner, repo, canonical_url), rejecting profiles/org pages."""
    raw = (value or "").strip()
    if not raw:
        raise ValueError("Enter a GitHub repository URL.")
    if not raw.startswith(("https://", "http://")):
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme != "https" or parsed.netloc.lower() not in {"github.com", "www.github.com"}:
        raise ValueError("Use an HTTPS URL on github.com.")
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) != 2:
        raise ValueError("A repository URL must contain exactly an owner and repository name.")
    owner, repo = parts
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not owner or not repo or any(c in owner + repo for c in "?#"):
        raise ValueError("The GitHub owner or repository name is invalid.")
    canonical = f"https://github.com/{owner}/{repo}"
    return owner, repo, canonical


class GitHubClient:
    def __init__(self, token: str | None = None, timeout: float = 20.0, cache_ttl: int = 300):
        self._token = (token or "").strip() or None
        self.timeout = timeout
        self.cache_ttl = cache_ttl
        self._cache: dict[tuple[str, str], tuple[float, Any]] = {}
        self._lock = threading.RLock()
        self._session = requests.Session()
        self._session.headers.update({
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "RepoPilot-AI/1.0",
        })
        if self._token:
            self._session.headers["Authorization"] = f"Bearer {self._token}"

    @property
    def authenticated(self) -> bool:
        return self._token is not None

    def _cache_key(self, endpoint: str) -> tuple[str, str]:
        auth_context = hashlib.sha256((self._token or "anonymous").encode()).hexdigest()[:12]
        return endpoint, auth_context

    def _request(self, endpoint: str) -> dict[str, Any]:
        key = self._cache_key(endpoint)
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(key)
            if cached and now - cached[0] < self.cache_ttl:
                return cached[1]
        url = f"https://api.github.com{endpoint}"
        try:
            response = self._session.get(url, timeout=self.timeout)
        except requests.Timeout as exc:
            raise GitHubAPIError("GitHub request timed out. Check your connection and retry.") from exc
        except requests.RequestException as exc:
            raise GitHubAPIError("Could not connect to GitHub. Check network access and retry.") from exc

        remaining = response.headers.get("X-RateLimit-Remaining")
        reset_epoch = response.headers.get("X-RateLimit-Reset")
        reset_at = None
        if reset_epoch and reset_epoch.isdigit():
            reset_at = datetime.fromtimestamp(int(reset_epoch), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        if response.status_code == 403 and (remaining == "0" or "rate limit" in response.text.lower()):
            raise GitHubRateLimitError(
                f"GitHub API rate limit exhausted. Reset time: {reset_at or 'not supplied by GitHub'}. "
                f"Authentication configured: {'yes' if self.authenticated else 'no'}. "
                "Add an optional GitHub token to increase the available request quota.",
                status_code=403, reset_at=reset_at,
            )
        if response.status_code in (401, 403):
            raise GitHubAPIError("GitHub denied access. Check token permissions or repository visibility.", status_code=response.status_code)
        if response.status_code == 404:
            raise GitHubAPIError("Repository or requested content was not found. It may be private or unavailable.", status_code=404)
        if response.status_code >= 500:
            raise GitHubAPIError(f"GitHub is temporarily unavailable (HTTP {response.status_code}).", status_code=response.status_code)
        if not response.ok:
            raise GitHubAPIError(f"GitHub API request failed (HTTP {response.status_code}).", status_code=response.status_code)
        try:
            data = response.json()
        except ValueError as exc:
            raise GitHubAPIError("GitHub returned an invalid JSON response.") from exc
        with self._lock:
            self._cache[key] = (time.monotonic(), data)
        return data

    def repository_info(self, owner: str, repo: str) -> dict[str, Any]:
        data = self._request(f"/repos/{owner}/{repo}")
        return {
            "name": data.get("name"), "owner": (data.get("owner") or {}).get("login"),
            "description": data.get("description"), "stars": data.get("stargazers_count", 0),
            "forks": data.get("forks_count", 0), "open_issues": data.get("open_issues_count", 0),
            "default_branch": data.get("default_branch"), "created_at": data.get("created_at"),
            "updated_at": data.get("updated_at"), "url": data.get("html_url"),
            "visibility": data.get("visibility"),
        }

    def languages(self, owner: str, repo: str) -> dict[str, Any]:
        data = self._request(f"/repos/{owner}/{repo}/languages")
        total = sum(int(v) for v in data.values())
        distribution = {
            name: {"bytes": int(byte_count), "percentage": (int(byte_count) / total * 100 if total else 0.0)}
            for name, byte_count in sorted(data.items(), key=lambda item: item[1], reverse=True)
        }
        dominant = max(data, key=data.get) if data else None
        return {"languages": distribution, "total_bytes": total, "dominant_language": dominant}

    def readme(self, owner: str, repo: str) -> dict[str, Any]:
        # GitHub's dedicated README endpoint returns Base64 content for JSON requests.
        data = self._request(f"/repos/{owner}/{repo}/readme")
        import base64
        encoded = data.get("content", "")
        content = base64.b64decode(encoded).decode("utf-8", errors="replace")
        return {"name": data.get("name", "README"), "path": data.get("path"), "html_url": data.get("html_url"), "content": content}
