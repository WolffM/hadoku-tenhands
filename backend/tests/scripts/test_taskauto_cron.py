"""scripts/taskauto-cron.sh: the stuck-queue page, and a planned drain (#117).

The whole script runs, as cron runs it, with `gh`, `fleet` and `node` replaced
by stand-ins on the PATH it builds for itself ($HOME/.local/bin comes first).
GitHub's run listing and fleet-manager's queue-health output are the two
things that decide the verdict, so those are what each case varies; the
`drainHeldRuns` entry is the shape queue-health emitted for the real hold on
2026-11-29 (hadoku-fleet-manager#186: run 46261450439, hokon's dated lease).
"""

from __future__ import annotations

import json
import stat
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCRIPT = _REPO_ROOT / "scripts" / "taskauto-cron.sh"

REPO = "WolffM/hadoku-tenhands"
RUN_ID = 46261450439

STUCK = "the self-hosted runner is not consuming work"

GH_STUB = r"""#!/usr/bin/env bash
# Answers `gh run list ... --jq EXPR` by applying EXPR to $FIXTURES/runs.json,
# and records `gh workflow run` so the test can see a dispatch went out.
echo "gh $*" >> "$FIXTURES/calls.log"
case "$1 $2" in
  "auth token") echo tok ;;
  "run list")
    while [ $# -gt 0 ]; do [ "$1" = "--jq" ] && { jq -r "$2" "$FIXTURES/runs.json"; exit; }; shift; done
    cat "$FIXTURES/runs.json" ;;
  "workflow run") ;;
  *) echo "unexpected gh $*" >&2; exit 2 ;;
esac
"""

FLEET_STUB = r"""#!/usr/bin/env bash
echo "fleet $*" >> "$FIXTURES/calls.log"
[ -f "$FIXTURES/queue-health.json" ] && cat "$FIXTURES/queue-health.json"
exit "$(cat "$FIXTURES/queue-health.rc" 2>/dev/null || echo 0)"
"""

# `report` reaches monitoring-api through the vault as `node VAULT -- bash -c`;
# recording it is enough to see what would have been reported.
NODE_STUB = r"""#!/usr/bin/env bash
echo "node $* PAYLOAD=$PAYLOAD" >> "$FIXTURES/calls.log"
"""


def _iso(minutes_ago: int) -> str:
    t = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _held(repo: str = REPO, run_id: int | str = RUN_ID) -> dict:
    return {
        "repo": repo,
        "id": str(run_id),
        "ageSec": 28740,
        "drainHeld": {
            "until": "2026-11-30T08:00:00.000Z",
            "nodes": [{
                "node": "hokon",
                "kind": "lease",
                "reason": "cardtable tournament hold",
                "until": "2026-11-30T08:00:00.000Z",
            }],
        },
    }


def _queue_health(held_runs: list[dict], ok: bool = True) -> dict:
    return {"ok": ok, "stuck": len(held_runs), "stranded": 0,
            "drainHeld": len(held_runs), "drainHeldRuns": held_runs}


@pytest.fixture
def cron(tmp_path):
    home = tmp_path / "home"
    bin_dir = home / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    repo_dir = tmp_path / "srv"
    repo_dir.mkdir()
    for name, body in (("gh", GH_STUB), ("fleet", FLEET_STUB), ("node", NODE_STUB)):
        p = bin_dir / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)

    def run(*, runs: list[dict], queue_health=None, qh_rc: int = 0, with_fleet: bool = True):
        (fixtures / "runs.json").write_text(json.dumps(runs))
        if queue_health is not None:
            text = queue_health if isinstance(queue_health, str) else json.dumps(queue_health)
            (fixtures / "queue-health.json").write_text(text)
        (fixtures / "queue-health.rc").write_text(str(qh_rc))
        if not with_fleet:
            (bin_dir / "fleet").unlink()
        env = {"HOME": str(home), "FIXTURES": str(fixtures),
               "TASKAUTO_REPO_DIR": str(repo_dir), "GH_TOKEN": "x"}
        proc = subprocess.run(["bash", str(_SCRIPT)], env=env, capture_output=True,
                              text=True, timeout=60)
        calls_file = fixtures / "calls.log"
        calls = calls_file.read_text() if calls_file.exists() else ""
        state_file = home / ".taskauto" / "cron-state"
        state = state_file.read_text().strip() if state_file.exists() else None
        return proc, calls, state

    return run


