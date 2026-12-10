"""`scripts/taskauto_run.py`, the operator CLI beside the pm2 service.

It kept its own copy of the service's per-repo tables and gh/http/git
helpers, and the copy drifted: its tenhands `test_command` named an
interpreter under a checkout path that no longer exists, so a `--live` run
could not have verified a change (#146). The CLI now imports them from
`run_taskauto`; these tests pin that, and check that every configured suite
interpreter is a real file.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

import run_taskauto

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "taskauto_run.py"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("taskauto_run_script", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_shares_the_services_tables_and_helpers(script):
    for name in ("POLICIES", "HEALTH", "_gh", "_http", "_git"):
        assert getattr(script, name) is getattr(run_taskauto, name), name


@pytest.mark.parametrize("repo", sorted(run_taskauto.POLICIES))
def test_every_suite_interpreter_exists(repo):
    command = run_taskauto.POLICIES[repo].test_command
    assert command, f"{repo} has a policy but no test command"
    assert Path(command[0]).is_file(), f"{repo} test_command runs {command[0]!r}, which does not exist"
