"""Read-only GitHub REST adapter for PR snapshots and exact-SHA Check Runs."""

from __future__ import annotations

import re
from urllib.parse import urlparse

import requests

from .reconcile import CheckRunSnapshot, PullRequestSnapshot
from .tokens import (
    GitHubAuthenticationError,
    GitHubPermanentError,
    GitHubRetryableError,
    InstallationTokenProvider,
)


class GitHubRESTReadClient:
    def __init__(
        self,
        token_provider: InstallationTokenProvider,
        repository_id: int,
        *,
        session: requests.Session | None = None,
        api_url: str = "https://api.github.com",
        timeout: tuple[float, float] = (3.05, 10.0),
        per_page: int = 100,
        max_pages: int = 20,
    ) -> None:
        if repository_id <= 0 or not 1 <= per_page <= 100 or max_pages < 1:
            raise ValueError("invalid GitHub REST client bounds")
        self.token_provider = token_provider
        self.repository_id = repository_id
        self.session = session or requests.Session()
        self.api_url = api_url.rstrip("/")
        self.timeout = timeout
        self.per_page = per_page
        self.max_pages = max_pages

    def _get(
        self, repository: str, path: str, *, params: dict | None = None
    ) -> requests.Response:
        token = self.token_provider.get_installation_token(self.repository_id)
        url = f"{self.api_url}/repos/{repository}/{path.lstrip('/')}"
        try:
            response = self.session.get(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                params=params,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise GitHubRetryableError("GitHub read request failed") from exc
        if response.status_code in (401, 403):
            if response.status_code == 403 and (
                response.headers.get("X-RateLimit-Remaining") == "0"
                or response.headers.get("Retry-After")
            ):
                raise GitHubRetryableError("GitHub API rate limit reached")
            raise GitHubAuthenticationError(
                f"GitHub read request rejected ({response.status_code})"
            )
        if response.status_code == 429 or response.status_code >= 500:
            raise GitHubRetryableError(
                f"GitHub read API returned {response.status_code}"
            )
        if response.status_code == 404:
            raise GitHubPermanentError(
                "GitHub repository or pull request was not found"
            )
        if response.status_code != 200:
            raise GitHubPermanentError(
                f"GitHub read API returned {response.status_code}"
            )
        return response

    def get_pull_request(self, repository: str, number: int) -> PullRequestSnapshot:
        repo = self._get(repository, "")
        try:
            repo_id = int(repo.json()["id"])
        except (ValueError, TypeError, KeyError) as exc:
            raise GitHubPermanentError("GitHub repository response is invalid") from exc
        if repo_id != self.repository_id:
            raise GitHubPermanentError(
                "GitHub repository ID does not match configured scope"
            )
        response = self._get(repository, f"pulls/{number}")
        try:
            data = response.json()
            return PullRequestSnapshot(
                repository_id=repo_id,
                number=int(data["number"]),
                state=str(data["state"]),
                merged=bool(data.get("merged", False)),
                base_ref=str(data["base"]["ref"]),
                base_sha=str(data["base"]["sha"]).lower(),
                head_ref=str(data["head"]["ref"]),
                head_sha=str(data["head"]["sha"]).lower(),
            )
        except (ValueError, TypeError, KeyError) as exc:
            raise GitHubPermanentError(
                "GitHub pull request response is invalid"
            ) from exc

    @staticmethod
    def _next_link(link_header: str) -> str | None:
        for item in link_header.split(","):
            match = re.match(r'\s*<([^>]+)>\s*;\s*rel="?([^";]+)', item)
            if match and match.group(2) == "next":
                return match.group(1)
        return None

    def list_check_runs(self, repository: str, head_sha: str) -> list[CheckRunSnapshot]:
        if not re.fullmatch(r"[0-9a-fA-F]{40}", head_sha):
            raise ValueError("head_sha must be a 40-character commit SHA")
        path = f"commits/{head_sha}/check-runs"
        params = {"per_page": self.per_page, "page": 1}
        results: list[CheckRunSnapshot] = []
        for _ in range(self.max_pages):
            response = self._get(repository, path, params=params)
            try:
                runs = response.json()["check_runs"]
                if not isinstance(runs, list):
                    raise TypeError("check_runs is not a list")
                for item in runs:
                    results.append(
                        CheckRunSnapshot(
                            name=str(item["name"]),
                            head_sha=str(item.get("head_sha", head_sha)).lower(),
                            status=str(item["status"]),
                            conclusion=item.get("conclusion"),
                            app_id=(
                                int(item["app"]["id"])
                                if isinstance(item.get("app"), dict)
                                and item["app"].get("id") is not None
                                else None
                            ),
                        )
                    )
            except (ValueError, TypeError, KeyError) as exc:
                raise GitHubPermanentError(
                    "GitHub Check Runs response is invalid"
                ) from exc
            next_url = self._next_link(response.headers.get("Link", ""))
            if not next_url:
                return results
            parsed = urlparse(next_url)
            expected = urlparse(self.api_url)
            if (parsed.scheme, parsed.netloc) != (expected.scheme, expected.netloc):
                raise GitHubPermanentError(
                    "GitHub pagination link escaped the configured API origin"
                )
            prefix = self.api_url + f"/repos/{repository}/"
            if not next_url.startswith(prefix):
                raise GitHubPermanentError(
                    "GitHub pagination link escaped repository scope"
                )
            relative = next_url[len(prefix) :]
            path, _, query = relative.partition("?")
            params = dict(
                part.split("=", 1) for part in query.split("&") if "=" in part
            )
            if any(not key.replace("_", "").isalnum() for key in params):
                raise GitHubPermanentError("GitHub pagination parameters are invalid")
        raise GitHubRetryableError(
            "GitHub Check Runs pagination exceeded configured page limit"
        )
