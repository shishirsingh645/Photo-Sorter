"""Free local labeller: runs Laya's vision reader inside this process, one photo at a time."""

from __future__ import annotations

import os
from importlib.util import find_spec
from pathlib import Path

from photosorter.config import Paths
from photosorter.core.labelers.base import LabelerUnavailable
from photosorter.core.labelers.perfile import DecideFailed, PerFileLabeler
from photosorter.models import Category, FileRecord

LAYA_NOT_INSTALLED = (
    'Laya is not installed. In this folder run: pip install -e ".[laya]" and then start the sort again.'
)
LAYA_LOAD_FAILED = (
    "Laya could not load its model ({error}). The first run downloads it, so connect to the internet once "
    "and try again."
)


def laya_installed() -> bool:
    return find_spec("laya") is not None


def build_question(choices: list[Category], kind: str) -> dict:
    return {
        "folder": {
            "type": "choice",
            "instructions": f"Which folder does this {kind} belong in?",
            "criteria": {c.key: c.rule for c in choices},
        }
    }


class LayaLabeler(PerFileLabeler):
    name = "laya"
    workers = 1  # the model is CPU/GPU bound and shared

    def __init__(self) -> None:
        self.agent = None

    def prepare(self, cats: list[Category], paths: Paths) -> None:
        if self.agent is not None:
            return
        try:
            import laya
        except ImportError:
            raise LabelerUnavailable(LAYA_NOT_INSTALLED) from None
        try:
            self.agent = laya.Agent(vegaml=os.environ.get("LAYA_MODEL") or True)
        except Exception as e:
            raise LabelerUnavailable(LAYA_LOAD_FAILED.format(error=e)) from e

    def decide(self, record: FileRecord, choices: list[Category], image: Path) -> str | None:
        try:
            out = self.agent.predict(image=str(image), questions=build_question(choices, record.kind))
        except Exception as e:
            raise DecideFailed("predict", str(e)[:300]) from e
        try:
            answer = out["answers"]["folder"]
        except (KeyError, TypeError):
            return None
        if not isinstance(answer, dict) or answer.get("abstain") or answer.get("unbound"):
            return None
        choice = answer.get("choice")
        return choice if isinstance(choice, str) else None