def _queued(minutes_ago: int, run_id: int = RUN_ID, status: str = "queued") -> dict:
    return {"status": status, "createdAt": _iso(minutes_ago), "databaseId": run_id}


def test_drain_held_run_is_not_paged(cron):
    """The 2026-11-29 shape: queued for hours, queue-health lists it as held."""
    proc, calls, state = cron(runs=[_queued(479)], queue_health=_queue_health([_held()]))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"taskauto run {RUN_ID} queued 479m, HELD by a planned drain" in proc.stdout
    assert "hokon lease: cardtable tournament hold" in proc.stdout
    assert "until 2026-11-30T08:00:00.000Z" in proc.stdout
    assert STUCK not in proc.stdout
    assert "fleet queue-health --json" in calls
    assert '"failed"' not in calls
    assert state != "failed"
    assert "gh workflow run taskauto.yml" in calls


def test_held_run_after_a_page_reports_the_recovery(cron, tmp_path):
    state = tmp_path / "home" / ".taskauto" / "cron-state"
    state.parent.mkdir(parents=True)
    state.write_text("failed\n")
    proc, calls, final = cron(runs=[_queued(120)], queue_health=_queue_health([_held()]))
    assert proc.returncode == 0, proc.stdout
    assert final == "ok"


def test_unheld_stuck_run_still_pages(cron):
    proc, calls, state = cron(runs=[_queued(60)], queue_health=_queue_health([]))
    assert proc.returncode == 1
    assert f"queued 60m (>= 45m) — {STUCK}" in proc.stdout
    assert f"queue-health does not list run {RUN_ID} as drain-held" in proc.stdout
    assert state == "failed"
    assert "gh workflow run" not in calls


@pytest.mark.parametrize("held", [_held(repo="WolffM/other-repo"), _held(run_id=1)],
                         ids=["other-repo", "other-run"])
def test_a_hold_on_some_other_run_does_not_cover_this_one(cron, held):
    proc, _, state = cron(runs=[_queued(60)], queue_health=_queue_health([held]))
    assert proc.returncode == 1
    assert STUCK in proc.stdout
    assert state == "failed"


def test_queue_health_finding_elsewhere_still_answers(cron):
    """queue-health exits 1 on ANY fleet finding; its drainHeldRuns is still read."""
    proc, _, _ = cron(runs=[_queued(90)],
                      queue_health=_queue_health([_held()], ok=False), qh_rc=1)
    assert proc.returncode == 0, proc.stdout
    assert "HELD by a planned drain" in proc.stdout


@pytest.mark.parametrize("qh, rc, why", [
    ({"ok": False, "error": "rate limited"}, 1, "queue-health gave no drainHeldRuns (exit 1)"),
    ("not json", 0, "queue-health gave no drainHeldRuns (exit 0)"),
    (None, 3, "queue-health gave no drainHeldRuns (exit 3)"),
], ids=["could-not-look", "garbage", "no-output"])
def test_could_not_ask_queue_health_pages(cron, qh, rc, why):
    proc, _, state = cron(runs=[_queued(60)], queue_health=qh, qh_rc=rc)
    assert proc.returncode == 1
    assert STUCK in proc.stdout and why in proc.stdout
    assert state == "failed"


def test_no_fleet_cli_pages(cron):
    proc, _, _ = cron(runs=[_queued(60)], with_fleet=False)
    assert proc.returncode == 1
    assert "no fleet CLI on PATH" in proc.stdout


def test_young_queue_does_not_ask_the_fleet(cron):
    proc, calls, _ = cron(runs=[_queued(10)], queue_health=_queue_health([]))
    assert proc.returncode == 0, proc.stdout
    assert "fleet" not in calls
    assert "gh workflow run" in calls


def test_oldest_of_several_is_the_one_asked_about(cron):
    runs = [_queued(5, run_id=2, status="pending"), _queued(70, run_id=RUN_ID),
            {"status": "completed", "createdAt": _iso(300), "databaseId": 3}]
    proc, _, _ = cron(runs=runs, queue_health=_queue_health([_held()]))
    assert proc.returncode == 0, proc.stdout
    assert f"taskauto run {RUN_ID} queued 70m" in proc.stdout


def test_empty_queue_is_quiet(cron):
    proc, calls, _ = cron(runs=[])
    assert proc.returncode == 0, proc.stdout
    assert "fleet" not in calls
