import hashlib
import re
import struct
import xml.etree.ElementTree as ET
import zipfile

import pytest

from inkseal.audit import audit
from inkseal.book import load
from inkseal.epub import build
from inkseal.format import DC, EPUB, MIME, NCX, OPF, SVG, XHTML


def test_zip_and_structure(epub, book):
    assert epub.name == "tide-post.epub"
    data = epub.read_bytes()
    assert data[:4] == b"PK\x03\x04"
    assert struct.unpack_from("<H", data, 8) == (0,)
    assert struct.unpack_from("<H", data, 28) == (0,)
    assert data[30:38] == b"mimetype" and data[38:58] == MIME
    with zipfile.ZipFile(epub) as z:
        first = z.infolist()[0]
        assert first.filename == "mimetype" and first.extra == b""
        assert first.compress_type == zipfile.ZIP_STORED
        assert z.read("mimetype") == MIME
        opf = ET.fromstring(z.read("EPUB/content.opf"))
        assert opf.get("version") == "3.0"
        assert opf.findtext(f".//{{{DC}}}title") == book.title
        assert opf.findtext(f".//{{{DC}}}creator") == book.author
        assert opf.findtext(f".//{{{OPF}}}meta[@property='ink:custom-edition']") == "岸边初版"
        refs = {e.get("id"): e.get("href") for e in opf.iter(f"{{{OPF}}}item")}
        assert set(z.namelist()) == {
            "mimetype",
            "META-INF/container.xml",
            "EPUB/content.opf",
            *("EPUB/" + s for s in refs.values()),
        }
        spine = [refs[e.get("idref")] for e in opf.iter(f"{{{OPF}}}itemref")]
        assert spine == [
            s + ".xhtml"
            for s in (
                "cover",
                "titlepage",
                "colophon",
                "nav",
                "vol001",
                "ch0001",
                "ch0002",
                "vol002",
                "ch0003",
                "ch0004",
            )
        ]
        assert ET.fromstring(z.read("EPUB/cover.svg")).tag == f"{{{SVG}}}svg"
        colophon = z.read("EPUB/colophon.xhtml").decode()
        assert hashlib.sha256(book.plain.encode()).hexdigest() in colophon
        assert "待登记" in colophon and book.copyright in colophon
        assert b"prefers-color-scheme" in z.read("EPUB/style.css")


def test_toc_and_repeated_note_edges(epub):
    with zipfile.ZipFile(epub) as z:
        nav = ET.fromstring(z.read("EPUB/nav.xhtml"))
        ncx = ET.fromstring(z.read("EPUB/toc.ncx"))
        links = [e.get("href") for e in nav.iter(f"{{{XHTML}}}a")]
        assert links == [e.get("src") for e in ncx.iter(f"{{{NCX}}}content")]
        assert links[-1] == "ch0004.xhtml" and len(links) == 8
        ch = ET.fromstring(z.read("EPUB/ch0002.xhtml"))
        notes = [e for e in ch.iter() if e.get(f"{{{EPUB}}}type") == "footnote"]
        links = {e.get("id"): e.get("href") for e in ch.iter(f"{{{XHTML}}}a")}
        assert len(notes) == 1 and links == {
            "fn-ref-1-1": "#fn-1",
            "fn-ref-1-2": "#fn-1",
            "fn-back-1-1": "#fn-ref-1-1",
            "fn-back-1-2": "#fn-ref-1-2",
        }
        assert b"ch0003.xhtml#%" in z.read("EPUB/ch0004.xhtml")
    assert audit(epub, punctuation=True).ok


def test_cover_css_escaping_and_registration(config):
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"><circle r="4"/></svg>'
    (config.parent / "art.svg").write_text(svg)
    (config.parent / "custom.css").write_text("p { margin: 2em; }")
    cfg = config.read_text(encoding="utf-8").replace(
        "[book]", '[book]\ncover="art.svg"\ncss="custom.css"\nregistration="A & B"'
    )
    config.write_text(
        cfg.replace("潮汐邮局", "A < B & C").replace("paper", "ink"), encoding="utf-8"
    )
    ch = config.parent / "shore/01-window.md"
    ch.write_text(ch.read_text(encoding="utf-8") + "\n![A & B](../art.svg)\n", encoding="utf-8")
    with zipfile.ZipFile(build(load(config))) as z:
        assert z.read("EPUB/cover.svg") == svg.encode()
        assert z.read("EPUB/images/img0001.svg") == svg.encode()
        assert b"A &lt; B &amp; C" in z.read("EPUB/titlepage.xhtml")
        assert b"A &amp; B" in z.read("EPUB/colophon.xhtml")
        assert b"p { margin: 2em; }" in z.read("EPUB/style.css")


def test_reproducible_at_fixed_epoch(book, monkeypatch):
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1704067200")
    first = build(book).read_bytes()
    assert build(book).read_bytes() == first
    with zipfile.ZipFile(book.output) as z:
        assert b"2024-01-01T00:00:00Z" in z.read("EPUB/content.opf")


def test_directory_natural_order(config):
    root = config.parent / "shore"
    (root / "10-leaf.md").write_bytes((root / "01-window.md").read_bytes())
    (root / "2-leaf.md").write_bytes((root / "01-window.md").read_bytes())
    paths = [c.path.name for c in load(config).volumes[0].chapters]
    assert paths.index("2-leaf.md") < paths.index("10-leaf.md")


@pytest.mark.parametrize(
    "bad",
    [
        'filename = "../bad.epub"',
        'cover = "../art.png"',
        'language = "en US"',
        'theme = "typo"',
        'unknown = "x"',
        'css = "absent.css"',
    ],
)
def test_invalid_settings(config, bad):
    cfg = config.read_text(encoding="utf-8")
    key = bad.split()[0]
    cfg = re.sub(f"^{key} = .*", "", cfg, flags=re.M)
    config.write_text(cfg.replace("[book]", "[book]\n" + bad), encoding="utf-8")
    with pytest.raises(ValueError):
        load(config)


@pytest.mark.parametrize(
    "suffix",
    [
        "[^missing]",
        "[^unused]: note",
        "```\nabc",
        "[x](unknown.md)",
        "[x](#absent)",
        "![x](../gone.png)",
        "[x](file:///other)",
        "[^a]\n\n[^a]: A\n[^a]: B",
    ],
)
def test_failed_rebuild_preserves_previous_file(config, epub, suffix):
    before = epub.read_bytes()
    with (config.parent / "shore/01-window.md").open("a", encoding="utf-8") as f:
        f.write("\n\n" + suffix)
    with pytest.raises(ValueError):
        build(load(config))
    assert epub.read_bytes() == before
