import ast
from pathlib import Path

TESTS = Path(__file__).parent.parent


def conftest_imports(source: str) -> list[int]:
    """Line numbers where source imports the module named conftest."""
    hits = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            bad = any(a.name == "conftest" for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            bad = node.level == 0 and node.module == "conftest"
        elif isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
            bad = (
                name == "import_module"
                and bool(node.args)
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "conftest"
            )
        else:
            continue
        if bad:
            hits.append(node.lineno)
    return hits


def test_no_test_file_imports_from_conftest():
    offenders = [
        f"{p.relative_to(TESTS)}:{n}"
        for p in TESTS.rglob("*.py")
        for n in conftest_imports(p.read_text())
    ]
    assert offenders == []


def test_scan_flags_import_conftest():
    assert conftest_imports("import conftest") == [1]
    assert conftest_imports("import os, conftest as c") == [1]


def test_scan_flags_from_conftest_import():
    assert conftest_imports("from conftest import FIX") == [1]
    assert conftest_imports("from  conftest  import (\n    FIX,\n)") == [1]


def test_scan_flags_import_module_conftest():
    assert conftest_imports("import importlib\nimportlib.import_module('conftest')") == [2]
    assert conftest_imports("from importlib import import_module\nimport_module('conftest')") == [2]


def test_scan_ignores_comment_and_string():
    source = '# from conftest import FIX\nx = "import conftest"\ny = """from conftest import A"""\n'
    assert conftest_imports(source) == []
