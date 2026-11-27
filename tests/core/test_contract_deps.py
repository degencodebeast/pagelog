"""One import test per locked package (ticket 05a, G34)."""
import importlib

import pytest


@pytest.mark.parametrize("module", [
    "starlette", "uvicorn", "python_multipart", "tomli_w", "agno", "anthropic", "httpx",
])
def test_locked_package_imports(module):
    importlib.import_module(module)


def test_agno_anthropic_extra_imports():
    importlib.import_module("agno.models.anthropic")
