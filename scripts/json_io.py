"""Read a JSON file from the state/backfill trees, saying so when it can't.

The actionability scripts walk hundreds of per-issue JSON files, and every one
of them used to read through `except Exception: pass`, so a corrupt or
truncated file vanished from the cohort or the review without a word and the
totals still looked whole. This reads the file, and on failure prints the path
and the error to stderr and records it in `skipped`, so the caller can report
how many it left out.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def _report(reason: str, skipped: list[str] | None) -> None:
    print(f"  skipped unreadable JSON {reason}", file=sys.stderr)
    if skipped is not None:
        skipped.append(reason)


def read_json(path: Path, skipped: list[str] | None = None) -> Any | None:
    """Parse `path`, or return None after reporting why it could not be read.

    Only unreadable (OSError) and unparseable (ValueError, which covers
    JSONDecodeError and UnicodeDecodeError) files are caught; anything else is
    a bug in the caller and propagates.
    """
    try:
        text = path.read_text()
    except (OSError, ValueError) as e:
        _report(f"{path}: {type(e).__name__}: {e}", skipped)
        return None
    return loads(text, str(path), skipped)


def loads(text: str, source: str, skipped: list[str] | None = None) -> Any | None:
    """Parse `text` (read from `source`), or return None after reporting why."""
    try:
        return json.loads(text)
    except ValueError as e:
        _report(f"{source}: {type(e).__name__}: {e}", skipped)
        return None
