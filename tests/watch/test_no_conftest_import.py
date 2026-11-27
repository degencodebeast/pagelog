from pathlib import Path

TESTS = Path(__file__).parent.parent


def test_no_test_file_imports_from_conftest():
    needle = "from conftest " + "import"
    offenders = [
        str(p.relative_to(TESTS))
        for p in TESTS.rglob("*.py")
        if needle in p.read_text()
    ]
    assert offenders == []
