"""Render chapter blocks, local resources and paired endnotes as XHTML."""

from __future__ import annotations

from collections import Counter
from html import escape as esc
from itertools import groupby
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from .book import Book, local
from .format import EPUB, TYPES, XHTML, XML
from .markdown import Chapter, slug


def page(book: Book, title: str, body: str, style: str = "") -> str:
    lang = esc(book.language)
    return (
        XML
        + f"""<!DOCTYPE html>
<html xmlns="{XHTML}" xmlns:epub="{EPUB}" lang="{lang}" xml:lang="{lang}">
<head><title>{esc(title)}</title><link rel="stylesheet" href="style.css" type="text/css"/></head>
<body class="{style}">{body}</body>
</html>"""
    )


class Renderer:
    def __init__(self, book: Book):
        self.book = book
        self.chapters = {
            c.path: f"ch{i:04}.xhtml"
            for i, c in enumerate((c for v in book.volumes for c in v.chapters), 1)
        }
        self.images: dict[Path, str] = {}

    def link(self, chapter: Chapter, target: str, image: bool) -> str:
        url = urlsplit(target)
        if not target or url.netloc or url.scheme:
            if not image and url.scheme in ("https", "http", "mailto"):
                return esc(target)
            raise ValueError(f"{chapter.path.name}: unsupported URL {target}")
        if url.query:
            raise ValueError(f"Local query strings are unsupported: {target}")
        base = chapter.path.parent.relative_to(self.book.root)
        path = local(self.book.root, str(base / unquote(url.path))) if url.path else chapter.path
        if image:
            ext = path.suffix.lower()
            if not TYPES.get(ext, "").startswith("image/") or not path.is_file():
                raise ValueError(f"Missing or unsupported image: {target}")
            return self.images.setdefault(path, f"images/img{len(self.images) + 1:04}{ext}")
        if path not in self.chapters:
            raise ValueError(f"{chapter.path.name}: link leaves book: {target}")
        file = self.chapters[path] if url.path else ""
        return file + ("#" + quote(slug(unquote(url.fragment))) if url.fragment else "")

    def chapter(self, ch: Chapter) -> str:
        numbers = {key: i for i, key in enumerate(ch.notes, 1)}
        uses = Counter()

        def inline(runs):
            out = []
            for r in runs:
                value = esc(r.text)
                if r.kind == "text":
                    out.append(value)
                elif r.kind == "ref":
                    n = numbers[r.target]
                    uses[n] += 1
                    out.append(
                        f'<a id="fn-ref-{n}-{uses[n]}" class="fn-ref" '
                        f'epub:type="noteref" href="#fn-{n}">[{n}]</a>'
                    )
                elif r.kind == "image":
                    src = self.link(ch, r.target, True)
                    out.append(f'<img src="{src}" alt="{value}"/>')
                elif r.kind == "link":
                    href = self.link(ch, r.target, False)
                    out.append(f'<a href="{href}">{inline(r.children)}</a>')
                else:
                    content = inline(r.children) if r.children else value
                    out.append(f"<{r.kind}>{content}</{r.kind}>")
            return "".join(out)

        body = [
            f'<section epub:type="chapter" class="chapter">'
            f'<h1 id="{esc(ch.anchor)}">{esc(ch.title)}</h1>'
        ]
        for tag, group in groupby(ch.blocks, key=lambda b: b.kind):
            if tag in ("ol", "ul"):
                items = "".join(f"<li>{inline(b.runs)}</li>" for b in group)
                body.append(f"<{tag}>{items}</{tag}>")
                continue
            for block in group:
                attr = f' id="{esc(block.anchor)}"' if block.anchor else ""
                content = inline(block.runs)
                if tag == "blockquote":
                    content = f"<p>{content}</p>"
                if tag == "pre":
                    content = f"<code>{content}</code>"
                body.append("<hr/>" if tag == "hr" else f"<{tag}{attr}>{content}</{tag}>")
        if ch.notes:
            label = "简注" if self.book.language.startswith("zh") else "Notes"
            body.append(f'<section class="notes"><h2>{label}</h2>')
            for key, note in ch.notes.items():
                n = numbers[key]
                backs = " ".join(
                    f'<a id="fn-back-{n}-{j}" class="fn-back" href="#fn-ref-{n}-{j}" '
                    f'aria-label="↩ {n}.{j}">↩{j}</a>'
                    for j in range(1, uses[n] + 1)
                )
                body.append(
                    f'<aside epub:type="footnote" id="fn-{n}"><p>'
                    f"[{n}] {inline(note.runs)} {backs}</p></aside>"
                )
            body.append("</section>")
        body.append("</section>")
        return page(self.book, ch.title, "\n".join(body))
