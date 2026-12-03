"""Образ содержит всё, что читают тесты: иначе `run_tests.sh` в контейнере падает.

Docker на машине разработчика может не быть, а CI запускается только после push, поэтому
раскладку образа проверяем здесь: каждый файл, который тесты открывают как `REPO_ROOT / ...`,
должен попадать в образ одной из инструкций COPY в Dockerfile.
"""

import re
from pathlib import PurePosixPath

from factories import REPO_ROOT

_COPY_RE = re.compile(r"^COPY\s+(?!--from)(.+)$", re.MULTILINE)
_REPO_PATH_RE = re.compile(r'REPO_ROOT\s*/\s*("[^"]+"(?:\s*/\s*"[^"]+")*)')


def copied_sources() -> set[PurePosixPath]:
    sources: set[PurePosixPath] = set()
    for line in _COPY_RE.findall((REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")):
        *srcs, _dest = line.split()
        sources.update(PurePosixPath(s.rstrip("/")) for s in srcs if not s.startswith("--"))
    return sources


def paths_read_by_tests() -> set[PurePosixPath]:
    found: set[PurePosixPath] = set()
    for file in (REPO_ROOT / "tests").glob("*.py"):
        for chain in _REPO_PATH_RE.findall(file.read_text(encoding="utf-8")):
            found.add(PurePosixPath(*re.findall(r'"([^"]+)"', chain)))
    return found


def covered(path: PurePosixPath, sources: set[PurePosixPath]) -> bool:
    return any(path == s or s in path.parents for s in sources)


def test_tests_find_their_files_in_image() -> None:
    sources = copied_sources()
    needed = paths_read_by_tests()
    assert PurePosixPath("data/input.json") in needed  # парсер путей тестов работает
    missing = sorted(str(p) for p in needed if not covered(p, sources))
    assert not missing, f"Dockerfile не копирует в образ: {missing}"


def test_image_has_code_and_resources() -> None:
    sources = copied_sources()
    for path in ("src", "tests", "config", "prompts", "run_tests.sh", "pyproject.toml"):
        assert covered(PurePosixPath(path), sources), path
