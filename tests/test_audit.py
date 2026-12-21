import io
import struct
import warnings
import zipfile

import pytest

from inkseal.audit import audit
from inkseal.cli import main
from inkseal.epub import archive
from inkseal.format import MIME


@pytest.fixture
def files(epub):
    with zipfile.ZipFile(epub) as z:
        return {p: z.read(p) for p in z.namelist()}


def check(files, punctuation=False):
    return audit(io.BytesIO(archive(files)), punctuation=punctuation)


def edit(files, path, before, after):
    path = "EPUB/" + path
    assert before.encode() in files[path]
    files[path] = files[path].replace(before.encode(), after.encode(), 1)


@pytest.mark.parametrize(
    "entry",
    [
        ".DS_Store",
        "EPUB/__pycache__/tmp.pyc",
        "__MACOSX/._book",
        "../escape",
        "EPUB/../x",
        "/file",
        "E:/bad",
    ],
)
def test_zip_junk_and_unsafe_paths(files, entry):
    files[entry] = b"junk"
    assert "ZIP" in check(files).issues


def test_raw_windows_separator(files):
    # On Windows ZipInfo normalizes backslashes during creation and reading.
    files["EPUB/bad"] = b"junk"
    raw = archive(files).replace(b"EPUB/bad", b"EPUB\\bad")
    assert "ZIP" in audit(io.BytesIO(raw)).issues


@pytest.mark.parametrize(
    "mode", ["wrong", "compressed", "extra", "late", "duplicate", "prepended", "local-extra"]
)
def test_mimetype_layout(files, mode):
    buffer = io.BytesIO()
    info = zipfile.ZipInfo("mimetype")
    if mode == "compressed":
        info.compress_type = zipfile.ZIP_DEFLATED
    if mode == "extra":
        info.extra = struct.pack("<HH", 55, 0)
    with zipfile.ZipFile(buffer, "w") as z:
        if mode == "late":
            z.writestr("file", b"")
        z.writestr(info, MIME + (b"\n" if mode == "wrong" else b""))
        if mode == "duplicate":
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                z.writestr("mimetype", MIME)
        for p, data in files.items():
            if p != "mimetype":
                z.writestr(p, data)
    data = buffer.getvalue()
    if mode == "prepended":
        data = b"junk" + data
    if mode == "local-extra":
        data = data[:28] + b"\x01\x00" + data[30:]
    assert "ZIP" in audit(io.BytesIO(data)).issues


@pytest.mark.parametrize(
    "path,old,new,issue",
    [
        ("content.opf", 'unique-identifier="pub"', 'unique-identifier="bad"', "PACKAGE"),
        ("content.opf", "dcterms:modified", "x:modified", "PACKAGE"),
        ("content.opf", 'idref="item3"', 'idref="absent"', "MANIFEST"),
        ("content.opf", 'href="style.css"', 'href="cover.svg"', "MANIFEST"),
        ("content.opf", 'properties="nav"', "", "NAV"),
        ("content.opf", 'toc="ncx"', 'toc="invalid"', "NAV"),
        ("content.opf", "text/css", "image/png", "MANIFEST"),
        ("toc.ncx", 'src="titlepage.xhtml"', 'src="titlepage.xhtml#absent"', "LINKS"),
        ("nav.xhtml", 'href="ch0002.xhtml"', 'href="ghost.xhtml"', "LINKS"),
        ("nav.xhtml", 'href="ch0002.xhtml"', 'href="ch0001.xhtml"', "NAV"),
        ("nav.xhtml", 'href="ch0002.xhtml"', "", "NAV"),
        ("toc.ncx", 'src="ch0002.xhtml"', 'src="ch0003.xhtml"', "NAV"),
        ("ch0004.xhtml", 'href="ch0001.xhtml"', 'href="ch0001.xhtml#"', "LINKS"),
        ("nav.xhtml", 'epub:type="toc"', 'epub:type="landmarks"', "NAV"),
        ("cover.xhtml", 'src="cover.svg"', 'src="absent.png"', "LINKS"),
        ("ch0001.xhtml", "</body>", "", "XML"),
        ("ch0001.xhtml", "<body ", '<body id="dup" ', "SECOND_DUP"),
        ("ch0002.xhtml", 'href="#fn-1"', 'href="#oops"', "FOOTNOTES"),
        ("ch0002.xhtml", 'href="#fn-ref-1-2"', 'href="#fn-ref-1-1"', "FOOTNOTES"),
        ("ch0002.xhtml", 'href="#fn-ref-1-1"', "", "FOOTNOTES"),
        ("ch0002.xhtml", 'id="fn-back-1-1"', 'id="fn-back-1-2"', "XML"),
        ("ch0004.xhtml", 'href="ch0001.xhtml"', 'href="../../outside.xhtml"', "LINKS"),
        ("ch0004.xhtml", 'href="ch0001.xhtml"', 'href="ch0001.xhtml#unknown"', "LINKS"),
        ("style.css", "body {", "body { background-image: url(missing.png);", "LINKS"),
    ],
)
def test_damage(files, path, old, new, issue):
    edit(files, path, old, new)
    if issue == "SECOND_DUP":
        edit(files, path, "<p>", '<p id="dup">')
        issue = "XML"
    result = check(files)
    assert not result.ok and issue in result.issues, result.summary()


