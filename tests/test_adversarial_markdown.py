"""Adversarial, edge-case, Unicode/CJK, and cross-platform path tests.

Covers:
1. Malformed & extreme Markdown (nesting, fences, HTML/XML chars, empty/BOM/
   heading-only/HR-only chapters, large single chapter, mixed line endings,
   heading slug & reserved footnote ID collisions).
2. Unicode & CJK edge cases (punctuation, full-width space, NFC vs NFD,
   ZWJ emojis & variation selectors, BOM headers, CJK Ext B-H & U+3007,
   word-count & logical-page boundaries, natural filename sorting with
   non-ASCII Unicode digits).
3. Cross-platform path handling (Windows backslashes, spaces & non-ASCII
   filenames/dirs, directory traversal, percent-encoding, absolute/drive-
   relative paths, NUL bytes, URL schemes).

Strictly deterministic, stdlib + pytest only, portable across Windows & Linux.
"""

from __future__ import annotations

import os
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from inkseal.attest import attest, sample, verify
from inkseal.audit import audit
from inkseal.book import load, local, positive, stats_input
from inkseal.epub import build
from inkseal.format import EPUB, SVG, XHTML, cover_svg
from inkseal.markdown import inline, parse, slug
from inkseal.render import Renderer
from inkseal.stats import COLUMNS, count, page_ranges, report, table, width

TINY_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">'
    '<rect width="8" height="8"/></svg>'
)


