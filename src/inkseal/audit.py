"""Offline, non-extracting checks for inkseal's dual-navigation EPUB profile."""

from __future__ import annotations

import posixpath
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from .format import CONTAINER, DC, EPUB, MIME, NCX, OPF, SVG, TYPES, XHTML

CHECKS = ("ZIP", "PACKAGE", "MANIFEST", "XML", "NAV", "LINKS", "FOOTNOTES")
MIMETYPE = "mimetype"
MAX_TOTAL = 256 * 1024 * 1024
MAX_MEMBER = 64 * 1024 * 1024
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
EPUB_TYPE = f"{{{EPUB}}}type"


@dataclass
class Report:
    punctuation: bool = False
    issues: dict[str, list[str]] = field(default_factory=dict)
    completed: set[str] = field(default_factory=set)

    def fail(self, check, message):
        self.issues.setdefault(check, []).append(message)

    @property
    def checks(self):
        return CHECKS + (("PUNCTUATION",) if self.punctuation else ())

    @property
    def ok(self):
        return not self.issues and self.completed.issuperset(self.checks)

    def summary(self):
        lines = []
        for name in self.checks:
            errors = self.issues.get(name, [])
            state = "FAIL" if errors else "PASS" if name in self.completed else "SKIP"
            lines.append(f"[{state}] {name}")
            lines.extend(f"       {msg}" for msg in errors[:12])
            if len(errors) > 12:
                lines.append(f"       … {len(errors) - 12} more")
        n = sum(len(v) for v in self.issues.values())
        lines.append(f"{'PASS' if self.ok else 'FAIL'} · {n} issue(s)")
        return "\n".join(lines)


def _unsafe(path: str) -> bool:
    return (
        not path
        or path.startswith("/")
        or "\\" in path
        or ":" in path
        or any(p in ("", ".", "..") for p in path.split("/"))
    )


def _read(book, report):
    data = {}
    with zipfile.ZipFile(book) as z:
        entries = z.infolist()
        if not entries or entries[0].filename != MIMETYPE:
            report.fail("ZIP", "mimetype must be first in the central directory")
        if len(entries) > 20000 or sum(i.file_size for i in entries) > MAX_TOTAL:
            raise ValueError("Archive exceeds audit limits")
        names = set()
        for i in entries:
            path = i.filename
            if path != i.orig_filename or path in names or _unsafe(path.removesuffix("/")):
                report.fail("ZIP", f"Duplicate or unsafe ZIP path: {path!r}")
            names.add(path)
            parts = set(path.casefold().split("/"))
            if parts & {".ds_store", "__pycache__", "__macosx", "thumbs.db", ".git"} or any(
                part.startswith("._") or part.endswith(".pyc") for part in parts
            ):
                report.fail("ZIP", f"Unwanted ZIP entry: {path}")
            if i.flag_bits & 1 or i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError(f"Encrypted or unsupported compression: {path}")
            if i.file_size > MAX_MEMBER:
                raise ValueError(f"Member too large: {path}")
            if i.is_dir():
                continue
            if path == MIMETYPE:
                # A central directory can omit an extra field present in the local header.
                z.fp.seek(i.header_offset)
                header = z.fp.read(30)
                if (
                    i.header_offset != 0
                    or i.extra
                    or i.compress_type != zipfile.ZIP_STORED
                    or len(header) != 30
                    or header[:4] != b"PK\x03\x04"
                    or struct.unpack_from("<H", header, 8)[0] != 0
                    or struct.unpack_from("<H", header, 28)[0] != 0
                ):
                    report.fail("ZIP", "mimetype must start at offset 0, stored, no extra field")
            data[path] = z.read(i)
        if data.get(MIMETYPE) != MIME:
            report.fail("ZIP", "Missing or invalid mimetype bytes")
    report.completed.add("ZIP")
    return data


def tag(element):
    return element.tag.rsplit("}", 1)[-1]


def identifier(element):
    return element.get("id") or element.get(XML_ID)


