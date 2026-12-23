"""What the two actionability review scripts read, in one place.

`review_actionability.py` (markdown) and `render_actionability_html.py` (one
HTML page) show the same issues from the same backfill results and state
tree. Each used to carry its own copy of these readers, and the copies drifted:
only the HTML page read the submission judge, and the unreadable-JSON fix had
to land in both (#213). Both scripts now read through here.
"""

from __future__ import annotations

import sys
from pathlib import Path

from json_io import loads, read_json

REPO_ROOT = Path(__file__).resolve().parents[1]
STATE_ROOT = REPO_ROOT / "state"
BACKFILL_DIR = REPO_ROOT / "scripts" / "backfill_output"


def _issue_dir_name(slug: str, number: int) -> str:
    return f"{slug.replace('/', '__')}-{number}"


def find_backfill_result(slug: str, number: int, backfill_dir: Path = BACKFILL_DIR) -> dict | None:
    """The backfill output JSON for slug+number, or None if absent or unreadable."""
    needle = f"{_issue_dir_name(slug, number)}.json"
    for f in backfill_dir.glob("*.json"):
        if f.name.endswith(needle):
            d = read_json(f)
            return d if isinstance(d, dict) else None
    return None


def operator_context(slug: str, number: int, state_root: Path = STATE_ROOT) -> dict:
    """Operator-side context for an issue from the first batch that has it.

    Keys, each present only when its file exists: `batch_id`, `override`
    (awaiting/override_decision.json), `last_transition` (last line of
    transitions.jsonl), `outcome` (outcomes/upstream_state.json) and
    `submission_judge` (09-submittable/submission_judge.json, the judge that
    scored the agent's PR, as opposed to the rubric, which judges the issue).
    A file that exists but cannot be parsed is reported and maps to None.
    """
    ctx: dict = {}
    if not state_root.exists():
        return ctx
    needle_dir = _issue_dir_name(slug, number)
    for batch in state_root.iterdir():
        candidate = batch / needle_dir
        if not batch.is_dir() or not candidate.is_dir():
            continue
        ctx["batch_id"] = batch.name
        override_p = candidate / "awaiting" / "override_decision.json"
        if override_p.exists():
            ctx["override"] = read_json(override_p)
        transitions_p = candidate / "transitions.jsonl"
        if transitions_p.exists():
            last_line = next((raw for raw in reversed(transitions_p.read_text().splitlines()) if raw.strip()), None)
            if last_line:
                ctx["last_transition"] = loads(last_line, f"{transitions_p} (last line)")
        outcomes_p = candidate / "outcomes" / "upstream_state.json"
        if outcomes_p.exists():
            ctx["outcome"] = read_json(outcomes_p)
        sj_p = candidate / "09-submittable" / "submission_judge.json"
        if sj_p.exists():
            ctx["submission_judge"] = read_json(sj_p)
        break
    return ctx


def collect_targets(filt: str | None, backfill_dir: Path = BACKFILL_DIR) -> list[tuple[str, int]]:
    """(slug, number) pairs from backfill_dir matching the agreement filter, deduped in order.

    An issue can appear in several batches; it is listed once. Unreadable
    results are named on stderr and counted.
    """
    targets: list[tuple[str, int]] = []
    seen: set[tuple[str, int]] = set()
    skipped: list[str] = []
    for f in sorted(backfill_dir.glob("*.json")):
        if f.name == "_summary.json":
            continue
        d = read_json(f, skipped)
        if not isinstance(d, dict):
            continue
        if filt and d.get("agreement") != filt:
            continue
        slug = d.get("slug")
        num = d.get("number")
        if slug and num and (slug, int(num)) not in seen:
            seen.add((slug, int(num)))
            targets.append((slug, int(num)))
    if skipped:
        print(f"  !! {len(skipped)} backfill result(s) unreadable, left out (listed above)", file=sys.stderr)
    return targets
