"""Publication namespaces and the built-in reader styles."""

from html import escape
from textwrap import wrap
from unicodedata import east_asian_width

MIME = b"application/epub+zip"
OPF = "http://www.idpf.org/2007/opf"
DC = "http://purl.org/dc/elements/1.1/"
CONTAINER = "urn:oasis:names:tc:opendocument:xmlns:container"
XHTML = "http://www.w3.org/1999/xhtml"
EPUB = "http://www.idpf.org/2007/ops"
NCX = "http://www.daisy.org/z3986/2005/ncx/"
SVG = "http://www.w3.org/2000/svg"
XML = '<?xml version="1.0" encoding="utf-8"?>\n'
TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".gif": "image/gif",
    ".css": "text/css",
    ".xhtml": "application/xhtml+xml",
    ".ncx": "application/x-dtbncx+xml",
}

STYLE = """
body { margin: 5% 6%; color: inherit; background: transparent; font-family: serif;
       line-height: 1.82; text-align: start; overflow-wrap: break-word; }
h1, h2, h3, h4, h5, h6 { line-height: 1.35; page-break-after: avoid; }
h1 { font-weight: normal; margin: 1.4em 0 2em; font-size: 1.8em; }
h2 { margin-top: 2em; font-size: 1.26em; }
p { orphans: 2; widows: 2; margin: .25em 0; }
.chapter > p { text-indent: 2em; }
.chapter > p:lang(en) { text-indent: 0; margin-bottom: .8em; }
a { color: inherit; text-decoration: underline; }
.plate { text-align: center; margin-top: 22%; }
.plate h1 { font-size: 2.05em; margin: .9em auto; }
.kicker { font: .85em sans-serif; letter-spacing: .12em; color: #9c492d; }
nav ol { list-style: none; padding-left: 1em; }
nav li { padding: .22em 0; }
nav a { text-decoration: none; }
hr { width: 14%; margin: 2em auto; border: 0; border-top: 1px solid; }
blockquote { margin: 1.25em 1em; padding-left: 1em; border-left: .12em solid; }
.hash, pre { white-space: pre-wrap; overflow-wrap: anywhere; word-break: break-all; }
.hash { font-size: .84em; }
img { max-width: 100%; height: auto; }
body.cover { margin: 0; text-align: center; }
.cover img { max-height: 98vh; }
.notes { margin-top: 3em; font-size: .9em; }
.notes aside { margin: .8em 0; }
.fn-ref { vertical-align: super; font: .72em sans-serif; text-decoration: none; }
.fn-back { font-family: sans-serif; padding: .2em; }
@media (prefers-color-scheme: dark) {
  .kicker { color: #edb694; }
}
"""


def _lines(text: str, maximum: int):
    # Account for mixed half- and full-width glyphs on the cover.
    words = wrap(text, maximum, break_on_hyphens=False) or [text]
    for word in words:
        line, width = "", 0
        for ch in word:
            n = 2 if east_asian_width(ch) in "WF" else 1
            if width + n > maximum:
                yield line
                line, width = "", 0
            line += ch
            width += n
        yield line


def cover_svg(title: str, author: str) -> str:
    """Vector artwork in a 2:3 frame. The type stays selectable."""
    lines = list(_lines(title, 16))
    size = min(120, 490 / len(lines))
    words = "".join(
        f'<text x="600" y="{320 + i * size * 1.12:.2f}" font-size="{size:.2f}">'
        f"{escape(line)}</text>"
        for i, line in enumerate(lines)
    )
    waves = "".join(
        f'<path d="M160 {y} Q380 {y - 80} 600 {y} T1040 {y}" />' for y in range(1190, 1460, 32)
    )
    author_size = min(48, 860 / max(1, len(author)))
    return (
        XML
        + f"""<svg xmlns="{SVG}" width="1200" height="1800" viewBox="0 0 1200 1800">
<title>{escape(title)}</title>
<rect width="1200" height="1800" fill="#122f36"/>
<rect x="64" y="64" width="1072" height="1672" fill="none" stroke="#a5b8ae" stroke-width="2"/>
<g text-anchor="middle" fill="#fff1d5" font-family="serif">
{words}
<text x="600" y="1620" font-size="{author_size}">{escape(author)}</text>
</g>
<circle cx="600" cy="1025" r="106" fill="#e2925c"/>
<g stroke="#b7c9b6" stroke-width="3" fill="none">
<path d="M290 1120 V1080 A310 310 0 0 1 910 1080 V1120"/>
{waves}
</g>
</svg>"""
    )