def _parse(name, data, report):
    try:
        # Reject entity declarations before parsing. No external DTDs are resolved.
        if b"<!ENTITY" in data.replace(b"\x00", b"").upper():
            raise ValueError("DTD entity definitions are unsupported")
        root = ET.fromstring(data)
    except (ET.ParseError, LookupError, ValueError) as e:
        report.fail("XML", f"{name}: {e}")
        return None
    ids = set()
    for e in root.iter():
        for attr in ("id", XML_ID):
            if attr in e.attrib:
                key = e.get(attr)
                if not key or re.search(r"\s", key) or key in ids:
                    report.fail("XML", f"{name}: duplicate or invalid id {key!r}")
                ids.add(key)
    ext = PurePosixPath(name).suffix.lower()
    expected = {".xhtml": f"{{{XHTML}}}html", ".svg": f"{{{SVG}}}svg", ".ncx": f"{{{NCX}}}ncx"}.get(
        ext
    )
    if expected and root.tag != expected:
        report.fail("XML", f"{name}: wrong root element or namespace")
    if ext == ".xhtml":
        if root.find(f"{{{XHTML}}}body") is None or not root.findtext(
            f"{{{XHTML}}}head/{{{XHTML}}}title"
        ):
            report.fail("XML", f"{name}: missing body or title")
    return root


def target(source, href):
    """Resolve a relative publication URL. Never fetch outside resources."""
    url = urlsplit(href)
    if url.scheme or url.netloc:
        if url.scheme in ("https", "http", "mailto", "tel", "data") or href.startswith("//"):
            return None
        raise ValueError("unsupported scheme")
    if "#" in href and not url.fragment:
        raise ValueError("empty fragment")
    path = unquote(url.path, errors="strict")
    file = posixpath.normpath(posixpath.join(posixpath.dirname(source), path)) if path else source
    if not href.strip() or _unsafe(file):
        raise ValueError("empty or escaping URL")
    return file, unquote(url.fragment, errors="strict")


