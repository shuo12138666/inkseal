from pathlib import Path
from shutil import copytree, ignore_patterns

import pytest

from inkseal.book import load
from inkseal.epub import build

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "sample-book"


@pytest.fixture
def config(tmp_path):
    copytree(SAMPLE, tmp_path / "sample", ignore=ignore_patterns("dist"))
    return tmp_path / "sample" / "book.toml"


@pytest.fixture
def book(config):
    return load(config)


@pytest.fixture
def epub(book):
    return build(book)
