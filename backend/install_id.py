"""This machine's installation id, sent as ``X-Hadoku-Install`` beside every
``X-User-Key`` that goes to the edge (``https://hadoku.me/...``).

A key used from a network the edge has not seen for its identity pages the
operator's auth channel unless the request carries an installation id it
already knows (hadoku_site ``workers/edge-router/src/key-use.ts``). hokon's
NordVPN exit changes, so every keyed call from hokon without the id re-paged on
every change.

dev-vault creates the id at ``$XDG_CONFIG_HOME/hadoku/install-id`` (default
``~/.config/hadoku/install-id``); this only reads it, once per process. No file,
or one that is not 32 hex characters, sends nothing extra. The id is never
logged. Stdlib only, so the operator scripts that run under the system python
can import it.

Mirrors hadoku_site's ``packages/execlog-py/execlog/reporter.py``
``install_headers()``.
"""

from __future__ import annotations

import logging
import os
import re

logger = logging.getLogger(__name__)

HEADER = "X-Hadoku-Install"
_INSTALL_ID = re.compile(r"^[0-9a-f]{32}$")
_cached: dict[str, str] | None = None


def install_headers() -> dict[str, str]:
    """``{"X-Hadoku-Install": <id>}``, or ``{}`` when this machine has none.

    Returns a fresh dict each call, so a caller may merge or mutate it freely.
    """
    global _cached
    if _cached is None:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        path = os.path.join(base, "hadoku", "install-id")
        found = ""
        try:
            with open(path, encoding="utf-8") as f:
                found = f.read().strip()
        except FileNotFoundError:
            pass
        except OSError as err:
            # A file that exists but cannot be read is worth saying once.
            logger.warning("cannot read %s: %s", path, err.strerror or type(err).__name__)
        _cached = {HEADER: found} if _INSTALL_ID.fullmatch(found) else {}
    return dict(_cached)


def reset_install_headers() -> None:
    """Tests only: forget the id read so far."""
    global _cached
    _cached = None
