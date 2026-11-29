"""GET /api/state: everything the page needs to draw itself, and its fallback when the live stream drops."""

from __future__ import annotations

import time
from typing import Protocol

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from photosorter.api.schemas import AppState, CategoryOut, JobState, SettingsIn, StepFlags
from photosorter.config import Paths, read_json, write_json
from photosorter.core.categories import load_categories
from photosorter.core.labelers import find_jev_key
from photosorter.core.labelers.base import LabelerUnavailable
from photosorter.core.labelers.choice import read_default_labeler
from photosorter.core.labelers.laya import laya_installed
from photosorter.core.labelers.ollama import ollama_model, ollama_status
from photosorter.picker import picker_available
from photosorter.platform import file_manager_name, find_claude, platform_name

router = APIRouter()


class StateSource(Protocol):
    """What /api/state needs from the job runner."""

    def state(self) -> JobState: ...


#: Seconds a state call reuses the last Ollama answer: on Windows a closed port costs the whole probe timeout.
OLLAMA_CACHE_SECONDS = 5.0
_ollama_cache: tuple[float, tuple[bool, bool]] | None = None


def _reset_ollama_cache() -> None:
    global _ollama_cache
    _ollama_cache = None


def _cached_ollama_status() -> tuple[bool, bool]:
    """For the page only. Starting a sort probes afresh, so a stale answer never blocks or allows a run."""
    global _ollama_cache
    now = time.monotonic()
    if _ollama_cache is None or now - _ollama_cache[0] >= OLLAMA_CACHE_SECONDS:
        try:
            status = ollama_status(timeout=0.15)
        except LabelerUnavailable:  # OLLAMA_HOST points off this computer: report it as not running
            status = (False, False)
        _ollama_cache = (now, status)
    return _ollama_cache[1]


def _only(value, kind: type):
    """`value` if it is the right type, else None: a hand-edited source.json must not 500 the page."""
    return value if isinstance(value, kind) else None


def build_state(paths: Paths, runner: StateSource | None) -> AppState:
    # The slim index (id, kind, bytes), never the full inventory, which is ~40MB at 100k files.
    slim = read_json(paths.slim_file, [])
    source = read_json(paths.source_file, {})
    source = source if isinstance(source, dict) else {}
    overrides = read_json(paths.overrides_file, {})
    available, reason = picker_available()
    try:
        cats = load_categories(paths)
    except (ValueError, KeyError, TypeError):  # damaged or hand-edited categories.json: show none, do not 500
        cats = []
    if not isinstance(slim, list):
        slim = []
    try:
        job = runner.state() if runner is not None else JobState()
    except Exception:  # the fallback endpoint must stay up even when the runner is not
        job = JobState()
    ollama_running, ollama_model_ready = _cached_ollama_status()
    return AppState(
        categories=[CategoryOut(**c.to_dict()) for c in cats],
        source=_only(source.get("path"), str),
        limit=_only(source.get("limit"), int),
        sorted=_only(source.get("sorted"), str),
        files=len(slim),
        bytes=sum(
            r["bytes"] for r in slim if isinstance(r, dict) and isinstance(r.get("bytes"), int | float)
        ),
        steps=StepFlags(
            scan=paths.inventory_file.exists() and paths.source_file.exists(),
            dupes=paths.dupes_file.exists(),
            label=paths.labels_file.exists(),
            jev_labels=paths.jev_file.exists(),
            apply=bool(source.get("sorted")),
        ),
        jev_key=find_jev_key(paths) is not None,
        claude_cli=find_claude() is not None,
        overrides=len(overrides) if isinstance(overrides, dict) else 0,
        job=job,
        platform=platform_name(),
        file_manager=file_manager_name(),
        picker_available=available,
        picker_reason=reason,
        default_labeler=read_default_labeler(paths),
        laya_installed=laya_installed(),
        ollama_running=ollama_running,
        ollama_model=ollama_model(),
        ollama_model_ready=ollama_model_ready,
    )


@router.get("/api/state", response_model=AppState)
def get_state(request: Request) -> AppState:
    return build_state(request.app.state.paths, request.app.state.runner)


@router.post("/api/settings", response_model=AppState)
def save_settings(body: SettingsIn, request: Request) -> AppState | JSONResponse:
    """Remember the default labeller. Other keys already in the file are kept."""
    paths: Paths = request.app.state.paths
    saved = read_json(paths.settings_file, {})
    saved = saved if isinstance(saved, dict) else {}
    try:
        write_json(paths.settings_file, {**saved, "labeler": body.labeler})
    except OSError as e:  # the same 400 shape the job routes use for refusals
        return JSONResponse(
            {
                "error": f"The default labeller could not be saved ({e}). Check that the disk has space and "
                "the work folder is not locked, then try again."
            },
            400,
        )
    return build_state(paths, request.app.state.runner)
