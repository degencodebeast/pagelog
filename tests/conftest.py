"""Autouse guard for every test: no non-loopback network, no provider secrets.

Known limits:
- A test that uses the C type _socket.socket directly bypasses the guard.
- Child processes are not guarded; their environment is still scrubbed.
- Code that catches BaseException can swallow the failure the guard raises.
"""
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


SECRET_SUFFIXES = ("_TOKEN", "_API_KEY", "_SECRET", "_AUTH_TOKEN")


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

    real_sendto = socket.socket.sendto
    real_sendmsg = socket.socket.sendmsg

    def sendto(self, data, *args):
        _check(args[-1])
        return real_sendto(self, data, *args)

    def sendmsg(self, buffers, *args):
        if len(args) >= 3:
            _check(args[2])
        return real_sendmsg(self, buffers, *args)

    # create_connection, httpx, urllib, http.client and SDK clients all end in these.
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)

    monkeypatch.setattr(socket.socket, "sendto", sendto)
    monkeypatch.setattr(socket.socket, "sendmsg", sendmsg)

    for name in PROVIDER_VARS:
        monkeypatch.delenv(name, raising=False)
    for name in [
        n for n in os.environ if n.startswith("BOX_") or n.endswith(SECRET_SUFFIXES)
    ]:
        monkeypatch.delenv(name, raising=False)
