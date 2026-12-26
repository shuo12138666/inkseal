"""Adversarial EPUB 3 compliance, two-layer SHA-256 tamper, and CLI smoke tests.

Uses only Python stdlib + pytest. Strictly deterministic (fixed SOURCE_DATE_EPOCH,
self-contained fixtures, no network, no wall-clock dependence).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib
from datetime import datetime
from pathlib import Path

import pytest

from inkseal.attest import RECORD_NAME, attest, verify
from inkseal.audit import audit
from inkseal.book import load
from inkseal.cli import main
from inkseal.epub import PREFIX, archive, build
from inkseal.format import CONTAINER, DC, EPUB, MIME, NCX, OPF, SVG, TYPES, XHTML

FIXED_EPOCH = "1735689600"  # 2025-01-01T00:00:00Z
FIXED_MODIFIED = "2025-01-01T00:00:00Z"
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
EPUB_TYPE = f"{{{EPUB}}}type"
REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Deterministic pure-stdlib fixture builders & archive tamper helpers
# ---------------------------------------------------------------------------


def _make_png_1x1() -> bytes:
    """Build a valid 1x1 RGB PNG image using only stdlib struct + zlib."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    raw_scanline = b"\x00\x12\x34\x56"  # filter=0, RGB=(0x12, 0x34, 0x56)
    idat = zlib.compress(raw_scanline)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _make_svg(label: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">'
        f"<title>{label}</title>"
        '<rect width="64" height="64" fill="#122f36"/>'
        '<circle cx="32" cy="32" r="20" fill="#e2925c"/>'
        "</svg>\n"
    )


def _write_rich_book(
    root: Path,
    *,
    filename: str = "harbor-notes.epub",
    language: str = "zh-CN",
    use_custom_cover: bool = False,
    theme: str = "paper",
    identifier: str = "",
) -> Path:
    """Create a multi-volume CJK+English fixture exercising every EPUB feature."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "assets").mkdir(exist_ok=True)
    (root / "vol1").mkdir(exist_ok=True)
    (root / "vol2").mkdir(exist_ok=True)

    (root / "assets" / "diagram.png").write_bytes(_make_png_1x1())
    (root / "assets" / "emblem.svg").write_text(_make_svg("Harbor &amp; Seal"), encoding="utf-8")

    extra_book_lines = []
    if use_custom_cover:
        (root / "assets" / "cover.png").write_bytes(_make_png_1x1())
        extra_book_lines.append('cover = "assets/cover.png"')
        (root / "assets" / "custom.css").write_text("p { letter-spacing: 0.01em; }\n", encoding="utf-8")
        extra_book_lines.append('css = "assets/custom.css"')
    if identifier:
        extra_book_lines.append(f'identifier = "{identifier}"')
    extra_block = ("\n" + "\n".join(extra_book_lines)) if extra_book_lines else ""

    # Include XML-sensitive chars (<, >, &, ", ') across metadata & titles.
    toml_text = f"""[book]
title = '星港手记 <A & B> "Vol. 1"'
author = "林海 & Alex 'K' Wu"
language = "{language}"
filename = "{filename}"
theme = "{theme}"
copyright = "Copyright © 2025 林海 & Alex <Rights>"
registration = "REG-2025 & #01"{extra_block}

[metadata]
publisher = "Inkseal Press <Lab & Co.>"
description = 'CJK + English test fixture with "quotes" & <tags>.'
edition = "First & Verified"

[attestation]
chars_per_page = 40
pages = 1

[[volumes]]
title = "上卷 · Dawn & Tide <I>"
directory = "vol1"

[[volumes]]
title = "下卷 · Harbor & Echo <II>"
chapters = ["vol2/01-code.md", "vol2/02-links.md"]
"""
    config = root / "book.toml"
    config.write_text(toml_text, encoding="utf-8")

    # Chapter 1: XML special chars, balanced Chinese punctuation, headings, lists, quote, images
    (root / "vol1" / "01-dawn.md").write_text(
        """# 第一章：黎明与航标 <Alpha & Beta>

清晨的港口写着“潮水与星光（第一册）”，书中提到《海图志》。
This chapter tests Alpha & Beta with <angle>, >greater, "double", and 'single' quotes.

## 星河小节

> 引语段：如果 `a < b && c > d`，就记录在“航海日志”里。

