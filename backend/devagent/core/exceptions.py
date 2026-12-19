"""Domain exceptions shared across the platform."""

from __future__ import annotations


class DevAgentError(Exception):
    """Base class for all expected platform errors."""


class ConfigError(DevAgentError):
    """The configuration file or a required environment variable is invalid."""


class LLMError(DevAgentError):
    """All configured models failed to answer."""


class LLMOutputParseError(DevAgentError):
    """A model answered, but not in the format the agent asked for."""


class TokenBudgetExceeded(DevAgentError):
    """A task used more tokens than ``workflow.max_total_tokens_per_task``."""


class ModelNotAllowedError(DevAgentError):
    """A user asked for a model that is unknown or that they may not choose."""


class SandboxError(DevAgentError):
    """The isolated code runner could not run (not a failing test)."""


class UnsafePathError(DevAgentError):
    """A generated file path tried to escape the task workspace."""


class GitHubError(DevAgentError):
    """The GitHub API rejected a request."""


class ToolError(DevAgentError):
    """A tool call (direct or over MCP) failed."""