def _toml_str(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\x00", "\\u0000")
    return f'"{escaped}"'


def _write_book(
    root: Path,
    chapters: dict[str, str | bytes],
    *,
    title: str = "测试书",
    author: str = "测试作者",
    language: str = "zh-CN",
    filename: str = "book.epub",
    volume_title: str = "第一卷",
    chapter_dir: str = "chapters",
    use_chapters_list: bool = False,
    extra_book_lines: list[str] | None = None,
    metadata: dict[str, str] | None = None,
    toml_bom: bool = False,
    extra_files: dict[str, str | bytes] | None = None,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    ch_root = root / chapter_dir
    ch_root.mkdir(parents=True, exist_ok=True)

    rel_paths: list[str] = []
    for name, body in chapters.items():
        target = ch_root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, bytes):
            target.write_bytes(body)
        else:
            target.write_text(body, encoding="utf-8", newline="\n")
        rel_paths.append(f"{chapter_dir}/{name}")

    if extra_files:
        for rel, body in extra_files.items():
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(body, bytes):
                target.write_bytes(body)
            else:
                target.write_text(body, encoding="utf-8", newline="\n")

    lines = [
        "[book]",
        f"title = {_toml_str(title)}",
        f"author = {_toml_str(author)}",
        f"language = {_toml_str(language)}",
        f"filename = {_toml_str(filename)}",
    ]
    if extra_book_lines:
        lines.extend(extra_book_lines)
    if metadata:
        lines.append("")
        lines.append("[metadata]")
        for k, v in metadata.items():
            lines.append(f"{k} = {_toml_str(v)}")
    lines.extend(["", "[[volumes]]", f"title = {_toml_str(volume_title)}"])
    if use_chapters_list:
        arr = ", ".join(_toml_str(p) for p in rel_paths)
        lines.append(f"chapters = [{arr}]")
    else:
        lines.append(f"directory = {_toml_str(chapter_dir)}")

    cfg_path = root / "book.toml"
    raw_toml = ("\n".join(lines) + "\n").encode("utf-8")
    if toml_bom:
        raw_toml = b"\xef\xbb\xbf" + raw_toml
    cfg_path.write_bytes(raw_toml)
    return cfg_path


def _assert_xml_well_formed_and_unique_ids(epub_path: Path) -> None:
    with zipfile.ZipFile(epub_path) as z:
        for name in z.namelist():
            if not name.lower().endswith((".xhtml", ".svg", ".opf", ".ncx", ".xml")):
                continue
            raw = z.read(name)
            root = ET.fromstring(raw)
            seen_ids: set[str] = set()
            for elem in root.iter():
                elem_id = elem.get("id")
                if elem_id is not None:
                    assert elem_id not in seen_ids, f"{name}: duplicate id {elem_id!r}"
                    seen_ids.add(elem_id)


# =============================================================================
# 1. Malformed & Extreme Markdown
# =============================================================================


def test_deeply_nested_lists_quotes_and_inline_emphasis(tmp_path: Path):
    nested_ul = "\n".join("  " * i + f"- level-{i}" for i in range(60))
    nested_ol = "\n".join("  " * i + f"{i + 1}. step-{i}" for i in range(60))
    deep_quote = "> " * 60 + "deeply quoted text"
    max_inline = "[**strong __bold *em _italic_ em* bold__ strong**](https://example.com/nested)"
    repeated_stars = "**" * 80 + "core" + "**" * 80
    alternating_markers = "*_" * 60 + "middle" + "_*" * 60
    unclosed_emphasis = "** " * 250 + "unclosed"
    unclosed_brackets = "[" * 400 + "still-text"

    md = "\n\n".join(
        [
            "# Deep Nesting",
            nested_ul,
            nested_ol,
            deep_quote,
            max_inline,
            repeated_stars,
            alternating_markers,
            unclosed_emphasis,
            unclosed_brackets,
        ]
    )
    cfg = _write_book(tmp_path / "deep", {"01.md": md}, language="en")

    t0 = time.perf_counter()
    book = load(cfg)
    epub = build(book)
    elapsed = time.perf_counter() - t0

    assert elapsed < 5.0, f"Deep nesting took too long: {elapsed:.2f}s"
    assert audit(epub).ok
    _assert_xml_well_formed_and_unique_ids(epub)

    with zipfile.ZipFile(epub) as z:
        ch_root = ET.fromstring(z.read("EPUB/ch0001.xhtml"))
    text_blob = "".join(ch_root.itertext())
    assert "deeply quoted text" in text_blob
    assert "level-59" in text_blob
    assert "step-59" in text_blob
    assert ch_root.find(f".//{{{XHTML}}}a/{{{XHTML}}}strong/{{{XHTML}}}strong/{{{XHTML}}}em/{{{XHTML}}}em") is not None


def test_inline_recursion_depth_guard():
    # depth == 12 is the maximum allowed; depth == 13 must raise ValueError.
    runs = inline("plain", depth=12)
    assert len(runs) == 1 and runs[0].text == "plain"
    with pytest.raises(ValueError, match="nested too deeply"):
        inline("plain", depth=13)


def test_inline_escapes_and_code_span_isolation(tmp_path: Path):
    md = (
        "# Escapes\n\n"
        r"Escaped: \*not em\* \_not italic\_ \`not code\` \[not link\](bad) \\slash \<tag\> \#hash \!bang."
        "\n\n"
        "Code span isolation: `**bold** _em_ [^missing] [bad](missing.md) <script>`.\n"
    )
    cfg = _write_book(tmp_path / "esc", {"01.md": md}, language="en")
    book = load(cfg)
    epub = build(book)
    assert audit(epub).ok
    plain = book.volumes[0].chapters[0].plain
    assert "*not em*" in plain
    assert "`not code`" in plain
    assert "<tag>" in plain
    assert "[^missing]" in plain


@pytest.mark.parametrize(
    "md",
    [
        "# Title with [link](https://example.com)\n\nBody.",
        "# Title with ![img](art.svg)\n\nBody.",
        "# Title with note[^1]\n\n[^1]: note",
        "# Title\n\nBody[^1].\n\n[^1]:   ",
        "# Title\n\nBody[^1].\n\n[^1]: nested [^2]\n[^2]: inner",
        "# Title\n\nBody[^1].\n\n[^1]: first\n[^1]: second",
        "# Title\n\nBody.\n\n[^unused]: orphan",
        "# Title\n\nBody[^missing].",
    ],
)
def test_rejected_malformed_markdown_constructs(tmp_path: Path, md: str):
    p = tmp_path / "bad.md"
    p.write_text(md, encoding="utf-8")
    with pytest.raises(ValueError):
        parse(p)


@pytest.mark.parametrize(
    "md",
    [
        "# Title\n\n```\nunclosed body",
        "# Title\n\n```python\ndef f():\n    return 1",
        "# Title\n\nParagraph.\n\n```",
        "# Title\n\n```\ninside\n````",
        "# Title\n\n```\ninside\n```not-a-closer",
    ],
)
def test_unclosed_and_mismatched_code_fences_rejected(tmp_path: Path, md: str):
    p = tmp_path / "fence.md"
    p.write_text(md, encoding="utf-8")
    with pytest.raises(ValueError, match="unclosed code fence"):
        parse(p)


def test_closed_empty_and_literal_code_fences(tmp_path: Path):
    md = (
        "# Code Fences\n\n"
        "```\n```\n\n"
        "```xml\n"
        '<!ENTITY xxe "safe-literal">\n'
        "<!-- comment -->\n"
        "<tag attr=\"1\">&amp; 'single'</tag>\n"
        "```\n"
    )
    cfg = _write_book(tmp_path / "fences", {"01.md": md}, language="en")
    epub = build(load(cfg))
    assert audit(epub).ok
    _assert_xml_well_formed_and_unique_ids(epub)
    with zipfile.ZipFile(epub) as z:
        raw = z.read("EPUB/ch0001.xhtml")
        assert b"<!ENTITY" not in raw
        assert b"&lt;!ENTITY" in raw


def test_raw_html_and_xml_special_characters(tmp_path: Path):
    special = '& < > " \' <!-- comment --> <!ENTITY x "y"> <script>alert(1)</script> ]]>'
    md = (
        f"# Chapter {special}\n\n"
        f"## Sub {special}\n\n"
        f"Prose {special} and `code {special}`[^s].\n\n"
        f"- List {special}\n\n"
        f"> Quote {special}\n\n"
        f"![Alt {special}](../art.svg)\n\n"
        f"[Link {special}](https://example.com/p?a=1&b=2)\n\n"
        f"```html\n{special}\n```\n\n"
        f"[^s]: Footnote {special}\n"
    )
    cfg = _write_book(
        tmp_path / "xmlchars",
        {"01.md": md},
        title=f"Title {special}",
        author=f"Author {special}",
        language="en",
        volume_title=f"Vol {special}",
        extra_book_lines=[
            f"copyright = {_toml_str('© ' + special)}",
            f"registration = {_toml_str('REG-' + special)}",
        ],
        metadata={"publisher": f"Pub {special}", "note": f"Meta {special}"},
        extra_files={"art.svg": TINY_SVG},
    )
    book = load(cfg)
    epub = build(book)
    res = audit(epub)
    assert res.ok, res.summary()
    _assert_xml_well_formed_and_unique_ids(epub)

    with zipfile.ZipFile(epub) as z:
        for name in z.namelist():
            if name.lower().endswith((".xhtml", ".svg", ".opf", ".ncx", ".xml")):
                raw = z.read(name)
                assert b"<!ENTITY" not in raw.upper(), f"Unescaped <!ENTITY in {name}"
                assert b"<script>" not in raw.lower(), f"Unescaped <script> in {name}"
        ch_root = ET.fromstring(z.read("EPUB/ch0001.xhtml"))
        assert ch_root.find(f".//{{{XHTML}}}script") is None
        ch_text = "".join(ch_root.itertext())
        assert "<!-- comment -->" in ch_text
        assert '<!ENTITY x "y">' in ch_text
        assert "<script>alert(1)</script>" in ch_text


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"   \t\r\n  \n",
        b"\xef\xbb\xbf",
        b"\xef\xbb\xbf  \r\n\t ",
        "\u3000\u3000\n\u3000".encode("utf-8"),
        b"\xef\xbb\xbf" + "\u3000 \t\n\u3000".encode("utf-8"),
    ],
)
def test_empty_whitespace_bom_and_fullwidth_space_only_chapters_rejected(tmp_path: Path, raw: bytes):
    p = tmp_path / "empty.md"
    p.write_bytes(raw)
    with pytest.raises(ValueError, match="empty chapter"):
        parse(p)