def _package(files, docs, report):
    container = docs.get("META-INF/container.xml")
    roots = (
        []
        if container is None
        else container.findall(f"{{{CONTAINER}}}rootfiles/{{{CONTAINER}}}rootfile")
    )
    if len(roots) != 1 or roots[0].get("media-type") != "application/oebps-package+xml":
        report.fail("PACKAGE", "Expected one OPF in META-INF/container.xml")
        return
    name = roots[0].get("full-path", "")
    opf = docs.get(name)
    ns = {"o": OPF, "dc": DC}
    if opf is None or opf.tag != f"{{{OPF}}}package":
        report.fail("PACKAGE", f"Missing or invalid package: {name}")
        return
    if opf.get("version") != "3.0":
        report.fail("PACKAGE", "Expected OPF version 3.0")
    for key in ("title", "language", "identifier"):
        if not (opf.findtext(f"o:metadata/dc:{key}", "", ns) or "").strip():
            report.fail("PACKAGE", f"Missing dc:{key}")
    uid = opf.get("unique-identifier")
    if not uid or not any(e.get("id") == uid for e in opf.findall("o:metadata/dc:identifier", ns)):
        report.fail("PACKAGE", "Invalid unique-identifier")
    dates = opf.findall("o:metadata/o:meta[@property='dcterms:modified']", ns)
    if len(dates) != 1 or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", dates[0].text or ""):
        report.fail("PACKAGE", "Expected one UTC dcterms:modified")
    report.completed.add("PACKAGE")
    items, types, navs, covers = {}, {}, [], []
    for item in opf.findall("o:manifest/o:item", ns):
        key, href, media = item.get("id"), item.get("href", ""), item.get("media-type")
        try:
            dest = target(name, href)
            if not dest or dest[1] or not key or not media:
                raise ValueError("invalid local manifest item")
        except ValueError as e:
            report.fail("MANIFEST", f"{href!r}: {e}")
            continue
        file = dest[0]
        if key in items or file in types:
            report.fail("MANIFEST", f"Duplicate item: {key} / {file}")
        items[key], types[file] = file, media
        props = item.get("properties", "").split()
        if "nav" in props:
            navs.append(file)
        if "cover-image" in props:
            covers.append(file)
        ext = PurePosixPath(file).suffix.lower()
        if ext in TYPES and TYPES[ext] != media:
            report.fail("MANIFEST", f"Incorrect media type: {file} ({media})")
    expected = {p for p in files if p not in (name, MIMETYPE) and not p.startswith("META-INF/")}
    for file in sorted(expected - types.keys()):
        report.fail("MANIFEST", f"Unlisted resource: {file}")
    for file in sorted(types.keys() - expected):
        report.fail("MANIFEST", f"Missing or reserved resource: {file}")
    if len(covers) > 1 or any(not types[f].startswith("image/") for f in covers):
        report.fail("MANIFEST", "Invalid cover-image resource")
    spine = opf.find("o:spine", ns)
    refs = opf.findall("o:spine/o:itemref", ns)
    if not refs:
        report.fail("MANIFEST", "Empty spine")
    spine_files, seen_refs = [], set()
    for ref in refs:
        key = ref.get("idref")
        if key not in items or types[items[key]] not in (TYPES[".xhtml"], TYPES[".svg"]):
            report.fail("MANIFEST", f"Unresolved spine item: {key}")
        elif key in seen_refs:
            report.fail("MANIFEST", f"Duplicate spine item: {key}")
        else:
            seen_refs.add(key)
            if ref.get("linear", "yes") != "no":
                spine_files.append(items[key])
    report.completed.add("MANIFEST")
    nav = docs.get(navs[0]) if len(navs) == 1 else None
    toc = (
        []
        if nav is None
        else [e for e in nav.iter(f"{{{XHTML}}}nav") if "toc" in e.get(EPUB_TYPE, "").split()]
    )
    html_links = list(toc[0].iter(f"{{{XHTML}}}a")) if len(toc) == 1 else []
    if not html_links or any(not a.get("href") for a in html_links):
        report.fail("NAV", "Expected one nonempty navigation document with epub:type=toc")
    ncx_path = items.get(spine.get("toc")) if spine is not None else None
    ncx = docs.get(ncx_path)
    if (
        ncx is None
        or types[ncx_path] != TYPES[".ncx"]
        or not ncx.findall(f"{{{NCX}}}navMap/{{{NCX}}}navPoint")
    ):
        report.fail("NAV", "Missing NCX, navMap or spine toc binding")
    else:
        legacy = []
        for point in ncx.iter(f"{{{NCX}}}navPoint"):
            content = point.find(f"{{{NCX}}}content[@src]")
            if content is None:
                report.fail("NAV", f"NCX entry without target: {identifier(point)}")
            else:
                legacy.append(content.get("src"))
        if html_links:
            try:
                html_targets = [target(navs[0], a.get("href", "")) for a in html_links]
                ncx_targets = [target(ncx_path, src) for src in legacy]
                if None in html_targets or html_targets != ncx_targets:
                    report.fail("NAV", "HTML and NCX must list the same local targets in order")
                elif any(
                    types.get(p) not in (TYPES[".xhtml"], TYPES[".svg"]) for p, _ in html_targets
                ):
                    report.fail("NAV", "Navigation target is not a content document")
                else:
                    spine_pos = {file: idx for idx, file in enumerate(spine_files)}
                    prev_file, prev_idx = None, -1
                    for path, _ in html_targets:
                        idx = spine_pos.get(path)
                        if idx is None:
                            report.fail("NAV", f"Navigation target not in linear spine: {path}")
                            continue
                        if idx < prev_idx:
                            report.fail(
                                "NAV",
                                f"Spine reading order disagrees with TOC: {path} precedes {prev_file}",
                            )
                        else:
                            prev_file, prev_idx = path, idx
            except ValueError as e:
                report.fail("NAV", f"Invalid table of contents URL: {e}")
    report.completed.add("NAV")


def _punctuation(name, root, report):
    pairs = {"“": "”", "（": "）", "《": "》"}
    stack = []
    body = root.find(f"{{{XHTML}}}body")
    if body is None:
        return
    for i, ch in enumerate("".join(body.itertext()), 1):
        if ch in pairs:
            stack.append((ch, i))
        elif ch in pairs.values():
            if stack and pairs[stack[-1][0]] == ch:
                stack.pop()
            else:
                report.fail("PUNCTUATION", f"{name}:{i}: unmatched {ch}")
    for ch, i in stack:
        report.fail("PUNCTUATION", f"{name}:{i}: unclosed {ch}")


