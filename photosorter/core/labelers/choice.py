"""The labellers on offer, and the one place that picks between them by name.

Here rather than in the CLI because the server offers the same ones over HTTP: the table of what
`--labeler` and `{"labeler": ...}` may say has to be one table, or the two interfaces drift.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence

from photosorter.config import Paths, read_json
from photosorter.core.labelers.base import Labeler, LabelerUnavailable
from photosorter.core.labelers.claude import ClaudeLabeler
from photosorter.core.labelers.laya import LayaLabeler
from photosorter.core.labelers.ollama import OllamaLabeler
from photosorter.models import Category, FileRecord, ProgressFn

#: Every name `make_labeler` answers to, in the order the CLI's help lists them.
LABELER_NAMES = ("claude", "laya", "ollama", "jev", "stub")


class StubLabeler:
    """Gives every file the first folder of its kind. Exists so a test run needs no Claude CLI and no key."""

    name = "stub"

    def label(
        self,
        records: Sequence[FileRecord],
        cats: list[Category],
        paths: Paths,
        on_progress: ProgressFn | None = None,
        cancel: threading.Event | None = None,
    ) -> dict[str, str]:
        first = {kind: next((c.key for c in cats if c.kind == kind), None) for kind in ("photo", "video")}
        if on_progress:
            on_progress(len(records), len(records))
        return {str(r.id): first[r.kind] for r in records if first[r.kind] is not None}


class JevLabeler:
    """Reads answers a local classifier already left in work/jev.json. It does not run one."""

    name = "jev"

    def label(
        self,
        records: Sequence[FileRecord],
        cats: list[Category],
        paths: Paths,
        on_progress: ProgressFn | None = None,
        cancel: threading.Event | None = None,
    ) -> dict[str, str]:
        answers = read_json(paths.jev_file)
        if not isinstance(answers, dict):
            raise LabelerUnavailable(
                f"There are no answers to read at {paths.jev_file}. Run the labelling with "
                "--labeler claude, or put the answers in that file first."
            )
        if on_progress:
            on_progress(len(records), len(records))
        return {
            str(k): v["key"] for k, v in answers.items() if isinstance(v, dict) and isinstance(v.get("key"), str)
        }


def make_labeler(name: str) -> Labeler:
    """The labeller that answers to `name`. Anything unrecognised is Claude, as the CLI's default is."""
    if name == "stub":
        return StubLabeler()
    if name == "jev":
        return JevLabeler()
    if name == "laya":
        return LayaLabeler()
    if name == "ollama":
        return OllamaLabeler()
    return ClaudeLabeler()


def read_default_labeler(paths: Paths) -> str:
    """The labeller saved in work/settings.json. Never raises: anything unusable is Claude.

    A saved "jev" (from an older version) is Claude too: Jev only reads work/jev.json and must be asked for
    with --labeler jev, never picked up as a default.
    """
    try:
        saved = read_json(paths.settings_file)
    except (OSError, ValueError):
        return "claude"
    name = saved.get("labeler") if isinstance(saved, dict) else None
    return name if name in LABELER_NAMES and name != "jev" else "claude"


def resolve_labeler(paths: Paths, name: str | None) -> str:
    """`name` if the caller gave one, else the saved default."""
    return name or read_default_labeler(paths)
