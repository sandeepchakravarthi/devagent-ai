from __future__ import annotations

import json

import httpx
import pytest
import respx
from devagent.core.exceptions import GitHubError
from devagent.tools.github_tools import GitHubClient, make_branch_name

API = "https://api.github.com/repos/sandeepchakravarthi/devagent-playground"


def test_branch_name_is_safe():
    name = make_branch_name("devagent/", "abcdef1234567890", "Create a FastAPI login API with JWT!")
    assert name == "devagent/abcdef12-create-a-fastapi-login-api-with-jwt"
    assert make_branch_name("p/", "12345678", "!!!") == "p/12345678-task"


@respx.mock
async def test_create_pull_request_flow(settings, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    respx.get(f"{API}/git/ref/heads/main").respond(json={"object": {"sha": "base"}})
    respx.get(f"{API}/git/commits/base").respond(json={"tree": {"sha": "tree0"}})
    tree = respx.post(f"{API}/git/trees").respond(json={"sha": "tree1"})
    commit = respx.post(f"{API}/git/commits").respond(json={"sha": "c1"})
    ref = respx.post(f"{API}/git/refs").respond(json={})
    pulls = respx.post(f"{API}/pulls").respond(
        json={"html_url": "https://github.com/x/pull/7", "number": 7}
    )
    labels = respx.post(f"{API}/issues/7/labels").respond(status_code=422, json={"message": "no"})

    client = GitHubClient(settings)
    info = await client.create_pull_request(
        branch="devagent/abc",
        title="T",
        body="B",
        files={"app/x.py": "print(1)\n"},
        commit_message="feat: T",
    )

    assert info.number == 7 and info.commit_sha == "c1"
    sent_tree = json.loads(tree.calls[0].request.content)
    assert sent_tree["base_tree"] == "tree0"
    assert sent_tree["tree"][0]["path"] == "generated/app/x.py"
    assert json.loads(commit.calls[0].request.content)["parents"] == ["base"]
    assert json.loads(ref.calls[0].request.content)["ref"] == "refs/heads/devagent/abc"
    pr = json.loads(pulls.calls[0].request.content)
    assert pr["draft"] is True and pr["base"] == "main"
    assert labels.called  # failure to label is tolerated
    assert tree.calls[0].request.headers["Authorization"] == "Bearer ghp_test"


@respx.mock
async def test_errors_are_explained(settings, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_test")
    respx.get(f"{API}/git/ref/heads/main").respond(status_code=404, json={"message": "Not Found"})
    with pytest.raises(GitHubError, match=r"github\.owner"):
        await GitHubClient(settings).create_pull_request(
            branch="b", title="t", body="b", files={"a.py": "x"}, commit_message="m"
        )


async def test_missing_token(settings):
    client = GitHubClient(settings)
    assert client.is_configured() is False
    with pytest.raises(GitHubError, match="GITHUB_TOKEN"):
        await client.create_pull_request(
            branch="b", title="t", body="b", files={"a.py": "x"}, commit_message="m"
        )


async def test_no_files(settings, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    with pytest.raises(GitHubError, match="No files"):
        await GitHubClient(
            settings, transport=httpx.MockTransport(lambda r: None)
        ).create_pull_request(branch="b", title="t", body="b", files={}, commit_message="m")
