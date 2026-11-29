"""Shared engine for labellers that look at one file at a time (Laya, Ollama).

Subclasses only say how to answer for one thumbnail. Finished chunks of CHUNK files are cached as
work/labels/<cache_tag>_NNNN.json so a stopped run resumes without redoing them.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from photosorter.config import Paths, read_json, write_json
from photosorter.core.categories import catch_all_for
from photosorter.core.labelers.base import LabelerUnavailable
from photosorter.models import Category, FileRecord, ProgressFn

CHUNK = 30
#: Files failing in a row for the same reason mean the model or server is down, not a bad file.
BREAKER_STREAK_FILES = 10
#: Seconds between progress events; the final one is always sent.
PROGRESS_INTERVAL = 0.5


def safe(text: str) -> str:
    """`text` fit for a file name: anything outside [A-Za-z0-9._-] becomes `-`."""
    return re.sub(r"[^A-Za-z0-9._-]", "-", text)


class DecideFailed(Exception):
    """One file could not be answered. `kind` groups like failures for the breaker; `reason` is plain words."""

    def __init__(self, kind: str, reason: str):
        super().__init__(reason)
        self.kind, self.reason = kind, reason


class PerFileLabeler:
    name: str = ""
    workers: int = 1
    #: Files the last label() call sent to the catch-all because the model was unsure (or had no preview).
    unsure: int = 0

    @property
    def cache_tag(self) -> str:
        """Names the chunk cache; a subclass puts its model in it so a new model starts fresh."""
        return self.name

    def prepare(self, cats: list[Category], paths: Paths) -> None:
        """Load a model or check a server. Runs once, before any decide call."""

    def decide(self, record: FileRecord, choices: list[Category], image: Path) -> str | None:
        raise NotImplementedError

    def label(
        self,
        records: Sequence[FileRecord],
        cats: list[Category],
        paths: Paths,
        on_progress: ProgressFn | None = None,
        cancel: threading.Event | None = None,
    ) -> dict[str, str]:
        self.prepare(cats, paths)
        self.unsure = 0
        total, done, last_emit = len(records), 0, 0.0
        lock = threading.Lock()
        labels: dict[str, str] = {}
        streak: list = [None, 0]  # [reason kind, consecutive failures with it]
        tripped: list[str] = []
        save_error: OSError | None = None

        def decide_one(r: FileRecord, mine: dict[str, str]) -> None:
            nonlocal done, last_emit
            if tripped or (cancel is not None and cancel.is_set()):
                return
            choices = [c for c in cats if c.kind == r.kind]
            fallback = catch_all_for(cats, r.kind)
            image = paths.thumbs / f"{r.id}.jpg"
            key, failure, unsure = None, None, False
            if not image.exists():
                key, unsure = (fallback.key if fallback else None), True
            else:
                try:
                    key = self.decide(r, choices, image)
                except DecideFailed as e:
                    failure = (e.kind, e.reason)
                if failure is None and (key not in {c.key for c in choices}) and fallback:
                    key, unsure = fallback.key, True  # unsure, unknown or wrong-kind answers fall to the catch-all
            with lock:
                if failure:
                    kind, reason = failure
                    streak[:] = [kind, streak[1] + 1 if streak[0] == kind else 1]
                    if streak[1] >= BREAKER_STREAK_FILES and not tripped:
                        tripped.append(reason)
                else:
                    if image.exists():
                        streak[:] = [None, 0]
                    if key:
                        mine[str(r.id)] = key
                    self.unsure += unsure
                done += 1
                now = time.monotonic()
                if on_progress and done < total and now - last_emit >= PROGRESS_INTERVAL:
                    last_emit = now
                    on_progress(done, total)

        with ThreadPoolExecutor(self.workers) as pool:
            for i in range(-(-total // CHUNK)):
                chunk = records[i * CHUNK : (i + 1) * CHUNK]
                cache = paths.labels / f"{self.cache_tag}_{i:04d}.json"
                ids = {str(r.id) for r in chunk}
                try:
                    cached = read_json(cache)
                except (ValueError, OSError):  # killed mid-write: treat as not cached
                    cached = None
                if not isinstance(cached, dict):
                    cached = {}
                mine = {k: v for k, v in cached.items() if k in ids and isinstance(v, str)}
                todo = [r for r in chunk if str(r.id) not in mine]
                with lock:
                    done += len(chunk) - len(todo)
                list(pool.map(partial(decide_one, mine=mine), todo))
                try:
                    write_json(cache, mine)  # atomic: writes a .tmp beside it, then swaps it in
                except OSError as e:
                    cache.with_name(cache.name + ".tmp").unlink(missing_ok=True)
                    save_error = save_error or e  # keep labelling; reported once at the end
                labels.update(mine)
                if tripped or (cancel is not None and cancel.is_set()):
                    break
        if tripped:
            raise LabelerUnavailable(
                f"{tripped[0]} Labelling was stopped after {BREAKER_STREAK_FILES} files in a row failed. "
                "Finished work is kept."
            )
        if save_error:
            raise LabelerUnavailable(
                f"The results could not be saved in the work folder ({save_error}). Check that the disk has "
                "space and the folder is not locked, then run again."
            )
        if on_progress:
            on_progress(done, total)
        return labels
