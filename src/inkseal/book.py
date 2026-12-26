"""Book configuration, project-relative paths and the canonical text edition."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .markdown import Chapter, parse


def positive(value: int) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("Sample sizes must be positive integers")
    return value


def local(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or "\x00" in relative or Path(relative).anchor:
        raise ValueError(f"Expected a project-relative path: {relative!r}")
    result = (root / relative).resolve()
    if not result.is_relative_to(root):
        raise ValueError(f"Path leaves book directory: {relative}")
    return result


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
        try:
            handle.write(data)
        except OSError:
            handle.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@dataclass(frozen=True)
class Volume:
    title: str
    chapters: list[Chapter]


@dataclass(frozen=True)
class Book:
    root: Path
    title: str
    author: str
    volumes: list[Volume]
    language: str = "zh-CN"
    filename: str = "book.epub"
    cover: str = ""
    theme: str = "paper"
    css: str = ""
    copyright: str = ""
    registration: str = ""
    identifier: str = ""
    metadata: dict[str, str] = field(default_factory=dict)
    chars_per_page: int = 500
    pages: int = 30

    @property
    def output(self):
        return local(self.root, "dist") / self.filename

    @property
    def plain(self) -> str:
        parts = []
        for volume in self.volumes:
            if volume.title:
                parts.append(volume.title)
            parts.extend(c.plain for c in volume.chapters)
        return "\n\n".join(parts) + "\n"

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.plain.encode("utf-8")).hexdigest()


def _files(root: Path, folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise ValueError(f"Missing chapter directory: {folder.name}")
    return sorted(
        (
            local(root, str(p.relative_to(root)))
            for p in folder.iterdir()
            if p.suffix.lower() == ".md" and p.is_file()
        ),
        key=lambda p: [
            int(x) if x.isascii() and x.isdigit() else x.casefold()
            for x in re.split(r"([0-9]+)", p.name)
        ],
    )


def _keys(table: dict, allowed: set[str], name: str):
    if not isinstance(table, dict):
        raise ValueError(f"Expected a {name} table")
    extra = table.keys() - allowed
    if extra:
        raise ValueError(f"Unknown {name} settings: {', '.join(sorted(extra))}")


def _text(value, key):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Expected non-empty text for {key}")
    return value.strip()


def load(path: Path) -> Book:
    path = path.resolve()
    root = path.parent
    cfg = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    _keys(cfg, {"book", "volumes", "metadata", "attestation"}, "root")
    raw = cfg.get("book", {})
    _keys(
        raw,
        {
            "title",
            "author",
            "language",
            "filename",
            "cover",
            "theme",
            "css",
            "copyright",
            "registration",
            "identifier",
        },
        "book",
    )
    book = {k: _text(v, k) for k, v in raw.items()}
    for key in ("title", "author"):
        if key not in book:
            raise ValueError(f"Missing book.{key}")
    if not re.fullmatch(r"[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*", book.get("language", "zh-CN")):
        raise ValueError("Expected a language tag such as zh-CN or en")
    filename = book.get("filename", "book.epub")
    if not re.fullmatch(r'[^/\\:*?"<>|\x00-\x1f]+\.epub', filename):
        raise ValueError("filename must be a single .epub filename")
    if book.get("theme", "paper") not in {"paper", "ink"}:
        raise ValueError("theme must be paper or ink")
    for key in ("cover", "css"):
        if key in book and not local(root, book[key]).is_file():
            raise ValueError(f"Missing {key}: {book[key]}")
    meta = cfg.get("metadata", {})
    if not isinstance(meta, dict) or any(not re.fullmatch(r"[A-Za-z][\w.-]*", k) for k in meta):
        raise ValueError("Use metadata keys starting with a letter")
    meta = {k: _text(v, k) for k, v in meta.items()}
    sampling = cfg.get("attestation", {})
    _keys(sampling, {"chars_per_page", "pages"}, "attestation")
    for value in sampling.values():
        positive(value)

    specs = cfg.get("volumes")
    if not isinstance(specs, list) or not specs:
        raise ValueError("At least one [[volumes]] table is required")
    seen, volumes = set(), []
    for spec in specs:
        _keys(spec, {"title", "directory", "chapters"}, "volume")
        title = _text(spec.get("title"), "volume title")
        if ("chapters" in spec) == ("directory" in spec):
            raise ValueError(f"{title}: choose chapters or directory")
        if "directory" in spec:
            paths = _files(root, local(root, spec["directory"]))
        else:
            if not isinstance(spec["chapters"], list):
                raise ValueError("chapters must be an array of paths")
            paths = [local(root, p) for p in spec["chapters"]]
        if not paths:
            raise ValueError(f"{title}: no chapters")
        for p in paths:
            if p.suffix.lower() != ".md" or not p.is_file() or p in seen:
                raise ValueError(f"Invalid, missing or repeated chapter: {p.name}")
            seen.add(p)
        volumes.append(Volume(title, [parse(p) for p in paths]))
    return Book(root=root, volumes=volumes, metadata=meta, **book, **sampling)


def stats_input(path: Path) -> Book:
    path = path.resolve()
    if path.is_dir() and (path / "book.toml").is_file():
        return load(path / "book.toml")
    if path.suffix.lower() == ".toml":
        return load(path)
    if path.is_dir():
        root, paths = path, _files(path, path)
    elif path.suffix.lower() == ".md":
        root, paths = path.parent, [path]
    else:
        raise ValueError("Expected book.toml, a .md file or a directory")
    if not paths:
        raise ValueError("No Markdown chapters found")
    return Book(root, path.stem, "", [Volume("", [parse(p) for p in paths])])
