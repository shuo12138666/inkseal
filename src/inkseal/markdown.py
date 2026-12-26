"""A small book-oriented Markdown dialect. Text and links share one parse tree."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Run:
    kind: str
    text: str
    target: str = ""
    children: tuple[Run, ...] = ()


@dataclass(frozen=True)
class Block:
    kind: str
    runs: tuple[Run, ...]
    anchor: str = ""

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs)


@dataclass(frozen=True)
class Chapter:
    path: Path
    title: str
    anchor: str
    blocks: list[Block]
    notes: dict[str, Block]
    explicit_title: bool = True

    @property
    def plain(self) -> str:
        parts = [self.title] if self.explicit_title else []
        parts.extend(b.text for b in self.blocks if b.text)
        parts.extend(b.text for b in self.notes.values())
        return "\n\n".join(parts)


INLINE = re.compile(
    r"\\(?P<escape>[\\`*_{}\[\]()#!<>])"
    r"|`(?P<code>[^`\n]+)`"
    r"|\[\^(?P<ref>[\w.-]+)\]"
    r"|(?P<image>!?)\[(?P<label>[^\]\n]+)\]\((?P<url>[^()\n]+)\)"
    r"|\*\*(?P<strong>[^\n]+?)\*\*"
    r"|(?<!\*)\*(?P<em>[^*\n]+)\*"
    r"|(?<!\w)__(?P<bold>[^\n]+?)__(?!\w)"
    r"|(?<!\w)_(?P<italic>[^_\n]+)_(?!\w)"
)
HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)\s*$")
NOTE = re.compile(r"^\[\^([\w.-]+)\]:\s*(.*)$")
LIST = re.compile(r"^([-+*]|\d+\.)\s+(.+)$")
RULE = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")
RESERVED_ID = re.compile(r"^(?:fn-\d+|fn-ref-.*|fn-back-.*)$")


def inline(line: str, depth: int = 0) -> tuple[Run, ...]:
    if depth > 12:
        raise ValueError("Markdown is nested too deeply")
    pos = 0
    runs = []
    for m in INLINE.finditer(line):
        if pos < m.start():
            runs.append(Run("text", line[pos : m.start()]))
        key = m.lastgroup
        if key == "ref":
            runs.append(Run("ref", "", m[key]))
        elif key in ("escape", "code"):
            runs.append(Run("text" if key == "escape" else "code", m[key]))
        elif key == "url" and m["image"]:
            runs.append(Run("image", m["label"], m[key].strip()))
        else:
            tag = {"bold": "strong", "italic": "em", "url": "link"}.get(key, key)
            target = m[key].strip() if key == "url" else ""
            children = inline(m["label"] if key == "url" else m[key], depth + 1)
            if tag == "link" and any(r.kind in ("link", "ref") for r in walk(children)):
                raise ValueError("Nested links are unsupported")
            runs.append(Run(tag, "".join(r.text for r in children), target, children))
        pos = m.end()
    if pos < len(line):
        runs.append(Run("text", line[pos:]))
    return tuple(runs)


def walk(runs):
    for run in runs:
        yield run
        yield from walk(run.children)


def _safe_id(name: str) -> str:
    return f"sec-{name}" if RESERVED_ID.fullmatch(name) else name


def slug(text: str) -> str:
    raw = re.sub(r"\s+", "-", re.sub(r"[^\w\s-]", "", text.lower()).strip()) or "section"
    return _safe_id(raw)


def parse(path: Path) -> Chapter:
    """Leading H1 becomes the chapter title. Notes follow first-use order."""
    lines = path.read_text(encoding="utf-8-sig").strip().splitlines()
    if not lines:
        raise ValueError(f"{path.name}: empty chapter")
    first = HEADING.fullmatch(lines[0])
    explicit = bool(first and first[1] == "#")
    title = path.stem
    if explicit:
        runs = inline(first[2])
        if any(r.kind in ("ref", "link", "image") for r in walk(runs)):
            raise ValueError(f"{path.name}: use a plain chapter title")
        title = "".join(r.text for r in runs)
    top = slug(title)
    anchors = {top}
    blocks, definitions, paragraph = [], {}, []

    def flush():
        if paragraph:
            blocks.append(Block("p", inline(" ".join(paragraph))))
            paragraph.clear()

    i = int(explicit)
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        head, note, item = HEADING.fullmatch(line), NOTE.fullmatch(line), LIST.fullmatch(line)
        if not (
            not line
            or head
            or note
            or item
            or line.startswith((">", "```"))
            or RULE.fullmatch(line)
        ):
            paragraph.append(line)
            continue
        flush()
        if not line:
            continue
        if line.startswith("```"):
            code = []
            while i < len(lines) and lines[i].strip() != "```":
                code.append(lines[i])
                i += 1
            if i == len(lines):
                raise ValueError(f"{path.name}: unclosed code fence")
            i += 1
            blocks.append(Block("pre", (Run("text", "\n".join(code)),)))
        elif note:
            key, text = note.groups()
            if key in definitions:
                raise ValueError(f"{path.name}: duplicate footnote {key}")
            while i < len(lines) and lines[i].startswith(("    ", "\t")):
                text += " " + lines[i].strip()
                i += 1
            runs = inline(text.strip())
            if not text.strip() or any(r.kind == "ref" for r in walk(runs)):
                raise ValueError(f"{path.name}: empty or nested footnote {key}")
            definitions[key] = Block("note", runs)
        elif head:
            runs = inline(head[2])
            stem = slug("".join(r.text for r in runs))
            anchor = stem
            n = 1
            while anchor in anchors:
                anchor = _safe_id(f"{stem}-{n}")
                n += 1
            anchors.add(anchor)
            blocks.append(Block(f"h{max(2, len(head[1]))}", runs, anchor))
        elif item:
            blocks.append(Block("ol" if item[1].endswith(".") else "ul", inline(item[2])))
        elif line.startswith(">"):
            blocks.append(Block("blockquote", inline(line[1:].strip())))
        else:
            blocks.append(Block("hr", ()))
    flush()
    order = dict.fromkeys(r.target for b in blocks for r in walk(b.runs) if r.kind == "ref")
    for key in order.keys() ^ definitions.keys():
        reason = "unused" if key in definitions else "undefined"
        raise ValueError(f"{path.name}: {reason} footnote {key}")
    return Chapter(path, title, top, blocks, {k: definitions[k] for k in order}, explicit)
