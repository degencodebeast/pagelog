import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

ROOT_CONFTEST = Path(__file__).resolve().parents[1] / "conftest.py"


@pytest.mark.parametrize("host", ["example.com", "93.184.216.34"])
def test_outside_connect_fails_before_any_packet(host):
    s = socket.socket()
    start = time.monotonic()
    with pytest.raises(pytest.fail.Exception) as info:
        s.connect((host, 80))
    s.close()
    assert str(info.value) == f"network call in a test: {host}"
    assert time.monotonic() - start < 1


def test_connect_ex_and_create_connection_are_guarded():
    s = socket.socket()
    with pytest.raises(pytest.fail.Exception, match="network call in a test: example.com"):
        s.connect_ex(("example.com", 80))
    s.close()
    with pytest.raises(pytest.fail.Exception, match="network call in a test: 192.0.2.1"):
        socket.create_connection(("192.0.2.1", 80), timeout=1)


def test_http_client_is_guarded():
    import http.client

    conn = http.client.HTTPConnection("192.0.2.1", 80, timeout=1)
    with pytest.raises(pytest.fail.Exception, match="network call in a test: 192.0.2.1"):
        conn.request("GET", "/")
    conn.close()


def test_udp_sendto_and_sendmsg_are_guarded():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
        with pytest.raises(pytest.fail.Exception, match="network call in a test: 192.0.2.1"):
            u.sendto(b"x", ("192.0.2.1", 9))
        with pytest.raises(pytest.fail.Exception, match="network call in a test: 192.0.2.1"):
            u.sendto(b"x", 0, ("192.0.2.1", 9))
        with pytest.raises(pytest.fail.Exception, match="network call in a test: 192.0.2.1"):
            u.sendmsg([b"x"], [], 0, ("192.0.2.1", 9))


def test_loopback_connect_is_allowed():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        client = socket.create_connection(server.getsockname(), timeout=2)
        peer, _ = server.accept()
        client.close()
        peer.close()


def test_unix_socket_is_allowed():
    d = tempfile.mkdtemp(prefix="pl")
    try:
        path = os.path.join(d, "s")
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(path)
            server.listen(1)
            with socket.socket(socket.AF_UNIX) as client:
                client.connect(path)
                peer, _ = server.accept()
                peer.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_provider_variables_are_absent_even_when_set_outside(tmp_path):
    shutil.copy(ROOT_CONFTEST, tmp_path / "conftest.py")
    (tmp_path / "test_inner.py").write_text(
        "import os\n"
        "def test_env():\n"
        "    names = ['ANTHROPIC_API_KEY','ANTHROPIC_BASE_URL','OPENROUTER_API_KEY',\n"
        "             'APIFY_TOKEN','TELEGRAM_BOT_TOKEN','GITHUB_TOKEN','GH_TOKEN',\n"
        "             'NPM_TOKEN','BOX_TOKEN','BOX_REGION','FOO_API_KEY','BAR_SECRET',\n"
        "             'SPRITES_TOKEN','ANTHROPIC_AUTH_TOKEN']\n"
        "    assert [n for n in names if n in os.environ] == []\n"
    )
    env = dict(os.environ)
    for name in (
        "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "OPENROUTER_API_KEY", "APIFY_TOKEN",
        "TELEGRAM_BOT_TOKEN", "GITHUB_TOKEN", "GH_TOKEN", "NPM_TOKEN", "BOX_TOKEN", "BOX_REGION", "FOO_API_KEY", "BAR_SECRET",
        "SPRITES_TOKEN", "ANTHROPIC_AUTH_TOKEN",
    ):
        env[name] = "fake-value"
    out = subprocess.run(
        [sys.executable, "-m", "pytest", str(tmp_path), "-q", "-p", "no:cacheprovider"],
        env=env, cwd=tmp_path, capture_output=True, text=True,
    )
    assert out.returncode == 0, out.stdout + out.stderr
