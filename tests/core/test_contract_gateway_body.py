import httpx
import pytest

from pagelog.core import gateway
from pagelog.core.interfaces import Unknown


@pytest.fixture(autouse=True)
def _fresh():
    gateway.reset()
    yield
    gateway.reset()


def use(monkeypatch, handler):
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(handler))


def test_unknown_body_defaults_to_none_and_is_kept_when_given():
    assert Unknown("x").body is None
    assert Unknown("x", status=422, body="b").body == "b"


def test_422_body_is_kept_masked_and_cut_at_500(monkeypatch):
    use(monkeypatch, lambda req: httpx.Response(422, text="a" * 700))
    with pytest.raises(Unknown) as u:
        gateway.call("POST", "https://x.test/a")
    assert u.value.status == 422 and u.value.body == "a" * 500


def test_key_pattern_in_unknown_body_is_masked(monkeypatch):
    use(monkeypatch, lambda req: httpx.Response(
        422, text='{"message": "bad bot123456:AbC-d_ef at /gateway/box/SECRETID/x"}'))
    with pytest.raises(Unknown) as u:
        gateway.call("POST", "https://x.test/a")
    assert "AbC" not in u.value.body and "SECRETID" not in u.value.body
    assert "bot<token>" in u.value.body