def _links(files, docs, report):
    ids = {file: {identifier(e) for e in doc.iter() if identifier(e)} for file, doc in docs.items()}
    refs, notes, backs = {}, set(), Counter()

    def check(file, url):
        try:
            dest = target(file, url)
        except ValueError as e:
            report.fail("LINKS", f"{file}: {url!r} ({e})")
            return None
        if dest:
            path, anchor = dest
            if path not in files or (anchor and anchor not in ids.get(path, set())):
                report.fail("LINKS", f"{file}: broken link {url!r}")
        return dest

    def css(file, text):
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        for url in re.finditer(
            r"""url\(\s*['"]?([^)'"]+)['"]?\s*\)|@import\s+['"]([^'"]+)""", text, re.I
        ):
            check(file, (url[1] or url[2]).strip())

    for file, data in files.items():
        if file.lower().endswith(".css"):
            css(file, data.decode("utf-8-sig"))
    for file, root in docs.items():
        if file.lower().endswith(".xhtml") and report.punctuation:
            _punctuation(file, root, report)
        # Backlinks must originate in the exact note targeted by the forward link.
        stack = [(root, None)]
        while stack:
            e, owner = stack.pop()
            key = identifier(e) or ""
            kind = e.get(EPUB_TYPE, "").split()
            classes = e.get("class", "").split()
            if "footnote" in kind or "endnote" in kind or re.fullmatch(r"fn-\d+", key):
                if not key:
                    report.fail("FOOTNOTES", f"{file}: missing note id")
                owner = (file, key)
                notes.add(owner)
            stack.extend((child, owner) for child in e)
            if tag(e) == "style":
                css(file, e.text or "")
            if "style" in e.attrib:
                css(file, e.get("style"))
            dest = None
            for attr, url in e.attrib.items():
                local_name = attr.rsplit("}", 1)[-1]
                if local_name in ("src", "href"):
                    resolved = check(file, url)
                    if local_name == "href":
                        dest = resolved
            ref = "noteref" in kind or "fn-ref" in classes or key.startswith("fn-ref-")
            back = (
                "fn-back" in classes
                or key.startswith("fn-back-")
                or "backlink" in kind
                or (owner and dest and dest[1].startswith("fn-ref-"))
            )
            if ref or back:
                if tag(e) != "a" or not dest or not dest[1] or (ref and not key):
                    report.fail("FOOTNOTES", f"{file}#{key}: invalid footnote link")
                elif ref:
                    refs[(file, key)] = dest
                elif not owner:
                    report.fail("FOOTNOTES", f"{file}#{key}: orphan backlink")
                else:
                    backs[(dest, owner)] += 1
    for ref, note in refs.items():
        if note not in notes or backs[ref, note] != 1:
            report.fail("FOOTNOTES", f"Expected one return link: {ref} ↔ {note}")
    for ref, note in backs:
        if refs.get(ref) != note:
            report.fail("FOOTNOTES", f"Misdirected backlink: {note} → {ref}")
    for note in notes - set(refs.values()):
        report.fail("FOOTNOTES", f"Unreferenced note: {note}")
    report.completed.update(("LINKS", "FOOTNOTES"))
    if report.punctuation:
        report.completed.add("PUNCTUATION")


def audit(book, punctuation=False) -> Report:
    """Inspect a path or binary stream without extracting files or following URLs."""
    report = Report(punctuation)
    try:
        files = _read(book, report)
    except (
        zipfile.BadZipFile,
        OSError,
        EOFError,
        ValueError,
        RuntimeError,
        NotImplementedError,
        struct.error,
        zlib.error,
    ) as e:
        report.fail("ZIP", str(e) or "Invalid ZIP stream")
        return report
    docs = {}
    for file, data in files.items():
        if file.lower().endswith((".xml", ".opf", ".xhtml", ".svg", ".ncx")):
            root = _parse(file, data, report)
            if root is not None:
                docs[file] = root
    report.completed.add("XML")
    _package(files, docs, report)
    try:
        _links(files, docs, report)
    except UnicodeDecodeError as e:
        report.fail("LINKS", f"Invalid stylesheet encoding: {e}")
    return report
