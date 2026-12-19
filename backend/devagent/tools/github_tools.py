"""GitHub REST client used by the GitHub agent.

Creates one commit containing all generated files on a new branch and opens a
(draft) pull request. Uses the Git Data API, so no local git checkout and no
token inside the sandbox. The token needs only Contents + Pull requests write
on the single configured repository.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx
from pydantic import BaseModel

from devagent.core.config import Settings, get_secret
from devagent.core.exceptions import ConfigError, GitHubError

logger = logging.getLogger(__name__)
_BRANCH_SAFE_RE = re.compile(r"[^A-Za-z0-9._/-]+")


class PullRequestInfo(BaseModel):
    url: str
    number: int
    branch: str
    commit_sha: str


def make_branch_name(prefix: str, task_id: str, title: str) -> str:
    slug = _BRANCH_SAFE_RE.sub("-", title.lower()).strip("-./")[:40].strip("-./") or "task"
    return f"{prefix}{task_id[:8]}-{slug}"


class GitHubClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self._cfg = settings.github
        self._transport = transport

    def is_configured(self) -> bool:
        return bool(get_secret(self._cfg.token_env, required=False))

    def _client(self) -> httpx.AsyncClient:
        try:
            token = get_secret(self._cfg.token_env)
        except ConfigError as exc:
            raise GitHubError(str(exc)) from exc
        return httpx.AsyncClient(
            base_url=self._cfg.api_url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "devagent-ai",
            },
            timeout=self._cfg.request_timeout_seconds,
            transport=self._transport,
        )

    @staticmethod
    async def _call(client: httpx.AsyncClient, method: str, url: str, **kwargs: Any) -> Any:
        response = await client.request(method, url, **kwargs)
        if response.status_code >= 400:
            try:
                detail = response.json().get("message", response.text)
            except ValueError:
                detail = response.text
            hint = ""
            if response.status_code in (401, 403):
                hint = " Check that the token is valid and has Contents + Pull requests write."
            elif response.status_code == 404:
                hint = (
                    " Check github.owner / github.repo in the config and the token's repo access."
                )
            elif response.status_code == 409:
                hint = " The repository is empty: create it with a README first."
            raise GitHubError(
                f"GitHub {method} {url} failed ({response.status_code}): {detail}.{hint}"
            )
        return response.json() if response.content else {}

    async def create_pull_request(
        self,
        *,
        branch: str,
        title: str,
        body: str,
        files: dict[str, str],
        commit_message: str,
    ) -> PullRequestInfo:
        if not files:
            raise GitHubError("No files to commit")
        cfg = self._cfg
        repo = f"/repos/{cfg.owner}/{cfg.repo}"
        target_dir = cfg.target_dir.strip("/")
        async with self._client() as client:
            base_ref = await self._call(client, "GET", f"{repo}/git/ref/heads/{cfg.base_branch}")
            base_sha = base_ref["object"]["sha"]
            base_commit = await self._call(client, "GET", f"{repo}/git/commits/{base_sha}")
            tree_items = [
                {
                    "path": f"{target_dir}/{path}" if target_dir else path,
                    "mode": "100644",
                    "type": "blob",
                    "content": content,
                }
                for path, content in sorted(files.items())
            ]
            tree = await self._call(
                client,
                "POST",
                f"{repo}/git/trees",
                json={"base_tree": base_commit["tree"]["sha"], "tree": tree_items},
            )
            commit = await self._call(
                client,
                "POST",
                f"{repo}/git/commits",
                json={"message": commit_message, "tree": tree["sha"], "parents": [base_sha]},
            )
            await self._call(
                client,
                "POST",
                f"{repo}/git/refs",
                json={"ref": f"refs/heads/{branch}", "sha": commit["sha"]},
            )
            pull = await self._call(
                client,
                "POST",
                f"{repo}/pulls",
                json={
                    "title": title,
                    "head": branch,
                    "base": cfg.base_branch,
                    "body": body,
                    "draft": cfg.draft_pr,
                },
            )
            if cfg.labels:
                try:
                    await self._call(
                        client,
                        "POST",
                        f"{repo}/issues/{pull['number']}/labels",
                        json={"labels": cfg.labels},
                    )
                except GitHubError as exc:  # labels are optional
                    logger.warning("Could not add labels: %s", exc)
        return PullRequestInfo(
            url=pull["html_url"], number=pull["number"], branch=branch, commit_sha=commit["sha"]
        )
