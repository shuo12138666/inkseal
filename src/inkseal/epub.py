"""Compose a complete, self-contained EPUB 3 publication."""

from __future__ import annotations

import io
import os
import uuid
import zipfile
from datetime import UTC, datetime
from html import escape as esc
from pathlib import Path

from .book import Book, atomic_write, local
from .format import CONTAINER, DC, MIME, NCX, OPF, STYLE, TYPES, XML, cover_svg
from .render import Renderer, page

CONTAINER_XML = (
    XML
    + f"""<container xmlns="{CONTAINER}" version="1.0">
<rootfiles><rootfile full-path="EPUB/content.opf" media-type="application/oebps-package+xml"/>
</rootfiles></container>"""
)
PREFIX = "https://github.com/shuo12138666/inkseal/terms#"


def stamp() -> str:
    epoch = os.getenv("SOURCE_DATE_EPOCH")
    now = datetime.fromtimestamp(int(epoch), UTC) if epoch is not None else datetime.now(UTC)
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def navigation(book, uid, toc, label):
    """Produce nested XHTML and NCX trees from the very same reading order."""
    sequence = 0

    def entries(items):
        nonlocal sequence
        html, ncx = [], []
        for title, href, children in items:
            sequence += 1
            order = sequence
            sublist, subpoints = entries(children) if children else ("", "")
            html.append(f'<li><a href="{href}">{esc(title)}</a>{sublist}</li>')
            ncx.append(
                f'<navPoint id="pt{order}" playOrder="{order}">'
                f"<navLabel><text>{esc(title)}</text></navLabel>"
                f'<content src="{href}"/>{subpoints}</navPoint>'
            )
        return "<ol>" + "\n".join(html) + "</ol>", "\n".join(ncx)

    listing, points = entries(toc)
    nav = page(book, label, f'<nav epub:type="toc" id="toc"><h1>{label}</h1>{listing}</nav>')
    ncx = (
        XML
        + f"""<ncx xmlns="{NCX}" version="2005-1" xml:lang="{esc(book.language)}">
<head><meta name="dtb:uid" content="{esc(uid)}"/><meta name="dtb:depth" content="2"/>
<meta name="dtb:totalPageCount" content="0"/><meta name="dtb:maxPageNumber" content="0"/></head>
<docTitle><text>{esc(book.title)}</text></docTitle><navMap>{points}</navMap>
</ncx>"""
    )
    return nav, ncx


def package(book, uid, files, spine, modified, cover):
    meta = [
        f'<dc:identifier id="pub">{esc(uid)}</dc:identifier>',
        f"<dc:title>{esc(book.title)}</dc:title>",
        f"<dc:creator>{esc(book.author)}</dc:creator>",
        f"<dc:language>{esc(book.language)}</dc:language>",
        f'<meta property="dcterms:modified">{esc(modified)}</meta>',
        f'<meta property="ink:manuscript-sha256">{book.digest}</meta>',
    ]
    if book.copyright:
        meta.append(f"<dc:rights>{esc(book.copyright)}</dc:rights>")
    for key, value in sorted(book.metadata.items()):
        if key in ("publisher", "description", "subject", "date", "source", "contributor"):
            meta.append(f"<dc:{key}>{esc(value)}</dc:{key}>")
        else:
            meta.append(f'<meta property="ink:custom-{key}">{esc(value)}</meta>')
    ids = {file: f"item{i}" for i, file in enumerate(files, 1)}
    ids["toc.ncx"] = "ncx"
    manifest = []
    for file, item_id in ids.items():
        media = TYPES[Path(file).suffix]
        prop = {cover: ' properties="cover-image"', "nav.xhtml": ' properties="nav"'}.get(file, "")
        manifest.append(f'<item id="{item_id}" href="{file}" media-type="{media}"{prop}/>')
    refs = [f'<itemref idref="{ids[file]}"/>' for file in spine]
    return (
        XML
        + f"""<package xmlns="{OPF}" xmlns:dc="{DC}" version="3.0"
 unique-identifier="pub" prefix="ink: {PREFIX}">
<metadata>{chr(10).join(meta)}</metadata>
<manifest>{chr(10).join(manifest)}</manifest>
<spine toc="ncx">{chr(10).join(refs)}</spine>
</package>"""
    )