@pytest.mark.parametrize(
    "md,expected_title,expected_explicit,expected_plain",
    [
        ("# 唯标题", "唯标题", True, "唯标题"),
        ("# H1\n\n## H2\n\n### H3", "H1", True, "H1\n\nH2\n\nH3"),
        ("## Sub Only", "01", False, "Sub Only"),
    ],
)
def test_heading_only_chapters(
    tmp_path: Path,
    md: str,
    expected_title: str,
    expected_explicit: bool,
    expected_plain: str,
):
    cfg = _write_book(tmp_path / "head_only", {"01.md": md})
    book = load(cfg)
    ch = book.volumes[0].chapters[0]
    assert ch.title == expected_title
    assert ch.explicit_title is expected_explicit
    assert ch.plain == expected_plain
    epub = build(book)
    assert audit(epub).ok
    _assert_xml_well_formed_and_unique_ids(epub)


@pytest.mark.parametrize("md", ["---", "***", "___", "-----\n\n***\n\n___"])
def test_horizontal_rule_only_chapters(tmp_path: Path, md: str):
    cfg = _write_book(tmp_path / "hr_only", {"01.md": md})
    book = load(cfg)
    ch = book.volumes[0].chapters[0]
    assert ch.explicit_title is False
    assert ch.title == "01"
    assert ch.plain == ""
    assert all(b.kind == "hr" for b in ch.blocks)
    assert count(ch.plain) == dict.fromkeys(COLUMNS, 0)
    assert page_ranges(ch.plain, 500) == [(0, 0)]
    epub = build(book)
    assert audit(epub).ok
    with zipfile.ZipFile(epub) as z:
        ch_root = ET.fromstring(z.read("EPUB/ch0001.xhtml"))
        assert ch_root.find(f".//{{{XHTML}}}hr") is not None


def test_large_single_chapter_bounded_time_and_valid_epub(tmp_path: Path):
    paragraphs = [
        f"第{i}段：潮汐拍岸，灯塔微明，Coastal signal {i} recorded at 12.{i:02d}。"
        f"包含**强调**、*斜体*、`code_{i}` 与普通文本，用来测试长章节处理性能。"
        for i in range(1, 601)
    ]
    md = (
        "# 长章压力测试\n\n"
        "## 引子\n\n"
        "开篇注记[^big]。\n\n"
        + "\n\n".join(paragraphs)
        + "\n\n[^big]: 这是一条位于六百段之后的尾注。\n"
    )
    assert len(md) > 55_000

    cfg = _write_book(tmp_path / "large", {"01.md": md})
    t0 = time.perf_counter()
    book = load(cfg)
    rep = report(book)
    epub = build(book)
    res = audit(epub, punctuation=True)
    excerpt = sample(book.plain, 500, 5)
    elapsed = time.perf_counter() - t0

    assert elapsed < 5.0, f"Large chapter pipeline too slow: {elapsed:.2f}s"
    assert res.ok, res.summary()
    assert len(book.plain) > 50_000
    assert rep["total"] == count(book.plain)
    assert "省略" in excerpt
    assert "Page 1]" in excerpt
    _assert_xml_well_formed_and_unique_ids(epub)