def test_backlink_misdirection_with_valid_target(files):
    edit(files, "ch0002.xhtml", 'href="#fn-ref-1-2"', 'href="#fn-ref-1-1"')
    assert set(check(files).issues) == {"FOOTNOTES"}


def test_removed_and_extra_resources(files):
    del files["EPUB/cover.svg"]
    files["EPUB/orphan.txt"] = b"extra"
    result = check(files)
    assert "MANIFEST" in result.issues
    assert "cover.svg" in result.summary() and "orphan.txt" in result.summary()


@pytest.mark.parametrize("file", ["META-INF/container.xml", "EPUB/content.opf", "mimetype"])
def test_missing_structure(files, file):
    del files[file]
    assert not check(files).ok


@pytest.mark.parametrize("mark", ["“", "”", "（", "）", "《", "》", "（《）》"])
def test_opt_in_punctuation(files, mark):
    edit(files, "ch0001.xhtml", "</body>", mark + "</body>")
    assert check(files).ok
    assert "PUNCTUATION" in check(files, True).issues


def test_bad_zip_and_cli_exit(tmp_path, capsys):
    p = tmp_path / "bad.epub"
    p.write_bytes(b"bad")
    assert main(["audit", str(p)]) == 1
    assert "[FAIL] ZIP" in capsys.readouterr().out
    assert main(["build", str(tmp_path / "missing.toml")]) == 2


def test_malformed_or_external_entity_is_rejected(files):
    files["EPUB/ch0001.xhtml"] = b'<!DOCTYPE html [<!ENTITY x "hi">]><html/>'
    assert "XML" in check(files).issues


def test_swapped_spine_chapters_detected(files):
    opf = files["EPUB/content.opf"].decode("utf-8")
    # Locate the last two itemrefs (ch0003 and ch0004) and swap them in spine only.
    import re

    refs = re.findall(r'<itemref idref="[^"]+"/>', opf)
    assert len(refs) >= 2
    pair = refs[-2] + "\n" + refs[-1]
    swapped = refs[-1] + "\n" + refs[-2]
    assert pair in opf
    files["EPUB/content.opf"] = opf.replace(pair, swapped, 1).encode("utf-8")
    result = check(files)
    assert not result.ok
    assert set(result.issues) == {"NAV"}
    assert "Spine reading order disagrees with TOC" in result.summary()


def test_duplicate_spine_itemref_and_nonlinear_toc_target(files):
    import re

    opf = files["EPUB/content.opf"].decode("utf-8")
    refs = re.findall(r'<itemref idref="[^"]+"/>', opf)
    dup = dict(files)
    dup["EPUB/content.opf"] = opf.replace(refs[-1], refs[-1] + "\n" + refs[-1], 1).encode("utf-8")
    assert "MANIFEST" in check(dup).issues

    nonlin = dict(files)
    nonlin["EPUB/content.opf"] = opf.replace(
        refs[-1], refs[-1].replace("/>", ' linear="no"/>'), 1
    ).encode("utf-8")
    res = check(nonlin)
    assert not res.ok and "NAV" in res.issues
    assert "not in linear spine" in res.summary()


def test_same_file_fragment_toc_entries_pass_spine_order(files):
    # Adding a second TOC link pointing to a heading anchor inside the same chapter stays monotonic.
    ch1 = files["EPUB/ch0001.xhtml"].decode("utf-8")
    assert 'id="sec-extra"' not in ch1
    files["EPUB/ch0001.xhtml"] = ch1.replace("</h1>", '</h1><p id="sec-extra">注</p>', 1).encode(
        "utf-8"
    )
    edit(
        files,
        "nav.xhtml",
        '<li><a href="ch0001.xhtml">',
        '<li><a href="ch0001.xhtml">前段</a></li><li><a href="ch0001.xhtml#sec-extra">',
    )
    edit(
        files,
        "toc.ncx",
        '<content src="ch0001.xhtml"/>',
        '<content src="ch0001.xhtml"/></navPoint>'
        '<navPoint id="pt_extra" playOrder="99"><navLabel><text>前段</text></navLabel>'
        '<content src="ch0001.xhtml#sec-extra"/>',
    )
    res = check(files)
    assert res.ok, res.summary()
