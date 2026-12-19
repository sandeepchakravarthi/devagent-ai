"""MCP server exposing DevAgent's tools.

The agents reach these tools through MCP (``tools.transport: "mcp"``), and
the same server can be run on its own over stdio so any MCP client (Claude
Desktop, Cursor, an IDE) can use them::

    devagent-mcp            # or: python -m devagent.tools.mcp_server
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any, TypeVar

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as MCPToolError

from devagent.core.config import get_settings
from devagent.core.exceptions import DevAgentError
from devagent.tools.services import ToolServices

F = TypeVar("F", bound=Callable[..., Any])


def _expected_errors(fn: F) -> F:
    """Return domain errors to the MCP client as readable tool errors.

    MCP hides unexpected exceptions behind a generic message; errors we expect
    (unsafe paths, missing files, sandbox or GitHub problems) are re-raised as
    ``ToolError`` so the client sees what went wrong.
    """
    if _is_async(fn):

        @functools.wraps(fn)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(*args, **kwargs)
            except (DevAgentError, FileNotFoundError) as exc:
                raise MCPToolError(f"{type(exc).__name__}: {exc}") from exc

        return async_wrapper  # type: ignore[return-value]

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except (DevAgentError, FileNotFoundError) as exc:
            raise MCPToolError(f"{type(exc).__name__}: {exc}") from exc

    return wrapper  # type: ignore[return-value]


def _is_async(fn: Callable[..., Any]) -> bool:
    import inspect

    return inspect.iscoroutinefunction(fn)


def build_mcp_server(services: ToolServices) -> MCPServer:
    server = MCPServer(
        services.settings.tools.mcp_server_name,
        instructions=(
            "Tools for DevAgent AI. Files are scoped to one task workspace; tests and "
            "static analysis run in an isolated Docker sandbox; pull requests go to the "
            "single repository set in the server configuration."
        ),
    )

    @server.tool(description="List the files in a task workspace.")
    @_expected_errors
    def list_workspace_files(task_id: str) -> dict[str, Any]:
        return services.list_files(task_id)

    @server.tool(description="Read one file from a task workspace.")
    @_expected_errors
    def read_workspace_file(task_id: str, path: str) -> dict[str, Any]:
        return services.read_file(task_id, path)

    @server.tool(description="Write files into a task workspace (replace=True clears it first).")
    @_expected_errors
    def write_workspace_files(
        task_id: str, files: dict[str, str], replace: bool = True
    ) -> dict[str, Any]:
        return services.write_files(task_id, files, replace)

    @server.tool(description="Run pytest with coverage for a task inside the Docker sandbox.")
    @_expected_errors
    async def run_tests(task_id: str) -> dict[str, Any]:
        return await services.run_tests(task_id)

    @server.tool(description="Run bandit, ruff and a secret scan for a task in the sandbox.")
    @_expected_errors
    async def run_static_analysis(task_id: str) -> dict[str, Any]:
        return await services.run_static_analysis(task_id)

    @server.tool(description="Report whether GitHub credentials and the target repo are set.")
    @_expected_errors
    def github_status() -> dict[str, Any]:
        return services.github_configured()

    @server.tool(description="Commit a task's files to a new branch and open a pull request.")
    @_expected_errors
    async def create_pull_request(
        task_id: str, title: str, body: str, branch: str
    ) -> dict[str, Any]:
        return await services.create_pull_request(task_id, title, body, branch)

    return server


def main() -> None:
    """Run the MCP server over stdio."""
    services = ToolServices.create(get_settings())
    build_mcp_server(services).run()


if __name__ == "__main__":
    main()