def test_mixed_line_endings_identical_canonical_text_and_digest(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1704067200")
    lines = [
        "# 潮汐日记",
        "",
        "## 早潮",
        "",
        "第一行文字，",
        "紧接第二行[^n1]。",
        "",
        "- 列表甲",
        "- 列表乙",
        "",
        "> 引文一",
        "",
        "---",
        "",
        "```python",
        "x = 1",
        "y = 2",
        "```",
        "",
        "[^n1]: 第一行注释",
        "    续行注释。",
    ]

    lf_md = ("\n".join(lines) + "\n").encode("utf-8")
    crlf_md = ("\r\n".join(lines) + "\r\n").encode("utf-8")
    cr_md = ("\r".join(lines) + "\r").encode("utf-8")
    seps = ["\r\n", "\n", "\r"]
    mixed_md = (
        "".join(line + seps[i % 3] for i, line in enumerate(lines))
    ).encode("utf-8")
    bom_crlf_md = b"\xef\xbb\xbf" + crlf_md

    variants = {
        "lf": (lf_md, False),
        "crlf": (crlf_md, False),
        "cr": (cr_md, False),
        "mixed": (mixed_md, False),
        "bom_crlf": (bom_crlf_md, True),
    }

    results = {}
    for name, (raw, bom) in variants.items():
        cfg = _write_book(tmp_path / name, {"01.md": raw}, toml_bom=bom)
        if name == "crlf":
            cfg.write_bytes(cfg.read_bytes().replace(b"\n", b"\r\n"))
        bk = load(cfg)
        ep = build(bk)
        assert audit(ep).ok
        results[name] = (bk.plain, bk.digest, report(bk), ep.read_bytes())

    base_plain, base_digest, base_report, base_epub = results["lf"]
    assert "\r" not in base_plain
    assert "\ufeff" not in base_plain
    for name, (plain, digest, rep, epub_bytes) in results.items():
        assert plain == base_plain, f"{name}: canonical plain text diverged"
        assert digest == base_digest, f"{name}: manuscript_sha256 diverged"
        assert rep == base_report, f"{name}: stats report diverged"
        assert epub_bytes == base_epub, f"{name}: reproducible EPUB bytes diverged"


def test_heading_slug_collisions_non_reserved(tmp_path: Path):
    md = (
        "# Section\n\n"
        "## Section\n\n"
        "## !!!\n\n"
        "## ???\n\n"
        "## Foo 1\n\n"
        "## Foo\n\n"
        "## Foo\n\n"
        "## 潮声\n\n"
        "## 潮声\n\n"
        "Jump to [second foo](#foo-2) and [second wave](#潮声-1).\n"
    )
    cfg = _write_book(tmp_path / "slugs", {"01.md": md}, language="en")
    book = load(cfg)
    ch = book.volumes[0].chapters[0]
    anchors = [ch.anchor] + [b.anchor for b in ch.blocks if b.anchor]
    assert len(anchors) == len(set(anchors)), f"Duplicate anchors: {anchors}"
    assert anchors == [
        "section",
        "section-1",
        "section-2",
        "section-3",
        "foo-1",
        "foo",
        "foo-2",
        "潮声",
        "潮声-1",
    ]
    epub = build(book)
    assert audit(epub).ok
    _assert_xml_well_formed_and_unique_ids(epub)


# --- Genuine Bug #1: Heading IDs colliding with reserved footnote IDs ---
# In src/inkseal/markdown.py + render.py + audit.py:
# Heading anchors do not avoid reserved footnote IDs (`fn-<n>`, `fn-ref-*`,
# `fn-back-*`), both directly via `slug()` and via the deduplication loop
# (`# fn` + `## fn` -> `fn-1`). Without footnotes, audit.py misclassifies
# headings with those IDs as unreferenced notes or invalid footnote links.
# With footnotes, rendered XHTML contains duplicate XML `id` attributes.


@pytest.mark.parametrize(
    "case_id,filename,md",
    [
        ("h1-fn-1", "01.md", "# fn-1\n\nBody text."),
        ("h2-fn-1", "01.md", "# Title\n\n## fn-1\n\nBody text."),
        ("h2-fn-ref-1", "01.md", "# Title\n\n## fn-ref-1\n\nBody text."),
        ("h2-fn-back-1", "01.md", "# Title\n\n## fn-back-1\n\nBody text."),
        ("dedup-fn-to-fn-1", "01.md", "# fn\n\n## fn\n\nBody text."),
        ("dedup-fn-ref-to-fn-ref-1", "01.md", "# fn-ref\n\n## fn-ref\n\nBody text."),
        ("dedup-fn-back-to-fn-back-1", "01.md", "# fn-back\n\n## fn-back\n\nBody text."),
        ("stem-fn-1-no-h1", "fn-1.md", "Plain paragraph without explicit H1."),
    ],
)
def test_heading_collision_reserved_footnote_ids_without_footnotes(
    tmp_path: Path, case_id: str, filename: str, md: str
):
    cfg = _write_book(tmp_path / case_id, {filename: md}, language="en")
    book = load(cfg)
    epub = build(book)
    res = audit(epub)
    assert res.ok, res.summary()
    _assert_xml_well_formed_and_unique_ids(epub)


@pytest.mark.parametrize(
    "case_id,md",
    [
        ("h1-fn-1-with-note", "# fn-1\n\nBody[^a].\n\n[^a]: First note."),
        ("h2-fn-1-with-note", "# Title\n\n## fn-1\n\nBody[^a].\n\n[^a]: First note."),
        ("h2-fn-ref-1-1-with-note", "# Title\n\n## fn-ref-1-1\n\nBody[^a].\n\n[^a]: First note."),
        ("h2-fn-back-1-1-with-note", "# Title\n\n## fn-back-1-1\n\nBody[^a].\n\n[^a]: First note."),
        ("dedup-fn-with-note", "# fn\n\n## fn\n\nBody[^a].\n\n[^a]: First note."),
    ],
)
def test_heading_collision_reserved_footnote_ids_with_footnotes(
    tmp_path: Path, case_id: str, md: str
):
    cfg = _write_book(tmp_path / case_id, {"01.md": md}, language="en")
    book = load(cfg)
    epub = build(book)
    res = audit(epub)
    assert res.ok, res.summary()
    _assert_xml_well_formed_and_unique_ids(epub)
    with zipfile.ZipFile(epub) as z:
        ch_root = ET.fromstring(z.read("EPUB/ch0001.xhtml"))
    footnotes = [e for e in ch_root.iter() if e.get(f"{{{EPUB}}}type") == "footnote"]
    assert len(footnotes) == 1


def test_internal_fragment_link_to_reserved_name_heading(tmp_path: Path):
    md = "# Title\n\n## fn-1\n\nSee [section](#fn-1).\n"
    cfg = _write_book(tmp_path / "link_fn1", {"01.md": md}, language="en")
    epub = build(load(cfg))
    res = audit(epub)
    assert res.ok, res.summary()
    _assert_xml_well_formed_and_unique_ids(epub)


# =============================================================================
# 2. Unicode & CJK Edge Cases
# =============================================================================


def test_cjk_punctuation_and_fullwidth_spaces(tmp_path: Path):
    punct = "，。！？、；：“”‘’《》（）【】—…·"
    counts = count(punct)
    assert counts["punctuation"] == len(punct)
    assert counts["han"] == 0
    assert counts["other"] == 0
    assert counts["effective"] == 0
    assert counts["non_space"] == len(punct)

    assert count("\u3000\u3000\u3000") == dict.fromkeys(COLUMNS, 0)
    mixed = count("\u3000甲\u3000乙，\u3000")
    assert mixed == {
        "han": 2,
        "english": 0,
        "numbers": 0,
        "punctuation": 1,
        "other": 0,
        "effective": 2,
        "non_space": 3,
    }

    md = "# 标点与全角空格\n\n\u3000\u3000“潮汐”（第一回）载于《海志》——风平浪静。\n"
    cfg = _write_book(tmp_path / "cjk_punct", {"01.md": md})
    book = load(cfg)
    assert not book.volumes[0].chapters[0].blocks[0].text.startswith("\u3000")
    epub = build(book, punctuation=True)
    assert audit(epub, punctuation=True).ok


def test_combining_marks_nfc_vs_nfd(tmp_path: Path):
    nfc = "caf\u00e9"  # é (U+00E9)
    nfd = "cafe\u0301"  # e + COMBINING ACUTE ACCENT (U+0301)

    # count() operates on exact codepoints (no implicit normalization)
    # because manuscript_sha256 hashes canonical UTF-8 bytes verbatim.
    assert count("\u00e9") == {
        "han": 0,
        "english": 0,
        "numbers": 0,
        "punctuation": 0,
        "other": 1,
        "effective": 0,
        "non_space": 1,
    }
    assert count("e\u0301") == {
        "han": 0,
        "english": 1,
        "numbers": 0,
        "punctuation": 0,
        "other": 1,
        "effective": 1,
        "non_space": 2,
    }
    assert width(nfc) == width(nfd) == 4
    assert width("a\u0301\u0327\u0308") == 1

    # page_ranges keeps combining mark attached to its preceding base letter.
    pair = "e\u0301a"
    pages = [pair[a:b] for a, b in page_ranges(pair, 1)]
    assert pages == ["e\u0301", "a"]

    cfg_nfc = _write_book(tmp_path / "nfc", {"01.md": f"# {nfc}\n\n{nfc}."}, language="en")
    cfg_nfd = _write_book(tmp_path / "nfd", {"01.md": f"# {nfd}\n\n{nfd}."}, language="en")
    bk_nfc, bk_nfd = load(cfg_nfc), load(cfg_nfd)
    assert bk_nfc.plain != bk_nfd.plain
    assert bk_nfc.digest != bk_nfd.digest
    assert audit(build(bk_nfc)).ok
    assert audit(build(bk_nfd)).ok


def test_zwj_emojis_and_variation_selectors(tmp_path: Path):
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467\u200d\U0001f466"  # 👨‍👩‍👧‍👦
    technologist = "\U0001f469\u200d\U0001f4bb"  # 👩‍💻
    sun = "\u2600\ufe0f"  # ☀️
    heart = "\u2764\ufe0f"  # ❤️
    keycap = "1\ufe0f\u20e3"  # 1️⃣

    for seq in (family, technologist, sun, heart):
        c = count(seq)
        assert c["effective"] == 0
        assert c["other"] == len(seq)
        assert c["non_space"] == len(seq)
        assert width(seq) > 0

    kc = count(keycap)
    assert kc["numbers"] == 1 and kc["other"] == 2 and kc["non_space"] == 3

    md = (
        f"# 表情 {family} {technologist}\n\n"
        f"正文包含 {family}、{technologist}、{sun}、{heart} 与 {keycap}[^em]。\n\n"
        f"[^em]: 注释里的 {family} 与 {sun}。\n"
    )
    cfg = _write_book(
        tmp_path / "emoji",
        {"01.md": md},
        title=f"书名 {family} {sun}",
        author=f"作者 {technologist}",
        volume_title=f"卷一 {heart}",
    )
    book = load(cfg)
    data = report(book)
    rendered_table = table(data)
    assert len({width(line) for line in rendered_table.splitlines()}) == 1

    epub = build(book)
    assert audit(epub).ok
    _assert_xml_well_formed_and_unique_ids(epub)
    att = attest(book)
    assert verify(att).ok


def test_utf8_bom_in_markdown_toml_and_css(tmp_path: Path):
    md_text = "# 带字节序标记\n\n正文内容，一切正常。\n"
    css_text = "p { letter-spacing: 0.02em; }\n"

    cfg_clean = _write_book(
        tmp_path / "clean",
        {"01.md": md_text},
        extra_book_lines=['css = "extra.css"'],
        extra_files={"extra.css": css_text},
    )
    cfg_bom = _write_book(
        tmp_path / "bom",
        {"01.md": b"\xef\xbb\xbf" + md_text.encode("utf-8")},
        extra_book_lines=['css = "extra.css"'],
        extra_files={"extra.css": b"\xef\xbb\xbf" + css_text.encode("utf-8")},
        toml_bom=True,
    )
    bk_clean, bk_bom = load(cfg_clean), load(cfg_bom)
    assert bk_bom.plain == bk_clean.plain
    assert "\ufeff" not in bk_bom.plain
    assert bk_bom.digest == bk_clean.digest

    epub_bom = build(bk_bom)
    assert audit(epub_bom).ok
    with zipfile.ZipFile(epub_bom) as z:
        style = z.read("EPUB/style.css").decode("utf-8")
        assert "\ufeff" not in style
        assert "letter-spacing: 0.02em" in style

    # BOM-only CSS file is empty after decoding and must still build cleanly.
    cfg_empty_css = _write_book(
        tmp_path / "bom_css",
        {"01.md": md_text},
        extra_book_lines=['css = "empty.css"'],
        extra_files={"empty.css": b"\xef\xbb\xbf"},
    )
    assert audit(build(load(cfg_empty_css))).ok


def test_cjk_extension_b_to_h_and_ideographic_zero(tmp_path: Path):
    # U+3007, Ext A, Basic, Compat, Ext B, C, D, E, F, Compat Supp, Ext G, Ext H.
    chars = (
        "\u3007"
        "\u3400"
        "\u4e00"
        "\uf900"
        "\U00020000"
        "\U0002a700"
        "\U0002b740"
        "\U0002b820"
        "\U0002ceb0"
        "\U0002f800"
        "\U00030000"
        "\U00031350"
    )
    assert len(chars) == 12
    for ch in chars:
        assert count(ch) == {
            "han": 1,
            "english": 0,
            "numbers": 0,
            "punctuation": 0,
            "other": 0,
            "effective": 1,
            "non_space": 1,
        }, f"Failed for U+{ord(ch):04X}"
        assert width(ch) == 2

    assert count(chars)["han"] == 12
    assert [chars[a:b] for a, b in page_ranges(chars, 4)] == [
        chars[0:4],
        chars[4:8],
        chars[8:12],
    ]

    cfg = _write_book(
        tmp_path / "cjk_ext",
        {"01.md": f"# 生僻字 {chars}\n\n正文：{chars}。\n"},
        title=f"字库 {chars[:4]}",
    )
    book = load(cfg)
    data = report(book)
    assert data["total"] == count(book.plain)
    assert len({width(line) for line in table(data).splitlines()}) == 1
    epub = build(book)
    assert audit(epub).ok
    with zipfile.ZipFile(epub) as z:
        assert chars.encode("utf-8") in z.read("EPUB/ch0001.xhtml")


def test_word_count_report_table_width_and_cover_svg_boundaries(tmp_path: Path):
    # Contractions, hyphens, edge punctuation, numbers, Unicode digits vs superscript.
    c = count("don't it’s well-known 'quoted' -dash- 3.14 1,000.5 3. ５ ²")
    assert c["english"] == 5  # don't, it's, well-known, quoted, dash
    assert c["numbers"] == 4  # 3.14, 1,000.5, 3, ５
    assert c["punctuation"] == 5  # ', ', -, -, .
    assert c["other"] == 1  # ² (category No, not \d)
    assert c["effective"] == 9

    # Single-file stats_input produces no volume title/subtotal rows, uniform width.
    single = tmp_path / "solo.md"
    single.write_text("# 独章\n\nAlpha 123 汉字。\n", encoding="utf-8")
    solo_data = report(stats_input(single))
    solo_table = table(solo_data)
    assert "卷计" not in solo_table
    assert len({width(line) for line in solo_table.splitlines()}) == 1

    # cover_svg with long mixed full/half-width text and XML chars remains well-formed SVG.
    svg_text = cover_svg("潮汐邮局 & Coastal Postcard <2026> " + "海" * 24, 'A & B "Author"')
    svg_root = ET.fromstring(svg_text)
    assert svg_root.tag == f"{{{SVG}}}svg"
    assert svg_root.findtext(f"{{{SVG}}}title") == "潮汐邮局 & Coastal Postcard <2026> " + "海" * 24


def test_logical_page_ranges_and_sample_boundaries():
    # Zero-effective-unit inputs always yield a single full span.
    for text in ("", "   \n\t", "！？\u3000🌙"):
        assert page_ranges(text, 5) == [(0, len(text))]

    # Exact multiples and +1 transitions.
    for n_units, expected_pages in [(1, 1), (2, 1), (3, 2), (4, 2), (5, 3), (6, 3)]:
        s = "甲" * n_units
        spans = page_ranges(s, 2)
        assert len(spans) == expected_pages
        assert "".join(s[a:b] for a, b in spans) == s

    # Never split inside hyphenated/apostrophe English words or numbers;
    # pull back over nested opening quotes/brackets (Ps/Pi).
    text = "don't 1,234.56（《“潮汐”》）re-enter"
    pages = [text[a:b] for a, b in page_ranges(text, 2)]
    assert "".join(pages) == text
    assert pages == ["don't 1,234.56", "（《“潮汐”》）", "re-enter"]

    # sample() exact boundary: n == 2*pages - 1, 2*pages (full), 2*pages + 1 (omits 1 page).
    for n_pages in (3, 4):
        src = "甲" * n_pages
        out = sample(src, 1, 2)
        assert "完整保留" in out
        assert "省略" not in out
        assert out.count("甲") == n_pages

    five_pages = "甲乙丙丁戊"
    out5 = sample(five_pages, 1, 2)
    assert "省略 1 页" in out5
    assert "甲" in out5 and "乙" in out5 and "丁" in out5 and "戊" in out5
    assert "丙" not in out5
    assert "[第 1 页 / Page 1]" in out5 and "[第 2 页 / Page 2]" in out5
    assert "[第 4 页 / Page 4]" in out5 and "[第 5 页 / Page 5]" in out5
    assert "[第 3 页 / Page 3]" not in out5

    for bad in (0, -1, True, False, 1.5, "5"):
        with pytest.raises(ValueError):
            positive(bad)
        with pytest.raises(ValueError):
            page_ranges("甲", bad)
        with pytest.raises(ValueError):
            sample("甲", 1, bad)


def test_natural_sort_ascii_digits(tmp_path: Path):
    names = ["100.md", "2.md", "10.md", "1.md", "02-a.md"]
    cfg = _write_book(
        tmp_path / "ascii_sort",
        {name: f"# {name}\n\nBody." for name in names},
    )
    loaded = [c.path.name for c in load(cfg).volumes[0].chapters]
    # '-' (0x2D) sorts before '.' (0x2E) when the numeric prefix ties at 2.
    assert loaded == ["1.md", "02-a.md", "2.md", "10.md", "100.md"]


# --- Genuine Bug #2: Natural filename sort crashes on non-ASCII Unicode digits ---
# In src/inkseal/book.py:_files(), `re.split(r"([0-9]+)", p.name)` splits only on
# ASCII digits, while the key comprehension checks `x.isdigit()`, which is True
# for non-ASCII Unicode digits (e.g. full-width `５`, Arabic-Indic `٥`, superscript
# `²`). This produces:
#   - `TypeError: '<' not supported between instances of 'int' and 'str'` when
#     comparing `５1.md` or `٥1.md` (`[5, 1, '.md']`) against `01.md` (`['', 1, '.md']`).
#   - `ValueError: invalid literal for int() with base 10: '²'` on `²1.md`.


@pytest.mark.parametrize(
    "case_id,filenames",
    [
        ("fullwidth-digit-mixed", ["01.md", "５1.md", "2.md"]),
        ("superscript-digit-mixed", ["01.md", "²1.md", "2.md"]),
        ("superscript-digit-solo", ["²1.md"]),
        ("arabic-indic-digit-mixed", ["01.md", "٥1.md", "2.md"]),
    ],
)
def test_natural_sort_non_ascii_digits(tmp_path: Path, case_id: str, filenames: list[str]):
    cfg = _write_book(
        tmp_path / case_id,
        {name: f"# Chapter {i}\n\nBody." for i, name in enumerate(filenames, 1)},
        language="en",
    )
    book = load(cfg)
    loaded_names = [c.path.name for c in book.volumes[0].chapters]
    assert set(loaded_names) == set(filenames)
    assert len(loaded_names) == len(filenames)
    # stats_input on the raw chapter directory uses the same _files() sorter.
    dir_book = stats_input(cfg.parent / "chapters")
    assert [c.path.name for c in dir_book.volumes[0].chapters] == loaded_names


# =============================================================================
# 3. Cross-Platform Path Handling & Security
# =============================================================================


def test_windows_backslashes_in_toml_links_and_local(tmp_path: Path):
    root = (tmp_path / "bs_book").resolve()
    (root / "assets").mkdir(parents=True)
    (root / "styles").mkdir(parents=True)
    (root / "vols" / "v1").mkdir(parents=True)
    (root / "assets" / "cover.svg").write_text(TINY_SVG, encoding="utf-8")
    (root / "assets" / "pic.svg").write_text(TINY_SVG, encoding="utf-8")
    (root / "styles" / "theme.css").write_text("p { margin: 1em; }\n", encoding="utf-8")
    (root / "vols" / "v1" / "01.md").write_text(
        "# One\n\nSee [Two](02.md) and ![Pic](..\\..\\assets\\pic.svg).\n",
        encoding="utf-8",
    )
    (root / "vols" / "v1" / "02.md").write_text("# Two\n\nDone.\n", encoding="utf-8")

    toml_with_bs = (
        '[book]\n'
        'title = "Backslash Test"\n'
        'author = "Author"\n'
        'language = "en"\n'
        'cover = "assets\\\\cover.svg"\n'
        'css = "styles\\\\theme.css"\n'
        '\n'
        '[[volumes]]\n'
        'title = "V1"\n'
        'directory = "vols\\\\v1"\n'
    )
    cfg = root / "book.toml"
    cfg.write_text(toml_with_bs, encoding="utf-8")

    if os.name == "nt":
        assert local(root, "assets\\cover.svg") == (root / "assets" / "cover.svg").resolve()
        book = load(cfg)
        epub = build(book)
        assert audit(epub).ok
        with zipfile.ZipFile(epub) as z:
            assert all("\\" not in member for member in z.namelist())
    else:
        # On POSIX, backslash is a literal filename character, not a path separator;
        # local() keeps it inside root and load() rejects the non-existent paths.
        resolved = local(root, "assets\\cover.svg")
        assert resolved.is_relative_to(root)
        with pytest.raises(ValueError):
            load(cfg)

    # Output EPUB filename with a backslash is ALWAYS rejected on every platform.
    bad_fn = _write_book(tmp_path / "bad_fn", {"01.md": "# A\n\nB."}, filename="sub\\book.epub")
    with pytest.raises(ValueError, match="filename"):
        load(bad_fn)


def test_spaces_and_non_ascii_in_dirs_filenames_and_output(tmp_path: Path):
    book_root = tmp_path / "书稿 目录" / "潮汐 café 2026"
    cfg = _write_book(
        book_root,
        {
            "01 第一章 潮汐.md": (
                "# 第一章 潮汐\n\n"
                "去往[第二章字面空格](02 第二章 café.md)与"
                "[第二章编码](02%20%E7%AC%AC%E4%BA%8C%E7%AB%A0%20caf%C3%A9.md)。\n\n"
                "![插图](../图片 资源/插图 01.svg)\n"
            ),
            "02 第二章 café.md": "# 第二章 café\n\n回信已至。\n",
        },
        title="潮汐 邮局 café",
        author="林 岚",
        filename="潮汐 邮局 2026.epub",
        volume_title="第一卷 岸边",
        chapter_dir="章节 目录",
        extra_book_lines=[
            'cover = "图片 资源/封面 图片.svg"',
            'css = "样式 目录/额外 样式.css"',
        ],
        extra_files={
            "图片 资源/封面 图片.svg": TINY_SVG,
            "图片 资源/插图 01.svg": TINY_SVG,
            "样式 目录/额外 样式.css": "body { font-family: serif; }\n",
        },
    )
    book = load(cfg)
    assert book.output.name == "潮汐 邮局 2026.epub"
    epub = build(book)
    assert epub.is_file()
    assert audit(epub, punctuation=True).ok
    assert report(stats_input(book_root))["total"] == count(book.plain)
    att = attest(book)
    assert verify(att).ok


def test_directory_traversal_dotdot_and_backslash_variants(tmp_path: Path):
    outside_md = tmp_path / "secret.md"
    outside_md.write_text("# Secret\n\nDo not leak.", encoding="utf-8")
    outside_svg = tmp_path / "secret.svg"
    outside_svg.write_text(TINY_SVG, encoding="utf-8")

    root = (tmp_path / "proj").resolve()
    root.mkdir()

    # POSIX ../ traversal is rejected on every OS.
    for rel in ("../secret.md", "sub/../../secret.md", "a/b/../../../secret.md"):
        with pytest.raises(ValueError, match="leaves book directory"):
            local(root, rel)

    # Backslash traversal: on Windows resolves outside root -> ValueError;
    # on Linux stays strictly inside root as a literal filename and fails file lookup.
    for rel in ("..\\secret.md", "sub\\..\\..\\secret.md"):
        if os.name == "nt":
            with pytest.raises(ValueError, match="leaves book directory"):
                local(root, rel)
        else:
            assert local(root, rel).is_relative_to(root)

    # book.toml traversal settings must fail load() on all platforms.
    for idx, extra in enumerate(
        (
            ['cover = "../secret.svg"'],
            ['css = "../secret.md"'],
            ['cover = "..\\\\secret.svg"'],
        )
    ):
        cfg = _write_book(
            tmp_path / f"toml_trav_{idx}",
            {"01.md": "# A\n\nB."},
            extra_book_lines=extra,
        )
        with pytest.raises(ValueError):
            load(cfg)

    for idx, bad_fn in enumerate(("../evil.epub", "..\\evil.epub")):
        cfg = _write_book(
            tmp_path / f"fn_{idx}",
            {"01.md": "# A\n\nB."},
            filename=bad_fn,
        )
        with pytest.raises(ValueError):
            load(cfg)

    # Markdown links/images attempting ../ or ..\ escape must fail rendering/build.
    for idx, target in enumerate(
        (
            "[x](../../secret.md)",
            "![x](../../secret.svg)",
            "[x](..\\..\\secret.md)",
            "![x](..\\..\\secret.svg)",
        )
    ):
        cfg = _write_book(
            tmp_path / f"md_trav_{idx}",
            {"01.md": f"# A\n\n{target}\n"},
            language="en",
        )
        with pytest.raises(ValueError):
            build(load(cfg))


def test_percent_encoded_traversal_in_markdown_links_and_local(tmp_path: Path):
    (tmp_path / "secret.md").write_text("# Secret\n\nNope.", encoding="utf-8")
    (tmp_path / "secret.svg").write_text(TINY_SVG, encoding="utf-8")

    root = (tmp_path / "enc_proj").resolve()
    root.mkdir()
    # local() operates on filesystem paths (no URL-decoding), so literal "%2e%2e" stays inside root.
    assert local(root, "%2e%2e/secret.md").is_relative_to(root)

    # Markdown links/images URL-decode paths and must reject every encoded traversal variant.
    encoded_targets = [
        "[x](%2e%2e/%2e%2e/secret.md)",
        "[x](%2E%2E/%2E%2E/secret.md)",
        "[x](..%2f..%2fsecret.md)",
        "[x](%2e%2e%5c%2e%2e%5csecret.md)",
        "[x](%252e%252e/%252e%252e/secret.md)",
        "[x](%2fetc%2fpasswd)",
        "![x](%2e%2e/%2e%2e/secret.svg)",
        "![x](%2e%2e%5c%2e%2e%5csecret.svg)",
    ]
    for i, link_md in enumerate(encoded_targets):
        cfg = _write_book(
            tmp_path / f"enc_{i}",
            {"01.md": f"# Enc\n\n{link_md}\n"},
            language="en",
        )
        with pytest.raises(ValueError):
            build(load(cfg))


def test_absolute_and_drive_relative_paths(tmp_path: Path):
    root = (tmp_path / "abs_proj").resolve()
    root.mkdir()

    # POSIX-rooted and UNC paths are anchored on both Windows and Linux.
    for p in ("/etc/passwd", "//server/share/file.md"):
        with pytest.raises(ValueError):
            local(root, p)

    # Windows-specific anchored & drive-relative forms.
    for p in ("C:\\Windows\\win.ini", "C:/Windows/win.ini", "\\\\server\\share\\x", "\\rooted.md", "C:secret.md", "D:../secret.md"):
        if os.name == "nt":
            with pytest.raises(ValueError):
                local(root, p)
        else:
            # On POSIX these are literal relative names inside root, never escaping root.
            assert local(root, p).is_relative_to(root)

    # Markdown links with absolute, UNC, or drive-relative targets must ALWAYS fail on all OSes.
    bad_links = [
        "[x](/etc/passwd)",
        "[x](///etc/passwd)",
        "[x](//server/share/file.md)",
        "[x](C:secret.md)",
        "[x](C:/Windows/win.ini)",
        "[x](C:\\Windows\\win.ini)",
        "[x](%43%3asecret.md)",
        "![x](/etc/passwd.png)",
        "![x](C:art.svg)",
    ]
    for i, link_md in enumerate(bad_links):
        cfg = _write_book(
            tmp_path / f"abs_link_{i}",
            {"01.md": f"# Abs\n\n{link_md}\n"},
            language="en",
        )
        with pytest.raises(ValueError):
            build(load(cfg))


def test_nul_bytes_rejected_in_toml_and_markdown_links(tmp_path: Path):
    cfg = _write_book(
        tmp_path / "nul_fn",
        {"01.md": "# Title\n\nBody."},
        filename="book\x00.epub",
    )
    with pytest.raises(ValueError):
        load(cfg)

    for idx, extra in enumerate(
        (
            ["cover = " + _toml_str("art\x00.svg")],
            ["css = " + _toml_str("style\x00.css")],
        )
    ):
        cfg_extra = _write_book(
            tmp_path / f"nul_toml_{idx}",
            {"01.md": "# Title\n\nBody."},
            extra_book_lines=extra,
            extra_files={"art.svg": TINY_SVG, "style.css": "body {}"},
        )
        with pytest.raises(ValueError):
            load(cfg_extra)

    for i, link_md in enumerate(
        [
            "[x](01.md%00)",
            "[x](01.md%00.txt)",
            "![x](art.svg%00)",
        ]
    ):
        cfg = _write_book(
            tmp_path / f"nul_link_{i}",
            {"01.md": f"# Nul\n\n{link_md}\n"},
            extra_files={"art.svg": TINY_SVG},
            language="en",
        )
        with pytest.raises(ValueError):
            build(load(cfg))


# --- Genuine Bug #3: local() accepts embedded NUL bytes on Windows Python 3.13+/3.15 ---
# In src/inkseal/book.py:local(), `"\x00" in relative` is never checked.
# On Linux (and Python 3.11-3.12), `Path.resolve()` raises `ValueError: embedded null byte`,
# but on Windows Python 3.15, `(root / "chapter\x00.md").resolve()` silently returns
# a Path containing `\x00` that passes `is_relative_to(root)`.
@pytest.mark.parametrize("bad_rel", ["chapter\x00.md", "\x00", "sub/a\x00b.svg"])
def test_local_rejects_nul_bytes(tmp_path: Path, bad_rel: str):
    root = tmp_path.resolve()
    with pytest.raises(ValueError):
        local(root, bad_rel)


@pytest.mark.parametrize(
    "link_md",
    [
        "[x](javascript:void+0)",
        "[x](vbscript:foo)",
        "[x](data:text/html,<h1>x</h1>)",
        "[x](file:///etc/passwd)",
        "[x](ftp://example.com/book.md)",
        "[x](tel:+1234567890)",
        "[x](//evil.example/path)",
        "[x](   )",
        "[x](01.md?query=1)",
        "[x](#)",
        "![x](https://example.com/a.png)",
        "![x](http://example.com/a.png)",
        "![x](data:image/png;base64,AA==)",
        "![x](file:///tmp/a.png)",
        "![x](javascript:void+0)",
    ],
)
def test_invalid_url_schemes_and_local_queries_rejected(tmp_path: Path, link_md: str):
    cfg = _write_book(
        tmp_path / "scheme",
        {"01.md": f"# Schemes\n\n{link_md}\n"},
        language="en",
    )
    with pytest.raises(ValueError):
        build(load(cfg))


def test_renderer_link_rejects_parenthesized_javascript_and_empty_targets(tmp_path: Path):
    cfg = _write_book(tmp_path / "rlink", {"01.md": "# Title\n\nBody.\n"}, language="en")
    book = load(cfg)
    ch = book.volumes[0].chapters[0]
    renderer = Renderer(book)
    for bad in ("", "javascript:alert(1)", "vbscript:msgbox(1)", "data:text/html,hi", "file:///a"):
        with pytest.raises(ValueError, match="unsupported URL"):
            renderer.link(ch, bad, image=False)
        with pytest.raises(ValueError, match="unsupported URL"):
            renderer.link(ch, bad, image=True)


def test_allowed_external_schemes_escaped_cleanly(tmp_path: Path):
    md = (
        "# External\n\n"
        "[HTTPS](https://example.com/a?x=1&y=2)\n\n"
        "[HTTP](http://example.com/page)\n\n"
        "[Mail](mailto:author@example.com)\n"
    )
    cfg = _write_book(tmp_path / "ext_ok", {"01.md": md}, language="en")
    book = load(cfg)
    assert slug("Hello, World! 潮汐") == "hello-world-潮汐"
    assert slug("!!!") == "section"

    epub = build(book)
    assert audit(epub).ok
    with zipfile.ZipFile(epub) as z:
        raw = z.read("EPUB/ch0001.xhtml").decode("utf-8")
        assert 'href="https://example.com/a?x=1&amp;y=2"' in raw
        assert 'href="http://example.com/page"' in raw
        assert 'href="mailto:author@example.com"' in raw
