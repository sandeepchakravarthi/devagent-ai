"""The MCP server exposes the tools and enforces the same safety rules."""

from __future__ import annotations

import pytest
from devagent.core.exceptions import ToolError
from devagent.tools.client import MCPToolClient
from devagent.tools.file_tools import WorkspaceFS
from devagent.tools.github_tools import GitHubClient
from devagent.tools.mcp_server import build_mcp_server
from devagent.tools.reports import Issue
from devagent.tools.services import ToolServices
from mcp.client import Client

from tests.fakes import FakeExecutor


@pytest.fixture
def services(settings) -> ToolServices:
    executor = FakeExecutor(static_issues=[Issue(source="bandit", severity="low", message="m")])
    return ToolServices(
        settings=settings,
        fs=WorkspaceFS(settings),
        executor=executor,
        github=GitHubClient(settings),
    )


async def test_server_lists_expected_tools(services):
    async with Client(build_mcp_server(services)) as client:
        names = {t.name for t in (await client.list_tools()).tools}
    assert names == {
        "list_workspace_files",
        "read_workspace_file",
        "write_workspace_files",
        "run_tests",
        "run_static_analysis",
        "github_status",
        "create_pull_request",
    }


async def test_tool_client_round_trip(services):
    client = MCPToolClient(build_mcp_server(services))
    written = await client.write_files("t1", {"app/x.py": "x = 1\n", "tests/test_x.py": "t"})
    assert written == ["app/x.py", "tests/test_x.py"]
    report = await client.run_tests("t1")
    assert report.passed is True and report.total == 1
    static = await client.run_static_analysis("t1")
    assert static.tools_run == ["bandit", "ruff", "secret-scan"]
    assert await client.github_configured() is False


async def test_path_traversal_blocked_over_mcp(services):
    client = MCPToolClient(build_mcp_server(services))
    with pytest.raises(ToolError, match="traversal"):
        await client.write_files("t1", {"../../escape.py": "x"})
    async with Client(build_mcp_server(services)) as raw:
        result = await raw.call_tool(
            "read_workspace_file", {"task_id": "t1", "path": "/etc/passwd"}
        )
    assert result.is_error


async def test_secret_scan_runs_through_static_analysis(services):
    client = MCPToolClient(build_mcp_server(services))
    await client.write_files("t2", {"app/settings.py": 'API_KEY = "abcd1234efgh"\n'})
    static = await client.run_static_analysis("t2")
    assert any(i.source == "secret-scan" and i.severity == "high" for i in static.issues)
