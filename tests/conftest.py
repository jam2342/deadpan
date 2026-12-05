import textwrap
from pathlib import Path

import pytest

from tellstrip.config import Config
from tellstrip.core import SourceFile
from tellstrip.engine import check, fix

FIXTURES = Path(__file__).parent / "fixtures"


def source(code: str, path: str = "mod.py", **config) -> SourceFile:
    return SourceFile(path, textwrap.dedent(code).lstrip("\n"), Config(**config))


def codes(code: str, **config) -> list[str]:
    return [f.code for f in check(source(code, **config))]


def fixed(code: str, **config) -> str:
    src = source(code, **config)
    return fix(src, lambda t: SourceFile(src.path, t, src.config)).text


@pytest.fixture
def fixtures() -> Path:
    return FIXTURES
