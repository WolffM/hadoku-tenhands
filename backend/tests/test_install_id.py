"""Tests for ``install_id.py``: this machine's ``X-Hadoku-Install``, sent beside
every ``X-User-Key`` that goes to the edge.

The id is read from ``$XDG_CONFIG_HOME/hadoku/install-id``; each test points
``XDG_CONFIG_HOME`` at its own temporary directory, so the machine's real id is
never read here.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import install_id
from install_id import install_headers
from middleware import whoami
from temporal import claude_tokens as CT
from tests.support import vault

ID = "0123456789abcdef0123456789abcdef"


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    install_id.reset_install_headers()
    yield tmp_path
    install_id.reset_install_headers()


def write_id(config_home, text: str) -> None:
    (config_home / "hadoku").mkdir(exist_ok=True)
    (config_home / "hadoku" / "install-id").write_text(text)


def test_the_id_dev_vault_wrote_is_sent(config_home):
    write_id(config_home, ID + "\n")
    assert install_headers() == {"X-Hadoku-Install": ID}


def test_no_file_sends_nothing_and_creates_nothing(config_home):
    assert install_headers() == {}
    assert not (config_home / "hadoku").exists()


@pytest.mark.parametrize("text", [
    "",
    ID[:-1],                     # 31 characters
    ID + "0",                    # 33
    ID.upper(),                  # not lower-case hex
    "g" + ID[1:],                # not hex at all
    ID + "\n" + ID,              # two lines
])
def test_a_malformed_file_sends_nothing(config_home, text):
    write_id(config_home, text)
    assert install_headers() == {}


def test_the_id_is_read_once_per_process(config_home):
    write_id(config_home, ID)
    assert install_headers() == {"X-Hadoku-Install": ID}
    (config_home / "hadoku" / "install-id").unlink()
    assert install_headers() == {"X-Hadoku-Install": ID}


def test_a_caller_mutating_the_result_does_not_change_the_next(config_home):
    write_id(config_home, ID)
    install_headers().clear()
    assert install_headers() == {"X-Hadoku-Install": ID}


# ── real requests carry both headers ─────────────────────────────────────


def test_a_lease_request_carries_the_key_and_the_install_id(config_home, crossposter):
    write_id(config_home, ID)
    CT.LeaseClient.from_env().lease()
    assert crossposter.leases, "the key was refused"
    assert crossposter.installs == [ID]


def test_a_lease_request_without_an_id_carries_no_header(crossposter):
    CT.LeaseClient.from_env().lease()
    assert crossposter.leases
    assert crossposter.installs == [None]


def test_whoami_forwards_the_install_id_beside_the_key(config_home, monkeypatch):
    write_id(config_home, ID)
    seen: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            seen.append({k: self.headers.get(k) for k in ("X-User-Key", "X-Hadoku-Install")})
            raw = json.dumps({"valid": True, "userType": "service", "member": False}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        monkeypatch.setattr(whoami, "WHOAMI_URL", f"http://127.0.0.1:{server.server_address[1]}/session/whoami")
        assert whoami._fetch_from_whoami("caller-key") == ("service", False)
    finally:
        server.shutdown()
        server.server_close()
    assert seen == [{"X-User-Key": "caller-key", "X-Hadoku-Install": ID}]


def test_the_test_suites_vault_fetch_forwards_the_install_id_beside_the_key(config_home, monkeypatch):
    """The suite's own broker fetch is a keyed call to the edge like any other:
    without the id, every run from a new network paged the auth channel (#143)."""
    write_id(config_home, ID)
    seen: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            seen.append({k: self.headers.get(k) for k in ("X-User-Key", "X-Hadoku-Install")})
            raw = json.dumps({"success": True, "value": "not-a-secret"}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    # `fetch` and `service_key` are cached per process; a fake value left in
    # either would reach the real-CLI judge test that fetches the same name.
    vault.fetch.cache_clear()
    vault.service_key.cache_clear()
    try:
        monkeypatch.setattr(vault, "BROKER", f"http://127.0.0.1:{server.server_address[1]}/mgmt")
        monkeypatch.setenv("HADOKU_VAULT_KEY", "caller-key")
        monkeypatch.delenv("HADOKU_SERVICE_KEY", raising=False)
        assert vault.fetch("HADOKU_SERVICE_KEY") == "not-a-secret"
    finally:
        vault.fetch.cache_clear()
        vault.service_key.cache_clear()
        server.shutdown()
        server.server_close()
    assert seen == [{"X-User-Key": "caller-key", "X-Hadoku-Install": ID}]
