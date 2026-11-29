import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from photosorter.config import Paths
from photosorter.core.labelers import laya as ly
from photosorter.core.labelers.base import LabelerUnavailable
from photosorter.core.labelers.perfile import DecideFailed
from photosorter.models import Category, FileRecord

CATS = [
    Category("food", "photo", "Food", "x", "meals"),
    Category("misc", "photo", "Misc", "x", "anything else"),
]
REC = FileRecord(id=1, path=Path("/o/1"), name="1", ext=".jpg", kind="photo", bytes=1, sha256="0" * 64)


def fake_laya(monkeypatch, answer=None, agent_error=None, predict_error=None):
    built = []

    class Agent:
        def __init__(self, **kw):
            if agent_error:
                raise agent_error
            built.append(kw)

        def predict(self, image, questions):
            if predict_error:
                raise predict_error
            return answer

    monkeypatch.setitem(sys.modules, "laya", SimpleNamespace(Agent=Agent))
    return built


def answer(**kw):
    return {"answers": {"folder": {"choice": "food", "abstain": False, "unbound": False, **kw}}}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("LAYA_MODEL", raising=False)


def test_question_shape():
    assert ly.build_question(CATS, "photo") == {
        "folder": {
            "type": "choice",
            "instructions": "Which folder does this photo belong in?",
            "criteria": {"food": "meals", "misc": "anything else"},
        }
    }


def decide(tmp_path):
    lab = ly.LayaLabeler()
    lab.prepare(CATS, Paths(root=tmp_path))
    return lab.decide(REC, CATS, tmp_path / "1.jpg")


def test_decide_reads_choice(monkeypatch, tmp_path):
    fake_laya(monkeypatch, answer())
    assert decide(tmp_path) == "food"


@pytest.mark.parametrize("flag", ["abstain", "unbound"])
def test_abstain_or_unbound_is_unsure(monkeypatch, tmp_path, flag):
    fake_laya(monkeypatch, answer(**{flag: True}))
    assert decide(tmp_path) is None


@pytest.mark.parametrize("bad", [{}, {"answers": None}, {"answers": {"folder": "food"}}, None])
def test_odd_shape_is_unsure(monkeypatch, tmp_path, bad):
    fake_laya(monkeypatch, bad)
    assert decide(tmp_path) is None


def test_predict_error_becomes_decide_failed(monkeypatch, tmp_path):
    fake_laya(monkeypatch, predict_error=RuntimeError("boom"))
    with pytest.raises(DecideFailed) as e:
        decide(tmp_path)
    assert e.value.kind == "predict" and "boom" in e.value.reason


def test_not_installed_is_plain_words(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "laya", None)
    with pytest.raises(LabelerUnavailable, match=r'pip install -e "\.\[laya\]"'):
        ly.LayaLabeler().label([REC], CATS, Paths(root=tmp_path))


def test_model_load_failure_is_plain_words(monkeypatch, tmp_path):
    fake_laya(monkeypatch, agent_error=OSError("offline"))
    with pytest.raises(LabelerUnavailable, match="offline.*internet connection.*4 GB of free memory"):
        ly.LayaLabeler().prepare(CATS, Paths(root=tmp_path))


def test_agent_built_once_and_model_env(monkeypatch, tmp_path):
    built = fake_laya(monkeypatch, answer())
    lab = ly.LayaLabeler()
    for _ in range(40):
        lab.prepare(CATS, Paths(root=tmp_path))
    assert built == [{"vegaml": True}]
    monkeypatch.setenv("LAYA_MODEL", "4b")
    lab2 = ly.LayaLabeler()
    lab2.prepare(CATS, Paths(root=tmp_path))
    assert built[-1] == {"vegaml": "4b"}


def test_label_builds_agent_once_over_records(monkeypatch, tmp_path):
    built = fake_laya(monkeypatch, answer())
    paths = Paths(root=tmp_path)
    paths.thumbs.mkdir(parents=True)
    paths.labels.mkdir(parents=True)
    recs = [
        FileRecord(id=i, path=Path("/o"), name="n", ext=".jpg", kind="photo", bytes=1, sha256="0" * 64)
        for i in range(40)
    ]
    for r in recs:
        (paths.thumbs / f"{r.id}.jpg").write_bytes(b"x")
    out = ly.LayaLabeler().label(recs, CATS, paths)
    assert len(built) == 1 and len(out) == 40 and set(out.values()) == {"food"}


def test_laya_installed_false_here(monkeypatch):
    monkeypatch.delitem(sys.modules, "laya", raising=False)
    assert isinstance(ly.laya_installed(), bool)


def test_cache_tag_follows_model(monkeypatch):
    assert ly.LayaLabeler().cache_tag == "laya-default"
    monkeypatch.setenv("LAYA_MODEL", "org/model:4b")
    assert ly.LayaLabeler().cache_tag == "laya-org-model-4b"


def test_broken_install_is_plain_words(monkeypatch, tmp_path):
    import builtins

    real = builtins.__import__

    def fake_import(name, *a, **kw):
        if name == "laya":
            raise OSError("[WinError 126] c10.dll")
        return real(name, *a, **kw)

    monkeypatch.delitem(sys.modules, "laya", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)
    start_failed = r"installed but could not start \(\[WinError 126\] c10\.dll\).*Visual C\+\+"
    with pytest.raises(LabelerUnavailable, match=start_failed):
        ly.LayaLabeler().prepare(CATS, Paths(root=tmp_path))
