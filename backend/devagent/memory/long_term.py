"""Long-term (persistent) agent memory stored in PostgreSQL.

When the Debugging agent turns failing tests green, the failure signature and
a short summary of the fix are saved as a *lesson*. Later tasks that hit a
similar failure get the most relevant lessons in their debugging prompt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select

from devagent.db.models import Lesson
from devagent.db.session import SessionFactory, session_scope

_EXC_RE = re.compile(r"\b([A-Z][A-Za-z]+(?:Error|Exception|Warning))\b")
_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_STOP = {
    "the",
    "and",
    "for",
    "with",
    "not",
    "assert",
    "test",
    "tests",
    "self",
    "none",
    "true",
    "false",
    "def",
    "return",
    "error",
    "where",
    "from",
    "import",
    "line",
    "file",
    "workspace",
}


def error_signature(text: str) -> str:
    """Normalise a failure message into a stable signature."""
    exceptions = sorted(set(_EXC_RE.findall(text)))
    first = text.strip().splitlines()[0] if text.strip() else ""
    first = re.sub(r"(['\"]).*?\1", "<str>", first)
    first = re.sub(r"\d+", "<n>", first)
    return (" | ".join(exceptions) + " :: " + first)[:500]


def keywords(text: str) -> set[str]:
    return {w.lower() for w in _WORD_RE.findall(text) if w.lower() not in _STOP}


@dataclass(frozen=True)
class RecalledLesson:
    signature: str
    fix_summary: str
    score: float


class LessonStore:
    def __init__(self, session_factory: SessionFactory, scan_limit: int = 300) -> None:
        self._factory = session_factory
        self._scan_limit = scan_limit

    async def remember(self, failure_text: str, fix_summary: str) -> None:
        if not failure_text.strip() or not fix_summary.strip():
            return
        async with session_scope(self._factory) as session:
            session.add(
                Lesson(
                    signature=error_signature(failure_text),
                    keywords=" ".join(sorted(keywords(failure_text)))[:5000],
                    error_excerpt=failure_text[:2000],
                    fix_summary=fix_summary[:2000],
                )
            )

    async def recall(self, failure_text: str, limit: int) -> list[RecalledLesson]:
        if limit <= 0 or not failure_text.strip():
            return []
        wanted = keywords(failure_text)
        wanted_exc = set(_EXC_RE.findall(failure_text))
        async with session_scope(self._factory) as session:
            rows = (
                (
                    await session.execute(
                        select(Lesson).order_by(Lesson.id.desc()).limit(self._scan_limit)
                    )
                )
                .scalars()
                .all()
            )
            scored: list[tuple[float, Lesson]] = []
            for row in rows:
                have = set(row.keywords.split())
                overlap = len(wanted & have) / (len(wanted | have) or 1)
                bonus = 0.5 if wanted_exc & set(_EXC_RE.findall(row.signature)) else 0.0
                score = overlap + bonus
                if score >= 0.15:
                    scored.append((score, row))
            scored.sort(key=lambda item: item[0], reverse=True)
            chosen = scored[:limit]
            for _, row in chosen:
                row.times_used += 1
            return [RecalledLesson(r.signature, r.fix_summary, round(s, 3)) for s, r in chosen]
