"""Every function declared in interfaces.py keeps its signature in the module that builds it."""
import importlib
import inspect

import pytest

from pagelog.core import interfaces


def _fits(declared: inspect.Signature, actual: inspect.Signature) -> str | None:
    d, a = list(declared.parameters.values()), list(actual.parameters.values())
    if len(a) < len(d):
        return "fewer parameters than declared"
    for x, y in zip(d, a):
        if (x.name, x.kind, x.default is inspect.Parameter.empty) != \
           (y.name, y.kind, y.default is inspect.Parameter.empty):
            return f"parameter {x.name!r} differs"
        if x.default is not inspect.Parameter.empty and x.default != y.default:
            return f"default of {x.name!r} differs"
    for y in a[len(d):]:
        if y.default is inspect.Parameter.empty and y.kind not in (y.VAR_POSITIONAL, y.VAR_KEYWORD):
            return f"extra required parameter {y.name!r}"
    return None


@pytest.mark.parametrize("name", sorted(interfaces.DECLARED))
def test_implementation_matches_declared_signature(name):
    module, fn, stub = interfaces.DECLARED[name]
    try:
        impl = getattr(importlib.import_module(module), fn)
    except (ImportError, AttributeError):
        pytest.skip(f"{module}.{fn} is built by a later ticket")
    assert _fits(inspect.signature(stub), inspect.signature(impl)) is None


def test_unbuilt_function_raises_not_implemented():
    with pytest.raises(NotImplementedError):
        interfaces.alert_send({})


def test_forwarding_reaches_the_implementation(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T12:00:00Z")
    assert interfaces.clock_stamp() == "20261127T120000Z"
    assert interfaces.ledger_append({"event": "t"})["day"] == "2026-11-27"


def test_functions_named_by_the_ticket_are_declared():
    for n in ("ledger_append", "ledger_read", "ledger_reserve", "cards_get", "secrets_check",
              "clock_now", "direct_call", "scan_run", "release_dispatch", "store_list_receipts",
              "gateway_call", "receipt_write", "cards_decide", "cards_create"):
        assert n in interfaces.DECLARED
