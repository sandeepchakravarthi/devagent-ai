"""How agents call tools: over MCP (default) or directly in-process."""

from __future__ import annotations

import json
from typing import Any, Protocol

from mcp.client import Client
from mcp.server.mcpserver import MCPServer

from devagent.core.exceptions import ToolError
from devagent.tools.github_tools import PullRequestInfo
from devagent.tools.reports import StaticAnalysisReport, TestReport
from devagent.tools.services import ToolServices


class ToolClient(Protocol):
    async def write_files(self, task_id: str, files: dict[str, str]) -> list[str]: ...

    async def run_tests(self, task_id: str) -> TestReport: ...

    async def run_static_analysis(self, task_id: str) -> StaticAnalysisReport: ...

    async def github_configured(self) -> bool: ...

    async def create_pull_request(
        self, task_id: str, *, title: str, body: str, branch: str
    ) -> PullRequestInfo: ...


class DirectToolClient:
    """Calls the tool services in-process (no protocol overhead)."""

    def __init__(self, services: ToolServices) -> None:
        self._s = services

    async def write_files(self, task_id: str, files: dict[str, str]) -> list[str]:
        try:
            return list(self._s.write_files(task_id, files, True)["written"])
        except Exception as exc:
            raise ToolError(str(exc)) from exc

    async def run_tests(self, task_id: str) -> TestReport:
        return TestReport.model_validate(await self._s.run_tests(task_id))

    async def run_static_analysis(self, task_id: str) -> StaticAnalysisReport:
        return StaticAnalysisReport.model_validate(await self._s.run_static_analysis(task_id))

    async def github_configured(self) -> bool:
        return bool(self._s.github_configured()["configured"])

    async def create_pull_request(
        self, task_id: str, *, title: str, body: str, branch: str
    ) -> PullRequestInfo:
        try:
            result = await self._s.create_pull_request(task_id, title, body, branch)
        except Exception as exc:
            raise ToolError(str(exc)) from exc
        return PullRequestInfo.model_validate(result)


class MCPToolClient:
    """Calls the same tools through the MCP protocol."""

    def __init__(self, server: MCPServer) -> None:
        self._server = server

    async def _call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        async with Client(self._server) as client:
            result = await client.call_tool(name, arguments)
        text = "".join(getattr(part, "text", "") for part in result.content)
        if getattr(result, "is_error", False):
            raise ToolError(f"MCP tool '{name}' failed: {text}")
        structured = getattr(result, "structured_content", None)
        if isinstance(structured, dict):
            return structured
        try:
            data = json.loads(text) if text else {}
        except json.JSONDecodeError as exc:
            raise ToolError(f"MCP tool '{name}' returned non-JSON output: {text[:200]}") from exc
        if not isinstance(data, dict):
            raise ToolError(f"MCP tool '{name}' returned unexpected output")
        return data

    async def write_files(self, task_id: str, files: dict[str, str]) -> list[str]:
        data = await self._call(
            "write_workspace_files", {"task_id": task_id, "files": files, "replace": True}
        )
        return list(data["written"])

    async def run_tests(self, task_id: str) -> TestReport:
        return TestReport.model_validate(await self._call("run_tests", {"task_id": task_id}))

    async def run_static_analysis(self, task_id: str) -> StaticAnalysisReport:
        return StaticAnalysisReport.model_validate(
            await self._call("run_static_analysis", {"task_id": task_id})
        )

    async def github_configured(self) -> bool:
        return bool((await self._call("github_status", {}))["configured"])

    async def create_pull_request(
        self, task_id: str, *, title: str, body: str, branch: str
    ) -> PullRequestInfo:
        data = await self._call(
            "create_pull_request",
            {"task_id": task_id, "title": title, "body": body, "branch": branch},
        )
        return PullRequestInfo.model_validate(data)


def build_tool_client(services: ToolServices) -> ToolClient:
    if services.settings.tools.transport == "mcp":
        from devagent.tools.mcp_server import build_mcp_server

        return MCPToolClient(build_mcp_server(services))
    return DirectToolClient(services)
