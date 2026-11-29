"""The labeller table and the saved default."""

from __future__ import annotations

from photosorter.config import Paths, write_json
from photosorter.core.labelers.choice import make_labeler, read_default_labeler, resolve_labeler
from photosorter.core.labelers.laya import LayaLabeler
from photosorter.core.labelers.ollama import OllamaLabeler


def test_make_labeler_new_names():
    assert isinstance(make_labeler("laya"), LayaLabeler)
    assert isinstance(make_labeler("ollama"), OllamaLabeler)


def test_default_labeler_saved_and_bad_value(tmp_path):
    paths = Paths(root=tmp_path)
    assert read_default_labeler(paths) == "claude"  # no file
    write_json(paths.settings_file, {"labeler": "laya"})
    assert read_default_labeler(paths) == "laya"
    assert resolve_labeler(paths, None) == "laya"
    assert resolve_labeler(paths, "jev") == "jev"
    write_json(paths.settings_file, {"labeler": "nonsense"})
    assert read_default_labeler(paths) == "claude"
    for raw in ("not json{", "[1, 2]", '{"labeler": 3}'):
        paths.settings_file.write_text(raw, encoding="utf-8")
        assert read_default_labeler(paths) == "claude"


def test_saved_jev_default_reads_as_claude(tmp_path):
    """Jev is never a saved default: it must be asked for with --labeler jev."""
    paths = Paths(root=tmp_path)
    write_json(paths.settings_file, {"labeler": "jev"})
    assert read_default_labeler(paths) == "claude"
    assert resolve_labeler(paths, None) == "claude"
