import os
import socket

import pytest

LOOPBACK = {"127.0.0.1", "::1", "localhost"}

PROVIDER_VARS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "OPENROUTER_API_KEY",
    "APIFY_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "NPM_TOKEN",
)


def _check(address):
    # A str or bytes address is a Unix socket path. Inet addresses are tuples.
    if isinstance(address, tuple) and address:
        host = address[0]
        if isinstance(host, bytes):
            host = host.decode("ascii", "replace")
        if host not in LOOPBACK:
            pytest.fail(f"network call in a test: {host}", pytrace=True)


@pytest.fixture(autouse=True)
def _no_network_no_provider_env(monkeypatch):
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def connect(self, address):
        _check(address)
        return real_connect(self, address)

    def connect_ex(self, address):
        _check(address)
        return real_connect_ex(self, address)

    # create_connection, httpx, urllib, http.client and SDK clients all end in these.
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)

    for name in PROVIDER_VARS:
        monkeypatch.delenv(name, raising=False)
    for name in [n for n in os.environ if n.startswith("BOX_")]:
        monkeypatch.delenv(name, raising=False)