- 无序条目一：检查 **加粗 & 转义** 与 *斜体 <tag>*。
- 无序条目二：外部参考 [规范说明](https://example.com/spec?a=1&b=2)。

1. 有序条目一：嵌入 PNG 示意图 ![航标 <PNG> & "图1"](../assets/diagram.png)。
2. 有序条目二：嵌入 SVG 徽章 ![徽章 <SVG> & '图2'](../assets/emblem.svg)。

---

尾声：第一卷开篇完毕。
""",
        encoding="utf-8",
    )

    # Chapter 2: Repeated footnotes (3x and 2x) with XML chars inside notes
    (root / "vol1" / "02-notes.md").write_text(
        """# 第二章：重复脚注与回链

第一处引用潮汐表[^tide]，以及第二处引用同一条潮汐表[^tide]。
Here we also cite the harbor log[^log] once, and then cite both[^tide] and[^log] again.

> 注释验证要求回链与正文的每一处引用一一对应（双向闭合）。

[^tide]: 潮汐记录见《东海表》<2025 & Rev.2>，含 "引号" 与 '撇号'。
[^log]: Harbor log entry with `x < y && y > 0` and [spec](https://example.com/log?p=1&q=2).
""",
        encoding="utf-8",
    )

    # Chapter 3: Fenced code block with XML/HTML tags, English + CJK mixed prose
    (root / "vol2" / "01-code.md").write_text(
        """# Chapter 3: Code & Lists

## Code and Lists

Below is a fenced block containing raw XML/HTML operators and CJK comments:

```xml
<sample attr="1 & 2" note='ok'>
  if (a < b && c > d) { return "潮汐"; }
</sample>
```

* Bullet A: verify `<code>` escaping for `<script>&"'>`.
* Bullet B: balanced Chinese punctuation 《测试手册》（修订版）“完成”。
""",
        encoding="utf-8",
    )

    # Chapter 4: Cross-chapter links (plain, CJK anchor, English anchor) + footnote
    (root / "vol2" / "02-links.md").write_text(
        """# Chapter 4: Cross-References & Closure

回到 [第一章](../vol1/01-dawn.md) 或直达 [星河小节](../vol1/01-dawn.md#星河小节)。
Also jump to [Code and Lists](01-code.md#code-and-lists) for the code sample[^final].

[^final]: 终章注记：确保全书链接、锚点与双层哈希一致。
""",
        encoding="utf-8",
    )
    return config


def _repack_epub(epub_bytes: bytes, mutate_fn) -> bytes:
    """Read an EPUB into a dict, apply mutate_fn(files), and repack via archive()."""
    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as z:
        files = {info.filename: z.read(info.filename) for info in z.infolist() if not info.is_dir()}
    mutate_fn(files)
    return archive(files)


def _locate_member_headers(epub_bytes: bytes, member: str) -> tuple[int, int, int, int]:
    """Return (local_hdr_offset, cd_hdr_offset, payload_start, payload_end) for member."""
    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as z:
        info = z.getinfo(member)
        lh_offset = info.header_offset
        fname_len, extra_len = struct.unpack_from("<HH", epub_bytes, lh_offset + 26)
        payload_start = lh_offset + 30 + fname_len + extra_len
        payload_end = payload_start + info.compress_size

    # Locate matching central directory record (signature PK\x01\x02).
    member_bytes = member.encode("utf-8")
    pos = payload_end
    cd_offset = -1
    while True:
        idx = epub_bytes.find(b"PK\x01\x02", pos)
        if idx == -1:
            break
        name_len = struct.unpack_from("<H", epub_bytes, idx + 28)[0]
        if epub_bytes[idx + 46 : idx + 46 + name_len] == member_bytes:
            cd_offset = idx
            break
        pos = idx + 4
    assert cd_offset != -1, f"Central directory header not found for {member}"
    return lh_offset, cd_offset, payload_start, payload_end


def _flip_compressed_member_byte(
    epub_bytes: bytes, member: str, *, offset_mode: str = "deflate_header"
) -> bytes:
    """Flip exactly 1 byte inside the raw compressed payload of a deflated ZIP member.

    - offset_mode='deflate_header': sets RFC 1951 BTYPE bits (bits 1..2) of the
      first compressed byte to 0b11 (reserved/invalid block type), deterministically
      triggering zlib.error on decompression.
    - offset_mode='mid_stream': flips 1 bit (XOR 0x01) at the midpoint of the
      compressed payload, deterministically corrupting the stream or CRC-32.
    """
    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as z:
        info = z.getinfo(member)
        assert info.compress_type == zipfile.ZIP_DEFLATED, f"{member} must be ZIP_DEFLATED"
        assert info.compress_size >= 4
    _, _, payload_start, payload_end = _locate_member_headers(epub_bytes, member)
    buf = bytearray(epub_bytes)
    if offset_mode == "deflate_header":
        old = buf[payload_start]
        buf[payload_start] = old | 0x06
        assert buf[payload_start] != old
    elif offset_mode == "mid_stream":
        mid = payload_start + (payload_end - payload_start) // 2
        buf[mid] ^= 0x01
    else:
        raise ValueError(f"Unknown offset_mode: {offset_mode}")
    assert len(buf) == len(epub_bytes)
    assert sum(a != b for a, b in zip(buf, epub_bytes, strict=True)) == 1
    return bytes(buf)


def _run_cli(*argv: str | Path, cwd: Path, pythonutf8: bool | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    env["SOURCE_DATE_EPOCH"] = FIXED_EPOCH
    if pythonutf8 is True:
        env["PYTHONUTF8"] = "1"
    elif pythonutf8 is False:
        env.pop("PYTHONUTF8", None)
    return subprocess.run(
        [sys.executable, "-m", "inkseal", *map(str, argv)],
        cwd=cwd,
        env=env,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )


@pytest.fixture
def built_release(tmp_path, monkeypatch):
    """Build and attest a deterministic rich book release."""
    monkeypatch.setenv("SOURCE_DATE_EPOCH", FIXED_EPOCH)
    config = _write_rich_book(tmp_path / "book-project")
    book = load(config)
    epub_path = build(book, punctuation=True)
    att_dir = attest(book)
    dist_dir = epub_path.parent
    assert audit(epub_path, punctuation=True).ok
    assert verify(dist_dir).ok
    return {
        "config": config,
        "book": book,
        "epub": epub_path,
        "dist": dist_dir,
        "att": att_dir,
        "record": att_dir / RECORD_NAME,
        "orig_epub": epub_path.read_bytes(),
        "orig_record": (att_dir / RECORD_NAME).read_text(encoding="utf-8"),
    }


# ===========================================================================
# 1. Independent EPUB 3 Structural Compliance Verification (stdlib only)
# ===========================================================================


def test_epub3_mimetype_binary_layout_and_central_directory(built_release):
    epub_path = built_release["epub"]
    raw = epub_path.read_bytes()

    # Local file header at exact byte offset 0 per EPUB 3 OCF specification.
    assert raw[:4] == b"PK\x03\x04", "ZIP local file header must start at offset 0"
    flag_bits, method = struct.unpack_from("<HH", raw, 6)
    comp_size, uncomp_size, name_len, extra_len = struct.unpack_from("<IIHH", raw, 18)
    assert flag_bits == 0, "mimetype must not have encryption or data-descriptor flags"
    assert method == 0, "mimetype local header compression method must be 0 (ZIP_STORED)"
    assert extra_len == 0, "mimetype local header extra field length must be 0"
    assert name_len == len(b"mimetype") == 8
    assert comp_size == uncomp_size == len(MIME) == 20
    assert raw[30:38] == b"mimetype"
    assert raw[38:58] == b"application/epub+zip"

    # Central directory verification via stdlib zipfile.
    with zipfile.ZipFile(epub_path) as z:
        entries = z.infolist()
        assert entries, "EPUB archive must not be empty"
        first = entries[0]
        assert first.filename == "mimetype"
        assert first.header_offset == 0
        assert first.compress_type == zipfile.ZIP_STORED
        assert first.extra == b""
        assert first.flag_bits == 0
        assert first.file_size == first.compress_size == 20
        assert z.read("mimetype") == b"application/epub+zip"
        assert sum(1 for e in entries if e.filename == "mimetype") == 1


def test_epub3_container_xml_compliance(built_release):
    with zipfile.ZipFile(built_release["epub"]) as z:
        assert "META-INF/container.xml" in z.namelist()
        root = ET.fromstring(z.read("META-INF/container.xml"))
        assert root.tag == f"{{{CONTAINER}}}container"
        assert root.get("version") == "1.0"
        rootfiles = root.findall(f"{{{CONTAINER}}}rootfiles/{{{CONTAINER}}}rootfile")
        assert len(rootfiles) == 1
        rf = rootfiles[0]
        assert rf.get("full-path") == "EPUB/content.opf"
        assert rf.get("media-type") == "application/oebps-package+xml"
        assert rf.get("full-path") in z.namelist()


@pytest.mark.parametrize(
    "language,use_custom_cover,theme,identifier,expected_cover",
    [
        ("zh-CN", False, "paper", "", "cover.svg"),
        ("en", True, "ink", "urn:isbn:9780000000001", "cover.png"),
    ],
)
def test_epub3_opf_metadata_manifest_spine_compliance(
    tmp_path, monkeypatch, language, use_custom_cover, theme, identifier, expected_cover
):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", FIXED_EPOCH)
    cfg = _write_rich_book(
        tmp_path / f"book-{language}",
        language=language,
        use_custom_cover=use_custom_cover,
        theme=theme,
        identifier=identifier,
    )
    book = load(cfg)
    epub_path = build(book, punctuation=True)
    expected_digest = hashlib.sha256(book.plain.encode("utf-8")).hexdigest()

    with zipfile.ZipFile(epub_path) as z:
        members = [i.filename for i in z.infolist() if not i.is_dir()]
        assert len(members) == len(set(members)), "Archive must not contain duplicate filenames"

        opf = ET.fromstring(z.read("EPUB/content.opf"))
        ns = {"o": OPF, "dc": DC}

        # Package root attributes.
        assert opf.tag == f"{{{OPF}}}package"
        assert opf.get("version") == "3.0"
        assert opf.get("prefix") == f"ink: {PREFIX}"
        uid_ref = opf.get("unique-identifier")
        assert uid_ref

        # Required Dublin Core metadata & custom properties.
        id_elems = opf.findall("o:metadata/dc:identifier", ns)
        matching_ids = [e for e in id_elems if e.get("id") == uid_ref]
        assert len(matching_ids) == 1
        uid_val = (matching_ids[0].text or "").strip()
        assert uid_val
        if identifier:
            assert uid_val == identifier
        assert opf.findtext("o:metadata/dc:title", "", ns) == book.title
        assert opf.findtext("o:metadata/dc:creator", "", ns) == book.author
        assert opf.findtext("o:metadata/dc:language", "", ns) == language
        assert opf.findtext("o:metadata/dc:rights", "", ns) == book.copyright
        assert opf.findtext("o:metadata/dc:publisher", "", ns) == book.metadata["publisher"]
        assert opf.findtext("o:metadata/dc:description", "", ns) == book.metadata["description"]
        assert (
            opf.findtext("o:metadata/o:meta[@property='ink:custom-edition']", "", ns)
            == book.metadata["edition"]
        )

        # UTC dcterms:modified & ink:manuscript-sha256.
        modified_nodes = opf.findall("o:metadata/o:meta[@property='dcterms:modified']", ns)
        assert len(modified_nodes) == 1
        mod_text = modified_nodes[0].text or ""
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", mod_text)
        assert mod_text == FIXED_MODIFIED
        datetime.strptime(mod_text, "%Y-%m-%dT%H:%M:%SZ")

        digest_nodes = opf.findall("o:metadata/o:meta[@property='ink:manuscript-sha256']", ns)
        assert len(digest_nodes) == 1
        assert digest_nodes[0].text == expected_digest

        # Colophon must embed the exact same manuscript SHA-256.
        colophon = ET.fromstring(z.read("EPUB/colophon.xhtml"))
        col_hashes = [e.text for e in colophon.iter(f"{{{XHTML}}}p") if e.get("id") == "manuscript-sha256"]
        assert col_hashes == [expected_digest]

        # Manifest 1-to-1 with archive members under EPUB/ (excluding content.opf).
        manifest_items = opf.findall("o:manifest/o:item", ns)
        id_to_href: dict[str, str] = {}
        href_to_media: dict[str, str] = {}
        nav_items, cover_items = [], []
        for item in manifest_items:
            item_id = item.get("id")
            href = item.get("href")
            media = item.get("media-type")
            assert item_id and href and media
            assert item_id not in id_to_href, f"Duplicate manifest id: {item_id}"
            assert href not in href_to_media, f"Duplicate manifest href: {href}"
            id_to_href[item_id] = href
            href_to_media[href] = media
            ext = Path(href).suffix.lower()
            assert TYPES[ext] == media
            props = (item.get("properties") or "").split()
            if "nav" in props:
                nav_items.append(href)
            if "cover-image" in props:
                cover_items.append(href)

        expected_archive_set = {
            "mimetype",
            "META-INF/container.xml",
            "EPUB/content.opf",
            *("EPUB/" + href for href in href_to_media),
        }
        assert set(members) == expected_archive_set
        assert nav_items == ["nav.xhtml"]
        assert cover_items == [expected_cover]
        assert href_to_media[expected_cover].startswith("image/")
        assert id_to_href.get("ncx") == "toc.ncx"
        assert href_to_media["toc.ncx"] == "application/x-dtbncx+xml"

        # Spine itemrefs, toc="ncx", and exact linear reading order.
        spine = opf.find("o:spine", ns)
        assert spine is not None
        assert spine.get("toc") == "ncx"
        itemrefs = spine.findall("o:itemref", ns)
        assert itemrefs
        spine_ids = [ref.get("idref") for ref in itemrefs]
        assert len(spine_ids) == len(set(spine_ids)), "Spine contains duplicate idrefs"
        spine_hrefs = [id_to_href[i] for i in spine_ids]
        assert all(href_to_media[h] == "application/xhtml+xml" for h in spine_hrefs)
        assert spine_hrefs == [
            "cover.xhtml",
            "titlepage.xhtml",
            "colophon.xhtml",
            "nav.xhtml",
            "vol001.xhtml",
            "ch0001.xhtml",
            "ch0002.xhtml",
            "vol002.xhtml",
            "ch0003.xhtml",
            "ch0004.xhtml",
        ]


def test_epub3_nav_xhtml_and_ncx_spine_alignment(built_release):
    book = built_release["book"]
    with zipfile.ZipFile(built_release["epub"]) as z:
        opf = ET.fromstring(z.read("EPUB/content.opf"))
        ns = {"o": OPF, "dc": DC}
        uid = opf.findtext("o:metadata/dc:identifier", "", ns)
        id_to_href = {e.get("id"): e.get("href") for e in opf.findall("o:manifest/o:item", ns)}
        linear_spine = [
            id_to_href[ref.get("idref")]
            for ref in opf.findall("o:spine/o:itemref", ns)
            if ref.get("linear", "yes") != "no"
        ]

        # Independently inspect nav.xhtml.
        nav = ET.fromstring(z.read("EPUB/nav.xhtml"))
        toc_navs = [e for e in nav.iter(f"{{{XHTML}}}nav") if "toc" in (e.get(EPUB_TYPE) or "").split()]
        assert len(toc_navs) == 1
        toc_nav = toc_navs[0]
        top_ol = toc_nav.find(f"{{{XHTML}}}ol")
        assert top_ol is not None
        # Expect 4 top-level items: titlepage, colophon, vol1 (with nested ol), vol2 (with nested ol).
        top_lis = top_ol.findall(f"{{{XHTML}}}li")
        assert len(top_lis) == 4
        assert len(top_lis[2].findall(f"{{{XHTML}}}ol/{{{XHTML}}}li")) == 2
        assert len(top_lis[3].findall(f"{{{XHTML}}}ol/{{{XHTML}}}li")) == 2

        nav_pairs = [(a.get("href"), "".join(a.itertext())) for a in toc_nav.iter(f"{{{XHTML}}}a")]
        assert len(nav_pairs) == 8

        # Independently inspect toc.ncx.
        ncx = ET.fromstring(z.read("EPUB/toc.ncx"))
        assert ncx.tag == f"{{{NCX}}}ncx"
        assert ncx.get("version") == "2005-1"
        ncx_uid = next(
            (m.get("content") for m in ncx.findall(f"{{{NCX}}}head/{{{NCX}}}meta") if m.get("name") == "dtb:uid"),
            None,
        )
        assert ncx_uid == uid
        assert ncx.findtext(f"{{{NCX}}}docTitle/{{{NCX}}}text") == book.title

        points = list(ncx.iter(f"{{{NCX}}}navPoint"))
        assert [p.get("playOrder") for p in points] == [str(i) for i in range(1, len(points) + 1)]
        ncx_pairs = [
            (
                p.find(f"{{{NCX}}}content").get("src"),
                p.findtext(f"{{{NCX}}}navLabel/{{{NCX}}}text"),
            )
            for p in points
        ]
        assert nav_pairs == ncx_pairs

        # Verify every TOC target is in the linear spine in strictly monotonic order.
        spine_index = {href: idx for idx, href in enumerate(linear_spine)}
        indices = [spine_index[href] for href, _ in nav_pairs]
        assert indices == sorted(indices) and len(indices) == len(set(indices))
        assert [href for href, _ in nav_pairs] == [
            "titlepage.xhtml",
            "colophon.xhtml",
            "vol001.xhtml",
            "ch0001.xhtml",
            "ch0002.xhtml",
            "vol002.xhtml",
            "ch0003.xhtml",
            "ch0004.xhtml",
        ]


def test_epub3_all_generated_xhtml_well_formed_and_rich_content(built_release):
    book = built_release["book"]
    with zipfile.ZipFile(built_release["epub"]) as z:
        xhtml_names = sorted(n for n in z.namelist() if n.endswith(".xhtml"))
        assert xhtml_names == [
            "EPUB/ch0001.xhtml",
            "EPUB/ch0002.xhtml",
            "EPUB/ch0003.xhtml",
            "EPUB/ch0004.xhtml",
            "EPUB/colophon.xhtml",
            "EPUB/cover.xhtml",
            "EPUB/nav.xhtml",
            "EPUB/titlepage.xhtml",
            "EPUB/vol001.xhtml",
            "EPUB/vol002.xhtml",
        ]

        docs: dict[str, ET.Element] = {}
        for name in xhtml_names:
            root = ET.fromstring(z.read(name))
            docs[name] = root
            assert root.tag == f"{{{XHTML}}}html"
            assert root.get("lang") == book.language
            assert root.get(XML_LANG) == book.language
            title_text = root.findtext(f"{{{XHTML}}}head/{{{XHTML}}}title")
            assert title_text and title_text.strip(), f"{name} missing head/title"
            link_css = root.find(f"{{{XHTML}}}head/{{{XHTML}}}link")
            assert link_css is not None and link_css.get("href") == "style.css"
            assert root.find(f"{{{XHTML}}}body") is not None

            # Verify no duplicate IDs within each document.
            seen_ids: set[str] = set()
            for elem in root.iter():
                for attr in ("id", XML_ID):
                    if attr in elem.attrib:
                        val = elem.attrib[attr]
                        assert val and not re.search(r"\s", val), f"{name}: invalid id {val!r}"
                        assert val not in seen_ids, f"{name}: duplicate id {val!r}"
                        seen_ids.add(val)

        # Cover SVG and embedded SVG/PNG images are valid.
        cover_svg = ET.fromstring(z.read("EPUB/cover.svg"))
        assert cover_svg.tag == f"{{{SVG}}}svg"
        assert cover_svg.findtext(f"{{{SVG}}}title") == book.title

        # Special XML chars round-trip accurately in titlepage, colophon, and chapter 1.
        assert book.title in "".join(docs["EPUB/titlepage.xhtml"].itertext())
        assert book.author in "".join(docs["EPUB/titlepage.xhtml"].itertext())
        assert book.copyright in "".join(docs["EPUB/colophon.xhtml"].itertext())
        assert book.registration in "".join(docs["EPUB/colophon.xhtml"].itertext())

        ch1 = docs["EPUB/ch0001.xhtml"]
        ch1_text = "".join(ch1.itertext())
        assert '<Alpha & Beta>' in ch1_text
        assert '<angle>, >greater, "double", and \'single\' quotes' in ch1_text
        assert ch1.find(f".//{{{XHTML}}}blockquote/{{{XHTML}}}p") is not None
        assert len(ch1.findall(f".//{{{XHTML}}}ul/{{{XHTML}}}li")) == 2
        assert len(ch1.findall(f".//{{{XHTML}}}ol/{{{XHTML}}}li")) == 2
        assert ch1.find(f".//{{{XHTML}}}hr") is not None

        imgs = ch1.findall(f".//{{{XHTML}}}img")
        assert len(imgs) == 2
        img_srcs = [img.get("src") for img in imgs]
        assert img_srcs == ["images/img0001.png", "images/img0002.svg"]
        assert z.read("EPUB/images/img0001.png").startswith(b"\x89PNG\r\n\x1a\n")
        assert ET.fromstring(z.read("EPUB/images/img0002.svg")).tag == f"{{{SVG}}}svg"
        assert imgs[0].get("alt") == '航标 <PNG> & "图1"'
        assert imgs[1].get("alt") == "徽章 <SVG> & '图2'"

        # Chapter 2: repeated footnotes bidirectional integrity (fn-1 x3, fn-2 x2).
        ch2 = docs["EPUB/ch0002.xhtml"]
        asides = [e for e in ch2.iter(f"{{{XHTML}}}aside") if e.get(EPUB_TYPE) == "footnote"]
        assert [a.get("id") for a in asides] == ["fn-1", "fn-2"]
        anchors = {a.get("id"): a.get("href") for a in ch2.iter(f"{{{XHTML}}}a") if a.get("id")}
        assert anchors == {
            "fn-ref-1-1": "#fn-1",
            "fn-ref-1-2": "#fn-1",
            "fn-ref-1-3": "#fn-1",
            "fn-ref-2-1": "#fn-2",
            "fn-ref-2-2": "#fn-2",
            "fn-back-1-1": "#fn-ref-1-1",
            "fn-back-1-2": "#fn-ref-1-2",
            "fn-back-1-3": "#fn-ref-1-3",
            "fn-back-2-1": "#fn-ref-2-1",
            "fn-back-2-2": "#fn-ref-2-2",
        }

        # Chapter 3: fenced code block preserves XML operators cleanly.
        ch3 = docs["EPUB/ch0003.xhtml"]
        code_blocks = ch3.findall(f".//{{{XHTML}}}pre/{{{XHTML}}}code")
        assert len(code_blocks) == 1
        assert '<sample attr="1 & 2" note=\'ok\'>' in (code_blocks[0].text or "")
        assert 'if (a < b && c > d) { return "潮汐"; }' in (code_blocks[0].text or "")

        # Chapter 4: cross-chapter links + CJK percent-encoded anchor.
        ch4_hrefs = [a.get("href") for a in docs["EPUB/ch0004.xhtml"].iter(f"{{{XHTML}}}a")]
        assert "ch0001.xhtml" in ch4_hrefs
        assert any(h.startswith("ch0001.xhtml#%") for h in ch4_hrefs)
        assert "ch0003.xhtml#code-and-lists" in ch4_hrefs


# ===========================================================================
# 2. Two-Layer SHA-256 Attestation Tamper Detection
# ===========================================================================


def test_repacked_1byte_chapter_mutation_caught_by_verify_and_attest(built_release, capsys):
    epub_path = built_release["epub"]
    dist = built_release["dist"]
    book = built_release["book"]
    cfg = built_release["config"]

    def mutate_chapter(files: dict[str, bytes]) -> None:
        raw = files["EPUB/ch0001.xhtml"]
        assert b"Alpha" in raw
        mutated = raw.replace(b"Alpha", b"Blpha", 1)
        assert len(mutated) == len(raw)
        assert sum(a != b for a, b in zip(raw, mutated, strict=True)) == 1
        files["EPUB/ch0001.xhtml"] = mutated

    epub_path.write_bytes(_repack_epub(built_release["orig_epub"], mutate_chapter))

    # Structural audit still passes (proving why layer-2 attestation is required).
    assert audit(epub_path, punctuation=True).ok

    # verify() detects layer-2 EPUB hash mismatch while TEXT/BINDING/SAMPLE stay intact.
    res = verify(dist)
    assert not res.ok
    assert set(res.issues) == {"EPUB"}
    assert "SHA-256 mismatch" in res.summary()

    # CLI verify exits 1 with clear diagnostic.
    assert main(["verify", str(dist)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL] EPUB" in out and "SHA-256 mismatch" in out

    # attest() refuses to certify an altered EPUB.
    with pytest.raises(ValueError, match="Stale or altered EPUB"):
        attest(book)
    assert main(["attest", str(cfg)]) == 2
    assert "Stale or altered EPUB" in capsys.readouterr().err


@pytest.mark.parametrize("offset_mode", ["deflate_header", "mid_stream"])
def test_raw_1byte_flip_in_compressed_chapter_payload(built_release, capsys, offset_mode):
    epub_path = built_release["epub"]
    dist = built_release["dist"]
    book = built_release["book"]

    corrupted = _flip_compressed_member_byte(
        built_release["orig_epub"], "EPUB/ch0001.xhtml", offset_mode=offset_mode
    )
    epub_path.write_bytes(corrupted)

    # audit() must fail cleanly with [FAIL] ZIP (never unhandled zlib.error/BadZipFile/EOFError).
    aud = audit(epub_path)
    assert not aud.ok
    assert "ZIP" in aud.issues
    assert "[FAIL] ZIP" in aud.summary()

    assert main(["audit", str(epub_path)]) == 1
    assert "[FAIL] ZIP" in capsys.readouterr().out

    # verify() must fail cleanly on EPUB without unhandled exceptions.
    ver = verify(dist)
    assert not ver.ok
    assert "EPUB" in ver.issues

    assert main(["verify", str(dist)]) == 1
    assert "[FAIL] EPUB" in capsys.readouterr().out

    # attest() must reject cleanly with ValueError (via audit).
    with pytest.raises(ValueError):
        attest(book)


@pytest.mark.parametrize("member", ["EPUB/content.opf", "EPUB/colophon.xhtml"])
@pytest.mark.parametrize("offset_mode", ["deflate_header", "mid_stream"])
def test_raw_1byte_flip_in_compressed_opf_and_colophon_payloads(
    built_release, capsys, member, offset_mode
):
    """Raw 1-byte flip inside compressed content.opf / colophon.xhtml payloads.

    BOTH audit() and verify() (and CLI entry points) MUST fail cleanly with
    diagnostics and NEVER crash with unhandled zlib.error / EOFError / BadZipFile.
    """
    epub_path = built_release["epub"]
    dist = built_release["dist"]

    corrupted = _flip_compressed_member_byte(
        built_release["orig_epub"], member, offset_mode=offset_mode
    )
    epub_path.write_bytes(corrupted)

    # audit() fails cleanly with [FAIL] ZIP.
    aud = audit(epub_path)
    assert not aud.ok
    assert "ZIP" in aud.issues
    assert "[FAIL] ZIP" in aud.summary()
    assert main(["audit", str(epub_path)]) == 1
    assert "[FAIL] ZIP" in capsys.readouterr().out

    # verify() MUST fail cleanly (EPUB + BINDING), never raising zlib.error / EOFError / BadZipFile.
    ver = verify(dist)
    assert not ver.ok
    assert "EPUB" in ver.issues
    assert "BINDING" in ver.issues

    assert main(["verify", str(dist)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL] EPUB" in out
    assert "[FAIL] BINDING" in out


@pytest.mark.parametrize("tamper_kind", ["encrypted", "unsupported_compression"])
def test_corrupted_zip_header_flags_on_opf_never_crash_verify(built_release, capsys, tamper_kind):
    """Corrupted ZIP encryption/compression flags on content.opf must fail cleanly in audit and verify."""
    epub_path = built_release["epub"]
    dist = built_release["dist"]
    orig = built_release["orig_epub"]
    lh_offset, cd_offset, _, _ = _locate_member_headers(orig, "EPUB/content.opf")

    buf = bytearray(orig)
    if tamper_kind == "encrypted":
        struct.pack_into("<H", buf, lh_offset + 6, 1)
        struct.pack_into("<H", buf, cd_offset + 8, 1)
    else:
        struct.pack_into("<H", buf, lh_offset + 8, 99)
        struct.pack_into("<H", buf, cd_offset + 10, 99)
    epub_path.write_bytes(bytes(buf))

    aud = audit(epub_path)
    assert not aud.ok and "ZIP" in aud.issues

    ver = verify(dist)
    assert not ver.ok
    assert "EPUB" in ver.issues
    assert "BINDING" in ver.issues
    assert main(["verify", str(dist)]) == 1
    assert "[FAIL] BINDING" in capsys.readouterr().out


@pytest.mark.parametrize(
    "case,mutate_fn,expect_audit_issue,expect_verify_issues,expect_binding_substr",
    [
        (
            "dc_title_altered",
            lambda f: f.__setitem__(
                "EPUB/content.opf",
                re.sub(
                    rb"<dc:title>.*?</dc:title>",
                    b"<dc:title>Tampered Title</dc:title>",
                    f["EPUB/content.opf"],
                    count=1,
                ),
            ),
            None,
            {"EPUB"},
            None,
        ),
        (
            "dc_title_empty",
            lambda f: f.__setitem__(
                "EPUB/content.opf",
                re.sub(
                    rb"<dc:title>.*?</dc:title>",
                    b"<dc:title>   </dc:title>",
                    f["EPUB/content.opf"],
                    count=1,
                ),
            ),
            "PACKAGE",
            {"EPUB"},
            None,
        ),
        (
            "dcterms_modified_shifted_utc",
            lambda f: f.__setitem__(
                "EPUB/content.opf",
                f["EPUB/content.opf"].replace(FIXED_MODIFIED.encode(), b"2099-12-31T23:59:59Z", 1),
            ),
            None,
            {"EPUB"},
            None,
        ),
        (
            "dcterms_modified_invalid_non_utc",
            lambda f: f.__setitem__(
                "EPUB/content.opf",
                f["EPUB/content.opf"].replace(
                    FIXED_MODIFIED.encode(), b"2025-01-01T00:00:00+08:00", 1
                ),
            ),
            "PACKAGE",
            {"EPUB"},
            None,
        ),
        (
            "opf_manuscript_sha_only",
            lambda f: f.__setitem__(
                "EPUB/content.opf",
                re.sub(
                    rb'(<meta property="ink:manuscript-sha256">)[0-9a-f]{64}(</meta>)',
                    rb"\g<1>" + (b"0" * 64) + rb"\g<2>",
                    f["EPUB/content.opf"],
                    count=1,
                ),
            ),
            None,
            {"EPUB", "BINDING"},
            "disagrees with colophon",
        ),
        (
            "colophon_manuscript_sha_only",
            lambda f: f.__setitem__(
                "EPUB/colophon.xhtml",
                re.sub(
                    rb'(<p class="hash" id="manuscript-sha256">)[0-9a-f]{64}(</p>)',
                    rb"\g<1>" + (b"f" * 64) + rb"\g<2>",
                    f["EPUB/colophon.xhtml"],
                    count=1,
                ),
            ),
            None,
            {"EPUB", "BINDING"},
            "disagrees with colophon",
        ),
        (
            "both_opf_and_colophon_sha_forged",
            lambda f: (
                f.__setitem__(
                    "EPUB/content.opf",
                    re.sub(
                        rb'(<meta property="ink:manuscript-sha256">)[0-9a-f]{64}(</meta>)',
                        rb"\g<1>" + (b"a" * 64) + rb"\g<2>",
                        f["EPUB/content.opf"],
                        count=1,
                    ),
                ),
                f.__setitem__(
                    "EPUB/colophon.xhtml",
                    re.sub(
                        rb'(<p class="hash" id="manuscript-sha256">)[0-9a-f]{64}(</p>)',
                        rb"\g<1>" + (b"a" * 64) + rb"\g<2>",
                        f["EPUB/colophon.xhtml"],
                        count=1,
                    ),
                ),
            ),
            None,
            {"EPUB", "BINDING"},
            "disagrees with attested text",
        ),
        (
            "opf_manuscript_sha_removed",
            lambda f: f.__setitem__(
                "EPUB/content.opf",
                re.sub(
                    rb'<meta property="ink:manuscript-sha256">[0-9a-f]{64}</meta>\n?',
                    b"",
                    f["EPUB/content.opf"],
                    count=1,
                ),
            ),
            None,
            {"EPUB", "BINDING"},
            "Missing ink:manuscript-sha256",
        ),
    ],
    ids=[
        "dc_title_altered",
        "dc_title_empty",
        "dcterms_modified_shifted_utc",
        "dcterms_modified_invalid_non_utc",
        "opf_manuscript_sha_only",
        "colophon_manuscript_sha_only",
        "both_opf_and_colophon_sha_forged",
        "opf_manuscript_sha_removed",
    ],
)
def test_metadata_mutations_in_opf_and_colophon(
    built_release,
    capsys,
    case,
    mutate_fn,
    expect_audit_issue,
    expect_verify_issues,
    expect_binding_substr,
):
    epub_path = built_release["epub"]
    dist = built_release["dist"]
    epub_path.write_bytes(_repack_epub(built_release["orig_epub"], mutate_fn))

    aud = audit(epub_path)
    if expect_audit_issue is not None:
        assert not aud.ok and expect_audit_issue in aud.issues, f"{case}: {aud.summary()}"
        assert main(["audit", str(epub_path)]) == 1
        assert f"[FAIL] {expect_audit_issue}" in capsys.readouterr().out
    else:
        assert aud.ok, f"{case}: unexpected audit failure: {aud.summary()}"

    ver = verify(dist)
    assert not ver.ok
    assert expect_verify_issues.issubset(ver.issues), f"{case}: {ver.summary()}"
    if expect_binding_substr:
        assert expect_binding_substr in ver.summary()

    assert main(["verify", str(dist)]) == 1
    out = capsys.readouterr().out
    for check_name in expect_verify_issues:
        assert f"[FAIL] {check_name}" in out


def test_forged_attestation_epub_hash_still_caught_by_binding(built_release, capsys):
    """Even if an attacker updates [2] EPUB hash in ATTESTATION_SHA256.txt, BINDING catches mismatched manuscript SHA."""
    epub_path = built_release["epub"]
    dist = built_release["dist"]
    record_path = built_release["record"]
    forged_sha = "b" * 64

    def forge_embedded_sha(files: dict[str, bytes]) -> None:
        files["EPUB/content.opf"] = re.sub(
            rb'(<meta property="ink:manuscript-sha256">)[0-9a-f]{64}(</meta>)',
            rb"\g<1>" + forged_sha.encode() + rb"\g<2>",
            files["EPUB/content.opf"],
            count=1,
        )
        files["EPUB/colophon.xhtml"] = re.sub(
            rb'(<p class="hash" id="manuscript-sha256">)[0-9a-f]{64}(</p>)',
            rb"\g<1>" + forged_sha.encode() + rb"\g<2>",
            files["EPUB/colophon.xhtml"],
            count=1,
        )

    forged_epub = _repack_epub(built_release["orig_epub"], forge_embedded_sha)
    epub_path.write_bytes(forged_epub)

    # Rewrite section [2] of ATTESTATION_SHA256.txt to match the forged EPUB bytes.
    orig_epub = built_release["orig_epub"]
    updated_record = built_release["orig_record"].replace(
        f"Bytes   {len(orig_epub)}\nSHA-256 {hashlib.sha256(orig_epub).hexdigest()}",
        f"Bytes   {len(forged_epub)}\nSHA-256 {hashlib.sha256(forged_epub).hexdigest()}",
    )
    assert updated_record != built_release["orig_record"]
    record_path.write_text(updated_record, encoding="utf-8")

    ver = verify(dist)
    assert not ver.ok
    assert set(ver.issues) == {"BINDING"}
    assert "disagrees with attested text" in ver.summary()
    assert main(["verify", str(dist)]) == 1
    assert "[FAIL] BINDING" in capsys.readouterr().out


@pytest.mark.parametrize(
    "injected_path,payload,expect_audit_issue",
    [
        ("EPUB/untracked.txt", b"untracked payload\n", "MANIFEST"),
        ("extra.bin", b"\x00\x01\x02\x03", "MANIFEST"),
        ("META-INF/extra.xml", b'<?xml version="1.0" encoding="utf-8"?><extra/>', None),
        ("META-INF/extra.xml", b"<extra><unclosed>", "XML"),
    ],
    ids=[
        "epub_untracked_txt",
        "root_extra_bin",
        "meta_inf_valid_xml",
        "meta_inf_malformed_xml",
    ],
)
def test_inject_untracked_files_inside_epub(
    built_release, capsys, injected_path, payload, expect_audit_issue
):
    epub_path = built_release["epub"]
    dist = built_release["dist"]
    book = built_release["book"]

    epub_path.write_bytes(
        _repack_epub(built_release["orig_epub"], lambda f: f.__setitem__(injected_path, payload))
    )

    aud = audit(epub_path)
    if expect_audit_issue is not None:
        assert not aud.ok and expect_audit_issue in aud.issues, aud.summary()
        assert main(["audit", str(epub_path)]) == 1
        assert f"[FAIL] {expect_audit_issue}" in capsys.readouterr().out
    else:
        # Per EPUB 3 OCF, well-formed XML under META-INF/ is outside OPF manifest.
        assert "MANIFEST" not in aud.issues

    # Layer-2 verify() catches EVERY injected file (including META-INF/extra.xml) in EPUB.
    ver = verify(dist)
    assert not ver.ok
    assert "EPUB" in ver.issues
    assert main(["verify", str(dist)]) == 1
    assert "[FAIL] EPUB" in capsys.readouterr().out

    # attest() also rejects every injected file (via audit or strict payload set diff).
    with pytest.raises(ValueError):
        attest(book)


@pytest.mark.parametrize(
    "mode,target_href,delete_zip_member,remove_spine_ref,expected_audit_issues,expected_verify_issues",
    [
        # Remove manifest item for ch0001.xhtml, leaving orphan file in ZIP.
        ("orphan_chapter", "ch0001.xhtml", False, False, {"MANIFEST", "NAV"}, {"EPUB"}),
        # Remove manifest item for style.css, leaving orphan file in ZIP.
        ("orphan_css", "style.css", False, False, {"MANIFEST"}, {"EPUB"}),
        # Remove manifest item AND delete EPUB/ch0001.xhtml from ZIP (keep spine itemref).
        ("deleted_chapter_keep_spine", "ch0001.xhtml", True, False, {"MANIFEST", "NAV", "LINKS"}, {"EPUB"}),
        # Remove manifest item, spine itemref, AND delete EPUB/ch0001.xhtml from ZIP.
        ("deleted_chapter_drop_spine", "ch0001.xhtml", True, True, {"NAV", "LINKS"}, {"EPUB"}),
        # Remove manifest item, spine itemref, AND delete EPUB/colophon.xhtml -> also breaks BINDING.
        ("deleted_colophon", "colophon.xhtml", True, True, {"NAV", "LINKS"}, {"EPUB", "BINDING"}),
    ],
    ids=[
        "orphan_chapter",
        "orphan_css",
        "deleted_chapter_keep_spine",
        "deleted_chapter_drop_spine",
        "deleted_colophon",
    ],
)
def test_remove_manifest_item_from_opf(
    built_release,
    capsys,
    mode,
    target_href,
    delete_zip_member,
    remove_spine_ref,
    expected_audit_issues,
    expected_verify_issues,
):
    epub_path = built_release["epub"]
    dist = built_release["dist"]
    book = built_release["book"]

    def mutate(files: dict[str, bytes]) -> None:
        opf_text = files["EPUB/content.opf"].decode("utf-8")
        m = re.search(rf'<item id="([^"]+)" href="{re.escape(target_href)}"[^>]*/>\n?', opf_text)
        assert m is not None, f"Manifest item for {target_href} not found"
        item_id = m.group(1)
        opf_text = opf_text[: m.start()] + opf_text[m.end() :]
        if remove_spine_ref:
            opf_text = re.sub(rf'<itemref idref="{re.escape(item_id)}"[^>]*/>\n?', "", opf_text)
        files["EPUB/content.opf"] = opf_text.encode("utf-8")
        if delete_zip_member:
            del files["EPUB/" + target_href]

    epub_path.write_bytes(_repack_epub(built_release["orig_epub"], mutate))

    aud = audit(epub_path)
    assert not aud.ok, f"{mode}: audit unexpectedly passed"
    assert expected_audit_issues.issubset(aud.issues), f"{mode}: {aud.summary()}"
    assert main(["audit", str(epub_path)]) == 1
    aud_out = capsys.readouterr().out
    for check_name in expected_audit_issues:
        assert f"[FAIL] {check_name}" in aud_out

    ver = verify(dist)
    assert not ver.ok
    assert expected_verify_issues.issubset(ver.issues), f"{mode}: {ver.summary()}"
    assert main(["verify", str(dist)]) == 1
    ver_out = capsys.readouterr().out
    for check_name in expected_verify_issues:
        assert f"[FAIL] {check_name}" in ver_out

    with pytest.raises(ValueError):
        attest(book)


@pytest.mark.parametrize(
    "case,transform,match_msg",
    [
        # Path traversal escaping dist/
        (
            "traversal_epub",
            lambda txt: txt.replace("File    ../harbor-notes.epub", "File    ../../book.toml"),
            "escapes release directory",
        ),
        (
            "traversal_text",
            lambda txt: txt.replace("File    manuscript_plain.txt", "File    ../../book.toml"),
            "escapes release directory",
        ),
        (
            "traversal_sample",
            lambda txt: txt.replace("File    registration_sample.txt", "File    ../../book.toml"),
            "escapes release directory",
        ),
        # Windows backslashes in File
        (
            "backslash_epub",
            lambda txt: txt.replace("File    ../harbor-notes.epub", "File    ..\\harbor-notes.epub"),
            "Unsafe artifact path",
        ),
        (
            "backslash_text",
            lambda txt: txt.replace("File    manuscript_plain.txt", "File    sub\\manuscript_plain.txt"),
            "Unsafe artifact path",
        ),
        # Anchored / absolute paths (both POSIX root and Windows backslash drive path fail on all OSes)
        (
            "absolute_unix_path",
            lambda txt: txt.replace("File    manuscript_plain.txt", "File    /etc/passwd"),
            "Unsafe artifact path",
        ),
        (
            "absolute_windows_drive_path",
            lambda txt: txt.replace("File    manuscript_plain.txt", "File    C:\\Windows\\win.ini"),
            "Unsafe artifact path",
        ),
        # Embedded NUL byte in File (must raise ValueError consistently across Python 3.11-3.15)
        (
            "nul_byte_in_file",
            lambda txt: txt.replace("File    manuscript_plain.txt", "File    manuscript\x00plain.txt"),
            "Unsafe artifact path|null byte",
        ),
        # Malformed SHA-256 digests
        (
            "sha_short_text",
            lambda txt: re.sub(r"(?<=SHA-256 )[0-9a-f]{64}", "deadbeef", txt, count=1),
            "invalid TEXT SHA-256",
        ),
        (
            "sha_uppercase_text",
            lambda txt: re.sub(r"(?<=SHA-256 )[0-9a-f]{64}", "A" * 64, txt, count=1),
            "invalid TEXT SHA-256",
        ),
        (
            "sha_nonhex_epub",
            lambda txt: re.sub(
                r"(\[2\].*?SHA-256 )[0-9a-f]{64}",
                r"\g<1>" + ("g" * 64),
                txt,
                count=1,
                flags=re.S,
            ),
            "invalid EPUB SHA-256",
        ),
        (
            "sha_65chars_sample",
            lambda txt: re.sub(
                r"(登记抽样 / Sample.*?SHA-256 )[0-9a-f]{64}",
                r"\g<1>" + ("0" * 65),
                txt,
                count=1,
                flags=re.S,
            ),
            "invalid SAMPLE SHA-256",
        ),
        # Corrupted non-numeric byte size
        (
            "bytes_non_numeric_text",
            lambda txt: re.sub(r"Bytes   \d+", "Bytes   not-a-number", txt, count=1),
            "invalid TEXT byte size",
        ),
        (
            "bytes_float_epub",
            lambda txt: re.sub(
                r"(\[2\].*?Bytes   )\d+", r"\g<1>123.45", txt, count=1, flags=re.S
            ),
            "invalid EPUB byte size",
        ),
        # Truncated attestation files
        ("truncated_empty", lambda _txt: "", "Malformed"),
        ("truncated_before_epub", lambda txt: txt.split("[2]")[0], "missing EPUB entry"),
        (
            "truncated_mid_epub",
            lambda txt: txt.split("[2]")[0] + "[2] EPUB\nFile    ../harbor-notes.epub\n",
            "missing EPUB entry",
        ),
        ("truncated_missing_sample", lambda txt: txt.split("登记抽样 / Sample")[0], "missing SAMPLE entry"),
        ("truncated_mid_sha", lambda txt: txt[: txt.index("SHA-256 ") + 24], "Malformed"),
    ],
    ids=[
        "traversal_epub",
        "traversal_text",
        "traversal_sample",
        "backslash_epub",
        "backslash_text",
        "absolute_unix_path",
        "absolute_windows_drive_path",
        "nul_byte_in_file",
        "sha_short_text",
        "sha_uppercase_text",
        "sha_nonhex_epub",
        "sha_65chars_sample",
        "bytes_non_numeric_text",
        "bytes_float_epub",
        "truncated_empty",
        "truncated_before_epub",
        "truncated_mid_epub",
        "truncated_missing_sample",
        "truncated_mid_sha",
    ],
)
def test_tamper_attestation_record_raises_value_error(built_release, capsys, case, transform, match_msg):
    dist = built_release["dist"]
    record_path = built_release["record"]
    tampered = transform(built_release["orig_record"])
    assert tampered != built_release["orig_record"], f"{case}: transform did not alter record"
    record_path.write_text(tampered, encoding="utf-8")

    with pytest.raises(ValueError, match=match_msg):
        verify(dist)

    # CLI verify must exit 2 with a clear diagnostic on stderr.
    assert main(["verify", str(dist)]) == 2
    err = capsys.readouterr().err
    assert "inkseal:" in err and re.search(match_msg, err)


@pytest.mark.parametrize("bad_size", ["0", "-1", "99999999"])
def test_tamper_attestation_corrupted_integer_byte_size(built_release, capsys, bad_size):
    dist = built_release["dist"]
    record_path = built_release["record"]
    tampered = re.sub(
        r"(\[2\].*?Bytes   )\d+", rf"\g<1>{bad_size}", built_release["orig_record"], count=1, flags=re.S
    )
    record_path.write_text(tampered, encoding="utf-8")

    ver = verify(dist)
    assert not ver.ok
    assert set(ver.issues) == {"EPUB"}
    assert "Size mismatch" in ver.summary()

    assert main(["verify", str(dist)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL] EPUB" in out and "Size mismatch" in out


# ===========================================================================
# 3. Cross-Platform & End-to-End CLI Smoke Tests (Spaces + Non-ASCII Paths)
# ===========================================================================


def test_cli_end_to_end_spaces_and_non_ascii_paths_and_tamper(tmp_path):
    project_dir = tmp_path / "书稿 出版 目录 — Café 2026"
    neutral_cwd = tmp_path / "运行 目录 cwd"
    neutral_cwd.mkdir()
    epub_filename = "潮汐 笔记 — Café Edition.epub"

    config = _write_rich_book(project_dir, filename=epub_filename)
    epub_path = project_dir / "dist" / epub_filename
    dist_dir = project_dir / "dist"

    # 1. build (also verify default Windows/Unix stdout encoding without forcing PYTHONUTF8=1).
    res_build = _run_cli("build", config, cwd=neutral_cwd, pythonutf8=False)
    assert res_build.returncode == 0, res_build.stderr
    assert "PASS" in res_build.stdout
    assert epub_path.is_file()

    # 2. stats (table + JSON).
    res_stats = _run_cli("stats", config, cwd=neutral_cwd)
    assert res_stats.returncode == 0, res_stats.stderr
    assert "合计" in res_stats.stdout

    res_stats_json = _run_cli("stats", config, "--json", cwd=neutral_cwd)
    assert res_stats_json.returncode == 0, res_stats_json.stderr
    stats_payload = json.loads(res_stats_json.stdout)
    assert stats_payload["total"]["effective"] > 0
    assert stats_payload["manuscript_sha256"] == load(config).digest

    # 3. attest.
    res_attest = _run_cli("attest", config, "--pages", "1", "--chars-per-page", "40", cwd=neutral_cwd)
    assert res_attest.returncode == 0, res_attest.stderr
    assert "PASS" in res_attest.stdout and "SHA-256" in res_attest.stdout
    record_text = (dist_dir / "attestation" / RECORD_NAME).read_text(encoding="utf-8")
    assert f"File    ../{epub_filename}" in record_text

    # 4. audit --punctuation on clean EPUB -> exit 0.
    res_audit = _run_cli("audit", epub_path, "--punctuation", cwd=neutral_cwd)
    assert res_audit.returncode == 0, res_audit.stdout + res_audit.stderr
    assert "PASS · 0 issue(s)" in res_audit.stdout

    # 5. verify on clean dist -> exit 0.
    res_verify = _run_cli("verify", dist_dir, cwd=neutral_cwd)
    assert res_verify.returncode == 0, res_verify.stdout + res_verify.stderr
    assert "PASS · 0 issue(s)" in res_verify.stdout

    # 6. release (full one-command pipeline) -> exit 0.
    res_release = _run_cli(
        "release", config, "--punctuation", "--pages", "1", "--chars-per-page", "40", cwd=neutral_cwd
    )
    assert res_release.returncode == 0, res_release.stdout + res_release.stderr
    assert "PASS · 0 issue(s)" in res_release.stdout
    assert "SHA-256" in res_release.stdout
    assert not (neutral_cwd / "dist").exists(), "CLI must write artifacts under book root, not cwd"

    # 7. Clean EPUB returns 0, while a 1-byte tampered copy returns non-zero with clear diagnostics.
    clean_bytes = epub_path.read_bytes()

    # 7a. Raw 1-byte compressed chapter flip -> audit exits 1 ([FAIL] ZIP), verify exits 1 ([FAIL] EPUB).
    raw_flipped = _flip_compressed_member_byte(clean_bytes, "EPUB/ch0001.xhtml", offset_mode="deflate_header")
    epub_path.write_bytes(raw_flipped)

    bad_audit = _run_cli("audit", epub_path, "--punctuation", cwd=neutral_cwd)
    assert bad_audit.returncode == 1
    assert "[FAIL] ZIP" in bad_audit.stdout

    bad_verify_raw = _run_cli("verify", dist_dir, cwd=neutral_cwd)
    assert bad_verify_raw.returncode == 1
    assert "[FAIL] EPUB" in bad_verify_raw.stdout

    # 7b. Repacked 1-byte chapter text mutation -> verify exits 1 ([FAIL] EPUB), attest exits 2.
    repacked_1byte = _repack_epub(
        clean_bytes,
        lambda f: f.__setitem__("EPUB/ch0001.xhtml", f["EPUB/ch0001.xhtml"].replace(b"Alpha", b"Blpha", 1)),
    )
    epub_path.write_bytes(repacked_1byte)

    bad_verify_repacked = _run_cli("verify", dist_dir, cwd=neutral_cwd)
    assert bad_verify_repacked.returncode == 1
    assert "[FAIL] EPUB" in bad_verify_repacked.stdout
    assert "SHA-256 mismatch" in bad_verify_repacked.stdout

    bad_attest = _run_cli("attest", config, cwd=neutral_cwd)
    assert bad_attest.returncode == 2
    assert "Stale or altered EPUB" in bad_attest.stderr
