"""Robust parsing of model output.

Local models in particular wrap JSON in prose or code fences and escape code
badly inside JSON strings. So agents ask for JSON only for small structured
answers (plans, reviews) and use a plain-text file-block format for code::

    === FILE: app/main.py ===
    ...file content...
    === END FILE ===
"""

from __future__ import annotations

import json
import re
from typing import Any

from devagent.core.exceptions import LLMOutputParseError

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n(.*?)\n?```", re.DOTALL)
_HEADER_RE = re.compile(
    r"^[ \t]*={3,}[ \t]*FILE:[ \t]*(?P<path>[^\n=]+?)[ \t]*={3,}[ \t]*$", re.MULTILINE
)
_END_RE = re.compile(r"^[ \t]*={3,}[ \t]*END FILE[ \t]*={3,}[ \t]*$", re.MULTILINE)
_INNER_FENCE_RE = re.compile(r"^\s*```[\w+-]*[ \t]*\n(?P<code>.*?)\n?```\s*$", re.DOTALL)
_DELETE_RE = re.compile(
    r"^[ \t]*={3,}[ \t]*DELETE:[ \t]*(?P<path>[^\n=]+?)[ \t]*={3,}[ \t]*$", re.MULTILINE
)


def extract_json(text: str) -> dict[str, Any]:
    """Return the first JSON object found in ``text``."""
    candidates = json_candidates(text)
    if not candidates:
        raise LLMOutputParseError("No JSON object found in the model response")
    return candidates[0]


def json_candidates(text: str) -> list[dict[str, Any]]:
    """All top-level JSON objects in ``text``, most likely first.

    Objects inside code fences come first, then objects in the raw text, then
    objects found after light repairs that small models often need (trailing
    commas, Python ``True``/``False``/``None``). The caller picks the first one
    that matches its schema, so a nested object is never mistaken for the
    answer when the outer object is malformed.
    """
    sources = [m.group(1) for m in _FENCE_RE.finditer(text)] + [text]
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for repaired in (False, True):
        for source in sources:
            chunk = _repair(source) if repaired else source
            for obj in _top_level_objects(chunk):
                key = repr(sorted(obj))
                if key + str(len(obj)) not in seen:
                    seen.add(key + str(len(obj)))
                    found.append(obj)
    # Larger objects are more likely to be the full answer than fragments.
    found.sort(key=lambda obj: len(obj), reverse=True)
    return found


def _top_level_objects(text: str) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    objects: list[dict[str, Any]] = []
    index = text.find("{")
    while index != -1:
        try:
            obj, end = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            index = text.find("{", index + 1)
            continue
        if isinstance(obj, dict):
            objects.append(obj)
            index = text.find("{", end)  # skip objects nested inside this one
        else:
            index = text.find("{", index + 1)
    return objects


_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")
_PY_LITERAL_RE = re.compile(r"(?<=[:\[,\s])(True|False|None)(?=\s*[,}\]])")


def _repair(text: str) -> str:
    text = _TRAILING_COMMA_RE.sub(r"\1", text)
    return _PY_LITERAL_RE.sub(
        lambda m: {"True": "true", "False": "false", "None": "null"}[m.group(1)], text
    )


def parse_file_blocks(text: str, *, allow_unterminated: bool = True) -> dict[str, str]:
    """Parse ``=== FILE: path ===`` blocks into ``{path: content}``.

    A block normally ends at ``=== END FILE ===``. Models (especially small local
    ones) sometimes forget that marker, so a block may also end at the next
    ``=== FILE:`` header or at the end of the answer. In that case a closing code
    fence and any prose after it are dropped. Pass ``allow_unterminated=False``
    when the answer was cut off at the token limit: an unterminated block is then
    incomplete and is ignored.
    """
    files: dict[str, str] = {}
    headers = list(_HEADER_RE.finditer(text))
    for index, header in enumerate(headers):
        path = header.group("path").strip().strip("`'\"")
        body_start = header.end() + 1
        next_header = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        end_marker = _END_RE.search(text, body_start, next_header)
        if end_marker:
            body = text[body_start : end_marker.start()]
        else:
            if not allow_unterminated:
                continue
            body = _trim_unterminated(text[body_start:next_header])
        body = _strip_wrapping_fences(body)
        if body.strip() or path.endswith("__init__.py"):
            files[path] = body.rstrip("\n") + "\n"
    return files


def _strip_wrapping_fences(body: str) -> str:
    """Remove Markdown fences that wrap a file, keeping fences that are content.

    Handles ```` ```lang ... ``` ```` around the whole file, and the common
    small-model mistake of a lone opening or closing fence. Balanced fences
    inside the file (a code block in a README) are kept.
    """
    fenced = _INNER_FENCE_RE.match(body)
    if fenced:
        return fenced.group("code")
    lines = body.rstrip("\n").split("\n")
    fence_count = sum(1 for line in lines if line.strip().startswith("```"))
    if fence_count % 2 == 1:
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        elif lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
    return "\n".join(lines)


def _trim_unterminated(body: str) -> str:
    """Cut an unterminated block at its closing code fence, dropping trailing prose."""
    lines = body.splitlines()
    opened = bool(lines) and lines[0].strip().startswith("```")
    for i in range(len(lines) - 1, 0 if opened else -1, -1):
        if lines[i].strip() == "```":
            kept = lines[1:i] if opened else lines[:i]
            return "\n".join(kept)
    return "\n".join(lines[1:] if opened else lines)


def parse_deletions(text: str) -> list[str]:
    """Parse ``=== DELETE: path ===`` markers."""
    return [m.group("path").strip().strip("`'\"") for m in _DELETE_RE.finditer(text)]
