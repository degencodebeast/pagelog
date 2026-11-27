"""Every function declared in interfaces.py keeps its signature in the module that builds it."""
import inspect

import pytest

from pagelog.core import interfaces


def _fits(declared: inspect.Signature, actual: inspect.Signature) -> str | None:
    if declared.return_annotation != actual.return_annotation:
        return f"return type differs: {declared.return_annotation} vs {actual.return_annotation}"
    d, a = list(declared.parameters.values()), list(actual.parameters.values())
    if len(a) < len(d):
        return "fewer parameters than declared"
    for x, y in zip(d, a):
        if (x.name, x.kind, x.default is inspect.Parameter.empty) != \
           (y.name, y.kind, y.default is inspect.Parameter.empty):
            return f"parameter {x.name!r} differs"
        if x.annotation != y.annotation:
            return f"annotation of {x.name!r} differs: {x.annotation} vs {y.annotation}"
        if x.default is not inspect.Parameter.empty and x.default != y.default:
            return f"default of {x.name!r} differs"
    for y in a[len(d):]:  # an extra parameter fails, optional or not: declare it in interfaces.py
        return f"extra parameter {y.name!r} is not declared"
    return None


@pytest.mark.parametrize("name", sorted(interfaces.DECLARED))
def test_implementation_matches_declared_signature(name):
    module, fn, stub = interfaces.DECLARED[name]
    impl = interfaces.resolve(module, fn)
    if impl is None:
        pytest.skip(f"{module}.{fn} is built by a later ticket")
    assert _fits(inspect.signature(stub, eval_str=True),
                 inspect.signature(impl, eval_str=True)) is None


def test_unbuilt_function_raises_not_implemented(monkeypatch):
    # A probe stub that forwards to a module no ticket builds, so this test
    # does not depend on which real modules exist yet.
    def probe() -> None: ...
    stub = interfaces._forward("pagelog._never_built_probe", "run")(probe)
    monkeypatch.delitem(interfaces.DECLARED, "probe")
    with pytest.raises(NotImplementedError):
        stub()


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


def test_real_import_error_inside_a_built_module_is_not_hidden(tmp_path, monkeypatch):
    pkg = tmp_path / "brokenpkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "mod.py").write_text("import not_a_real_package_xyz\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(ModuleNotFoundError, match="not_a_real_package_xyz"):
        interfaces.resolve("brokenpkg.mod", "f")
    assert interfaces.resolve("brokenpkg.absent", "f") is None
    assert interfaces.resolve("pagelog.core.clock", "absent_fn") is None


def test_new_declarations():
    for n in ("store_slug", "config_public_watches", "rules_version"):
        assert n in interfaces.DECLARED
    assert interfaces.store_slug("@u/p") == "u-p"
    assert interfaces.rules_version()


def test_fits_compares_types():
    stub = interfaces.DECLARED["ledger_reserve"][2]

    def right(amount_usd: float, what: str) -> interfaces.Reservation: ...
    def wrong_param(amount_usd: str, what: str) -> interfaces.Reservation: ...
    def wrong_return(amount_usd: float, what: str) -> None: ...

    sig = lambda f: inspect.signature(f, eval_str=True)  # noqa: E731
    declared = sig(stub)
    assert _fits(declared, sig(right)) is None
    assert "annotation" in _fits(declared, sig(wrong_param))
    assert "return" in _fits(declared, sig(wrong_return))


def test_fits_rejects_an_extra_optional_parameter_and_a_dropped_one():
    def declared(a: int, b: str = "x") -> None: ...
    def extra_optional(a: int, b: str = "x", c: int = 0) -> None: ...
    def extra_required(a: int, b: str = "x", c: int = 0, *, d: int) -> None: ...
    def dropped(a: int) -> None: ...
    def renamed(a: int, c: str = "x") -> None: ...
    def same(a: int, b: str = "x") -> None: ...

    sig = lambda f: inspect.signature(f, eval_str=True)  # noqa: E731
    assert _fits(sig(declared), sig(same)) is None
    assert "extra parameter 'c'" in _fits(sig(declared), sig(extra_optional))
    assert "extra parameter" in _fits(sig(declared), sig(extra_required))
    assert "fewer" in _fits(sig(declared), sig(dropped))
    assert "differs" in _fits(sig(declared), sig(renamed))
