"""The actionability scripts report a state file they could not read.

Each of them used to read per-issue JSON through `except Exception: pass`, so
a truncated judge, outcome or override file dropped out of the cohort or the
review page without a word and the totals still looked complete (#206, #215).
These build a real state tree with one corrupt file in it and check that the
script still reads the good ones, names the bad one on stderr, and counts it.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def _issue(root: Path, batch: str, iid: str, *, judge: str | None = None,
           override: str | None = None) -> Path:
    iss = root / "state" / batch / iid
    _write(iss / "09-submittable" / "submission_judge.json",
           judge if judge is not None else json.dumps({"verdict": "pass", "score": 7}))
    _write(iss / "outcomes" / "upstream_state.json", json.dumps({"state": "not_submitted"}))
    _write(iss / "01-eligible" / "issue_brief.json",
           json.dumps({"issue": {"repo_full": iid.rsplit("-", 1)[0].replace("__", "/"),
                                 "number": int(iid.rsplit("-", 1)[1])}}))
    if override is not None:
        _write(iss / "awaiting" / "override_decision.json", override)
    return iss


def test_read_json_reports_and_counts_a_corrupt_file(tmp_path, capsys):
    json_io = _load("json_io")
    bad = tmp_path / "bad.json"
    bad.write_text('{"verdict": "pa')
    skipped: list[str] = []

    assert json_io.read_json(bad, skipped) is None
    assert json_io.read_json(tmp_path / "missing.json", skipped) is None

    (tmp_path / "ok.json").write_text('{"a": 1}')
    assert json_io.read_json(tmp_path / "ok.json", skipped) == {"a": 1}
    assert len(skipped) == 2
    assert "JSONDecodeError" in skipped[0] and str(bad) in skipped[0]
    assert "FileNotFoundError" in skipped[1]
    assert str(bad) in capsys.readouterr().err


def test_read_json_lets_a_caller_bug_propagate(tmp_path):
    json_io = _load("json_io")
    with pytest.raises(AttributeError):
        json_io.read_json("not-a-path")  # type: ignore[arg-type]


def test_backfill_cohort_counts_what_it_left_out(tmp_path, monkeypatch, capsys):
    backfill = _load("backfill_actionability")
    monkeypatch.setattr(backfill, "REPO_ROOT", tmp_path)
    _issue(tmp_path, "b1", "acme__good-1")
    _issue(tmp_path, "b1", "acme__corrupt-2", judge='{"verdict": ')
    _issue(tmp_path, "b1", "acme__badoverride-3", override="not json")
    _issue(tmp_path, "b1", "acme__listjudge-4", judge="[1, 2]")

    skipped: list[str] = []
    cohort = backfill.collect_cohort(skipped)

    assert sorted(c["issue_id"] for c in cohort) == ["acme__badoverride-3", "acme__good-1"]
    kept = {c["issue_id"]: c for c in cohort}
    assert kept["acme__badoverride-3"]["operator_override"] is None
    assert kept["acme__good-1"]["judge_score"] == 7
    assert len(skipped) == 3
    assert any("acme__corrupt-2" in s for s in skipped)
    assert any("acme__badoverride-3" in s for s in skipped)
    assert any("acme__listjudge-4" in s and "expected a JSON object" in s for s in skipped)
    err = capsys.readouterr().err
    assert "acme__corrupt-2" in err and "acme__listjudge-4" in err


@pytest.mark.parametrize("script", ["review_actionability", "render_actionability_html"])
def test_operator_context_names_the_unreadable_file(script, tmp_path, monkeypatch, capsys):
    mod = _load(script)
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    iss = _issue(tmp_path, "b1", "acme__repo-5", override="{oops")
    _write(iss / "transitions.jsonl", '{"to": "eligible"}\n{"to": "aborted"\n')

    ctx = mod._operator_context("acme/repo", 5)

    assert ctx["batch_id"] == "b1"
    assert ctx["outcome"] == {"state": "not_submitted"}
    assert ctx["override"] is None
    assert ctx["last_transition"] is None
    err = capsys.readouterr().err
    assert "override_decision.json" in err
    assert "transitions.jsonl (last line)" in err


@pytest.mark.parametrize("script,fn", [("review_actionability", "_collect_backfill_targets"),
                                       ("render_actionability_html", "_collect_targets")])
def test_collect_targets_reports_a_corrupt_result(script, fn, tmp_path, monkeypatch, capsys):
    mod = _load(script)
    monkeypatch.setattr(mod, "BACKFILL_DIR", tmp_path)
    _write(tmp_path / "b1__acme__repo-1.json", json.dumps({"slug": "acme/repo", "number": 1}))
    _write(tmp_path / "b1__acme__repo-2.json", '{"slug": "acme/re')

    assert getattr(mod, fn)(None) == [("acme/repo", 1)]
    err = capsys.readouterr().err
    assert "b1__acme__repo-2.json" in err
    assert "1 backfill result(s) unreadable" in err
