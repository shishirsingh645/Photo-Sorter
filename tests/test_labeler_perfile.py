import threading
from pathlib import Path

import pytest

from photosorter.config import Paths, write_json
from photosorter.core.categories import catch_all_for
from photosorter.core.labelers.base import LabelerUnavailable
from photosorter.core.labelers.perfile import DecideFailed, PerFileLabeler
from photosorter.models import Category, FileRecord

CATS = [
    Category("food", "photo", "Food", "x", "meals"),
    Category("misc", "photo", "Misc", "x", "anything else"),
    Category("clips", "video", "Clips", "x", "a clip"),
    Category("other_v", "video", "Other", "x", "any video"),
]


def rec(i, kind="photo"):
    return FileRecord(id=i, path=Path(f"/o/{i}"), name=str(i), ext=".jpg", kind=kind, bytes=1, sha256="0" * 64)


class Fake(PerFileLabeler):
    name = "fake"

    def __init__(self, answers=None, default="food", on_decide=None):
        self.answers, self.default, self.on_decide = answers or {}, default, on_decide
        self.calls, self.seen = [], []
        self.lock = threading.Lock()

    def decide(self, record, choices, image):
        with self.lock:
            self.calls.append(record.id)
            self.seen.append([c.key for c in choices])
        if self.on_decide:
            self.on_decide(record)
        a = self.answers.get(record.id, self.default)
        if isinstance(a, Exception):
            raise a
        return a


@pytest.fixture
def paths(tmp_path):
    p = Paths(root=tmp_path / "app")
    p.thumbs.mkdir(parents=True)
    p.labels.mkdir(parents=True)
    return p


def make(paths, n, kind="photo"):
    recs = [rec(i, kind) for i in range(n)]
    for r in recs:
        (paths.thumbs / f"{r.id}.jpg").write_bytes(b"x")
    return recs


def test_labels_every_file_and_writes_chunks(paths):
    recs = make(paths, 65)
    got = Fake().label(recs, CATS, paths)
    assert got == {str(i): "food" for i in range(65)}
    for n in range(3):
        assert (paths.labels / f"fake_{n:04d}.json").exists()


def test_choices_match_kind(paths):
    recs = make(paths, 1, "video")
    f = Fake(default="clips")
    f.label(recs, CATS, paths)
    assert f.seen == [["clips", "other_v"]]


@pytest.mark.parametrize("answer", [None, "nope", "clips"])
def test_none_unknown_or_wrong_kind_goes_to_catch_all(paths, answer):
    recs = make(paths, 1)
    got = Fake(default=answer).label(recs, CATS, paths)
    assert got == {"0": catch_all_for(CATS, "photo").key}


def test_missing_thumb_goes_to_catch_all(paths):
    recs = make(paths, 2)
    (paths.thumbs / "1.jpg").unlink()
    f = Fake()
    got = f.label(recs, CATS, paths)
    assert f.calls == [0] and got["1"] == "misc"


def test_resume_skips_cached_ids(paths):
    recs = make(paths, 40)
    write_json(paths.labels / "fake_0000.json", {str(i): "misc" for i in range(30)})
    f = Fake()
    got = f.label(recs, CATS, paths)
    assert sorted(f.calls) == list(range(30, 40))
    assert got["0"] == "misc" and got["35"] == "food"


def test_failure_leaves_file_out(paths):
    recs = make(paths, 5)
    got = Fake({3: DecideFailed("http", "x")}).label(recs, CATS, paths)
    assert "3" not in got and len(got) == 4


def test_breaker_trips_after_streak(paths):
    recs = make(paths, 40)
    f = Fake(default=DecideFailed("conn", "Ollama is not answering."))
    with pytest.raises(LabelerUnavailable, match="Ollama is not answering."):
        f.label(recs, CATS, paths)
    assert len(f.calls) == 10


def test_cancel_stops_early(paths):
    recs = make(paths, 30)
    cancel = threading.Event()
    f = Fake(on_decide=lambda r: cancel.set())
    f.label(recs, CATS, paths, cancel=cancel)
    assert 0 < len(f.calls) < 30


def test_progress_final_event(paths):
    recs = make(paths, 65)
    events = []
    Fake().label(recs, CATS, paths, on_progress=lambda d, t: events.append((d, t)))
    assert events[-1] == (65, 65)


def test_cache_write_failure_is_reported_and_cleaned_up(paths, monkeypatch):
    recs = make(paths, 3)

    def boom(*a):
        raise OSError("disk full")

    monkeypatch.setattr("photosorter.config.os.replace", boom)
    with pytest.raises(LabelerUnavailable, match="could not be saved.*disk full"):
        Fake().label(recs, CATS, paths)
    assert not list(paths.labels.glob("*.tmp"))
