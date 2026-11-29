"""Free local labeller: asks a vision model served by Ollama on this computer, one photo at a time."""

from __future__ import annotations

import base64
import ipaddress
import json
import os
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from photosorter.config import Paths
from photosorter.core.categories import catch_all_for
from photosorter.core.labelers.base import LabelerUnavailable
from photosorter.core.labelers.claude import _env_int
from photosorter.core.labelers.perfile import DecideFailed, PerFileLabeler, safe
from photosorter.models import Category, FileRecord

DEFAULT_HOST = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen2.5vl:3b"
REQUEST_TIMEOUT = 120

def _direct_opener():
    """Never use a system proxy: photos must go straight to this computer."""
    return build_opener(ProxyHandler({}))


_OPENER = _direct_opener()


def urlopen(req: Request, timeout: float):
    return _OPENER.open(req, timeout=timeout)


OLLAMA_NOT_RUNNING = "Ollama is not running. Start the Ollama app first (ollama.com), then try again."
OLLAMA_NO_MODEL = "Ollama does not have the model {model} yet. Run: ollama pull {model} and then try again."
OLLAMA_REMOTE = (
    "Photo Sorter only talks to Ollama on this computer, so your photos never leave it. "
    "Set OLLAMA_HOST to http://127.0.0.1:11434."
)


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def ollama_host() -> str:
    raw = (os.environ.get("OLLAMA_HOST") or "").strip()
    if not raw:
        return DEFAULT_HOST
    try:
        parts = urlsplit(raw if "://" in raw else "http://" + raw)
        host, port = parts.hostname or "", parts.port or 11434
    except ValueError:
        raise LabelerUnavailable(OLLAMA_REMOTE) from None
    if host == "0.0.0.0":  # "listen on every address" really means this computer for a client
        host = "127.0.0.1"
    if not _is_loopback(host) or parts.scheme not in ("http", "https"):
        raise LabelerUnavailable(OLLAMA_REMOTE)
    return f"{parts.scheme}://{f'[{host}]' if ':' in host else host}:{port}"


def ollama_model() -> str:
    return os.environ.get("OLLAMA_MODEL") or DEFAULT_MODEL


def ollama_status(timeout: float = 0.5) -> tuple[bool, bool]:
    """(running, model_ready). A remote OLLAMA_HOST raises LabelerUnavailable so the caller can say why."""
    host, model = ollama_host(), ollama_model()
    try:
        with urlopen(Request(f"{host}/api/tags"), timeout=timeout) as resp:
            names = {m.get("name") for m in json.loads(resp.read()).get("models", [])}
    except (OSError, ValueError, AttributeError):
        return False, False
    return True, model in names or (":" not in model and f"{model}:latest" in names)


class OllamaLabeler(PerFileLabeler):
    name = "ollama"

    def __init__(self) -> None:
        self.workers = _env_int("OLLAMA_WORKERS", 2)

    @property
    def cache_tag(self) -> str:
        return "ollama-" + safe(ollama_model())

    def prepare(self, cats: list[Category], paths: Paths) -> None:
        running, ready = ollama_status()
        if not running:
            raise LabelerUnavailable(OLLAMA_NOT_RUNNING)
        if not ready:
            raise LabelerUnavailable(OLLAMA_NO_MODEL.format(model=ollama_model()))

    def decide(self, record: FileRecord, choices: list[Category], image: Path) -> str | None:
        keys = [c.key for c in choices]
        fallback = catch_all_for(choices, record.kind)
        rules = "\n".join(f"{c.key}: {c.rule}" for c in choices)
        prompt = (
            f"Pick the one folder this {record.kind} belongs in. Folders, as key: rule:\n{rules}\n"
            f"If nothing fits, pick `{fallback.key if fallback else keys[-1]}`."
        )
        body = {
            "model": ollama_model(),
            "stream": False,
            "keep_alive": "10m",
            "options": {"temperature": 0},
            "format": {
                "type": "object",
                "properties": {"folder": {"type": "string", "enum": keys}},
                "required": ["folder"],
            },
            "messages": [{"role": "user", "content": prompt}],
        }
        try:
            image_b64 = base64.b64encode(image.read_bytes()).decode()
        except OSError as e:
            raise DecideFailed("thumb", "A preview could not be read.") from e
        body["messages"][0]["images"] = [image_b64]
        req = Request(
            f"{ollama_host()}/api/chat", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
        )
        try:
            with urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                raw = resp.read()
        except HTTPError as e:  # before URLError: it is a subclass
            short = e.read()[:200].decode("utf-8", "replace").strip()
            raise DecideFailed("http", f"Ollama answered with an error: {e.code} {short}") from e
        except TimeoutError as e:
            raise DecideFailed("timeout", "Ollama took too long to answer.") from e
        except (URLError, OSError) as e:
            raise DecideFailed("conn", OLLAMA_NOT_RUNNING) from e
        except HTTPException as e:
            raise DecideFailed("http", "Ollama sent an answer that could not be read.") from e
        try:
            data = json.loads(raw)
        except (ValueError, TypeError) as e:
            raise DecideFailed("http", "Ollama sent an answer that could not be read.") from e
        try:
            folder = json.loads(data["message"]["content"])["folder"]
        except (ValueError, KeyError, TypeError):
            return None
        return folder if isinstance(folder, str) else None