def publication(book: Book, modified: str) -> dict[str, bytes]:
    zh = book.language.lower().startswith("zh")
    toc_label, title_label, rights_label, number_label, pending = (
        ("目录", "扉页", "版权页", "登记号", "待登记")
        if zh
        else ("Contents", "Title page", "Colophon", "Registration", "Pending")
    )
    renderer = Renderer(book)
    identity = "\n".join((book.title, book.author, book.language, book.digest))
    uid = book.identifier or uuid.uuid5(uuid.NAMESPACE_URL, identity).urn
    files: dict[str, bytes] = {}
    spine = []

    def put(path: str, data: str | bytes):
        files[path] = data.encode("utf-8") if isinstance(data, str) else data
        if path.endswith(".xhtml"):
            spine.append(path)

    if book.cover:
        image = local(book.root, book.cover)
        ext = image.suffix.lower()
        if not TYPES.get(ext, "").startswith("image/"):
            raise ValueError("Cover must be a PNG, JPEG, GIF or SVG")
        cover = "cover" + ext
        put(cover, image.read_bytes())
    else:
        cover = "cover.svg"
        put(cover, cover_svg(book.title, book.author))

    css = STYLE
    if book.theme == "ink":
        css += "\n.kicker {color: inherit;} h1 {font-weight: bold;} body {line-height: 1.65;}\n"
    if book.css:
        css += "\n" + local(book.root, book.css).read_text(encoding="utf-8-sig")
    put("style.css", css)
    put(
        "cover.xhtml",
        page(
            book,
            book.title,
            f'<div epub:type="cover"><img src="{cover}" alt="{esc(book.title)}"/></div>',
            "cover",
        ),
    )
    put(
        "titlepage.xhtml",
        page(
            book,
            title_label,
            f'<section epub:type="titlepage" class="plate">'
            f"<h1>{esc(book.title)}</h1><p>{esc(book.author)}</p></section>",
        ),
    )
    fingerprint = "定稿文字母本" if zh else "Canonical manuscript"
    put(
        "colophon.xhtml",
        page(
            book,
            rights_label,
            f'<section epub:type="copyright-page"><h1>{rights_label}</h1>'
            f"<p>{esc(book.copyright or '© ' + book.author)}</p>"
            f"<p>{number_label} · {esc(book.registration or pending)}</p>"
            f"<h2>{fingerprint} SHA-256</h2>"
            f'<p class="hash" id="manuscript-sha256">{book.digest}</p></section>',
        ),
    )
    toc = [(title_label, "titlepage.xhtml", []), (rights_label, "colophon.xhtml", [])]
    put("nav.xhtml", "")
    for i, vol in enumerate(book.volumes, 1):
        path = f"vol{i:03}.xhtml"
        mark = f"卷 {i:02}" if zh else f"Volume {i:02}"
        put(
            path,
            page(
                book,
                vol.title,
                f'<section epub:type="part" class="plate">'
                f'<p class="kicker">{mark}</p><h1>{esc(vol.title)}</h1></section>',
            ),
        )
        chapters = []
        for ch in vol.chapters:
            file = renderer.chapters[ch.path]
            put(file, renderer.chapter(ch))
            chapters.append((ch.title, file, []))
        toc.append((vol.title, path, chapters))
    for path, name in renderer.images.items():
        put(name, path.read_bytes())
    nav, ncx = navigation(book, uid, toc, toc_label)
    files["nav.xhtml"] = nav.encode()
    put("toc.ncx", ncx)
    put("content.opf", package(book, uid, files, spine, modified, cover))
    return {
        "mimetype": MIME,
        "META-INF/container.xml": CONTAINER_XML.encode(),
        **{"EPUB/" + k: data for k, data in files.items()},
    }


def archive(files: dict[str, bytes]) -> bytes:
    """Fixed ZIP timestamps. Only the OPF modified field uses wall clock time."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as epub:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_STORED if name == "mimetype" else zipfile.ZIP_DEFLATED
            epub.writestr(info, data)
    return buffer.getvalue()


class AuditError(ValueError):
    def __init__(self, report):
        super().__init__(report.summary())
        self.report = report


def build(book: Book, *, punctuation: bool = False) -> Path:
    from .audit import audit

    data = archive(publication(book, stamp()))
    result = audit(io.BytesIO(data), punctuation=punctuation)
    if not result.ok:
        raise AuditError(result)
    atomic_write(book.output, data)
    return book.output
