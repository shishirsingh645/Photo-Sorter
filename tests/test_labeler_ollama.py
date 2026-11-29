import base64
import json
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from photosorter.core.labelers import ollama as ol
from photosorter.core.labelers.base import LabelerUnavailable
from photosorter.core.labelers.perfile import DecideFailed
from photosorter.models import Category, FileRecord

CATS = [
    Category("food", "photo", "Food", "x", "meals"),
    Category("misc", "photo", "Misc", "x", "anything else"),
    Category("clips", "video", "Clips", "x", "a clip"),
]
REC = FileRecord(id=1, path=Path("/o/1"), name="1", ext=".jpg", kind="photo", bytes=1, sha256="0" * 64)
PHOTO_CHOICES = CATS[:2]


class Resp:
    def __init__(self, data):
        self.data = json.dumps(data).encode()

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("OLLAMA_HOST", "OLLAMA_MODEL", "OLLAMA_WORKERS"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def thumb(tmp_path):
    p = tmp_path / "1.jpg"
    p.write_bytes(b"jpegbytes")
    return p


def fake_urlopen(monkeypatch, reply):
    seen = []

    def fake(req, timeout=None):
        seen.append((req, timeout))
        if isinstance(reply, Exception):
            raise reply
        return Resp(reply)

    monkeypatch.setattr(ol, "urlopen", fake)
    return seen


def answer(text):
    return {"message": {"content": text}}


def test_request_shape(monkeypatch, thumb):
    seen = fake_urlopen(monkeypatch, answer('{"folder": "food"}'))
    ol.OllamaLabeler().decide(REC, PHOTO_CHOICES, thumb)
    req, timeout = seen[0]
    assert req.full_url == "http://127.0.0.1:11434/api/chat"
    assert timeout == 120
    body = json.loads(req.data)
    assert body["model"] == "qwen2.5vl:3b"
    assert body["stream"] is False
    assert body["keep_alive"] == "10m"
    assert body["options"]["temperature"] == 0
    assert body["format"]["properties"]["folder"]["enum"] == ["food", "misc"]
    (msg,) = body["messages"]
    assert msg["role"] == "user"
    assert msg["images"] == [base64.b64encode(b"jpegbytes").decode()]
    assert "food: meals" in msg["content"] and "misc: anything else" in msg["content"]
    assert "clips" not in msg["content"]
    assert "pick `misc`" in msg["content"]


def test_decide_returns_folder(monkeypatch, thumb):
    fake_urlopen(monkeypatch, answer('{"folder": "food"}'))
    assert ol.OllamaLabeler().decide(REC, PHOTO_CHOICES, thumb) == "food"


def test_unparseable_answer_is_unsure(monkeypatch, thumb):
    fake_urlopen(monkeypatch, answer("food!"))
    assert ol.OllamaLabeler().decide(REC, PHOTO_CHOICES, thumb) is None


def test_connection_error_raises_decide_failed(monkeypatch, thumb):
    fake_urlopen(monkeypatch, URLError("refused"))
    with pytest.raises(DecideFailed) as e:
        ol.OllamaLabeler().decide(REC, PHOTO_CHOICES, thumb)
    assert e.value.kind == "conn" and e.value.reason == ol.OLLAMA_NOT_RUNNING


def test_http_error_and_timeout(monkeypatch, thumb):
    import io

    fake_urlopen(monkeypatch, HTTPError("u", 404, "nf", {}, io.BytesIO(b"model not found")))
    with pytest.raises(DecideFailed) as e:
        ol.OllamaLabeler().decide(REC, PHOTO_CHOICES, thumb)
    assert e.value.kind == "http" and "404" in e.value.reason and "model not found" in e.value.reason
    fake_urlopen(monkeypatch, TimeoutError())
    with pytest.raises(DecideFailed) as e:
        ol.OllamaLabeler().decide(REC, PHOTO_CHOICES, thumb)
    assert e.value.kind == "timeout"


def test_remote_host_refused(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://192.168.1.5:11434")
    with pytest.raises(LabelerUnavailable) as e:
        ol.ollama_host()
    assert str(e.value) == ol.OLLAMA_REMOTE


def test_host_normalised(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "0.0.0.0:11434")
    assert ol.ollama_host() == "http://127.0.0.1:11434"
    monkeypatch.setenv("OLLAMA_HOST", "localhost")
    assert ol.ollama_host() == "http://localhost:11434"


def test_status_model_ready_and_missing(monkeypatch):
    fake_urlopen(monkeypatch, {"models": [{"name": "qwen2.5vl:3b"}]})
    assert ol.ollama_status() == (True, True)
    fake_urlopen(monkeypatch, {"models": [{"name": "llama3:8b"}]})
    assert ol.ollama_status() == (True, False)
    monkeypatch.setenv("OLLAMA_MODEL", "llava")
    fake_urlopen(monkeypatch, {"models": [{"name": "llava:latest"}]})
    assert ol.ollama_status() == (True, True)
    fake_urlopen(monkeypatch, URLError("refused"))
    assert ol.ollama_status() == (False, False)


def test_status_lets_remote_error_through(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://10.0.0.2:11434")
    with pytest.raises(LabelerUnavailable):
        ol.ollama_status()


def test_prepare_messages(monkeypatch, tmp_path):
    fake_urlopen(monkeypatch, URLError("refused"))
    with pytest.raises(LabelerUnavailable) as e:
        ol.OllamaLabeler().prepare(CATS, None)
    assert str(e.value) == ol.OLLAMA_NOT_RUNNING
    fake_urlopen(monkeypatch, {"models": []})
    with pytest.raises(LabelerUnavailable) as e:
        ol.OllamaLabeler().prepare(CATS, None)
    assert "ollama pull qwen2.5vl:3b" in str(e.value)


def test_workers_env(monkeypatch):
    assert ol.OllamaLabeler().workers == 2
    monkeypatch.setenv("OLLAMA_WORKERS", "0")
    with pytest.raises(LabelerUnavailable):
        ol.OllamaLabeler()


def test_opener_ignores_system_proxy(monkeypatch):
    from urllib.request import ProxyHandler, build_opener

    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")

    def proxies(opener):
        return [h.proxies for h in opener.handlers if isinstance(h, ProxyHandler) and h.proxies]

    assert proxies(build_opener())  # the default opener does pick the proxy up, so this test can fail
    assert proxies(ol._direct_opener()) == []


def test_cache_tag_follows_model(monkeypatch):
    assert ol.OllamaLabeler().cache_tag == "ollama-qwen2.5vl-3b"
    monkeypatch.setenv("OLLAMA_MODEL", "llava:13b")
    assert ol.OllamaLabeler().cache_tag == "ollama-llava-13b"


def test_unreadable_answer_and_thumb(monkeypatch, thumb, tmp_path):
    from http.client import IncompleteRead

    class Bad(Resp):
        def read(self):
            return b"<html>"

    monkeypatch.setattr(ol, "urlopen", lambda req, timeout=None: Bad({}))
    with pytest.raises(DecideFailed) as e:
        ol.OllamaLabeler().decide(REC, PHOTO_CHOICES, thumb)
    assert e.value.kind == "http" and "could not be read" in e.value.reason
    fake_urlopen(monkeypatch, IncompleteRead(b"x"))
    with pytest.raises(DecideFailed) as e:
        ol.OllamaLabeler().decide(REC, PHOTO_CHOICES, thumb)
    assert e.value.kind == "http"
    with pytest.raises(DecideFailed) as e:
        ol.OllamaLabeler().decide(REC, PHOTO_CHOICES, tmp_path / "gone.jpg")
    assert e.value.kind == "thumb"
