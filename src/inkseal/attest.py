"""Bind the canonical UTF-8 text to an actual, verified distribution file."""

from __future__ import annotations

import hashlib
import io
import xml.etree.ElementTree as ET
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from .audit import audit
from .book import Book, atomic_write, local, positive
from .epub import build, publication
from .format import OPF
from .stats import page_ranges


def sample(text: str, size: int, pages: int) -> str:
    """Keep the whole manuscript once when the head and tail touch or overlap."""
    positive(pages)
    spans = page_ranges(text, size)
    n = len(spans)
    header = f"登记抽样 / Registration sample · {n} 页 · {size} units/page · {pages} + {pages}\n"
    if n <= 2 * pages:
        return header + "短稿完整保留，不重复抽取 / Full text, no overlap\n\n" + text
    chunks = [header]
    for index in [*range(pages), *range(n - pages, n)]:
        if index == n - pages:
            chunks.append(f"[… 省略 {n - 2 * pages} 页 / pages omitted …]")
        left, right = spans[index]
        chunks.append(f"[第 {index + 1} 页 / Page {index + 1}]\n{text[left:right]}")
    return "\n\n".join(chunks)


def _verified_bytes(book: Book) -> bytes:
    if not book.output.exists():
        build(book)
    data = book.output.read_bytes()
    result = audit(io.BytesIO(data))
    if not result.ok:
        raise ValueError(result.summary())
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        opf = "EPUB/content.opf"
        if opf not in z.namelist():
            raise ValueError("Not an inkseal package. Run build first.")
        root = ET.fromstring(z.read(opf))
        modified = root.findtext(f"{{{OPF}}}metadata/{{{OPF}}}meta[@property='dcterms:modified']")
        # Compare payloads, not ZIP encoding. A stale, edited or unrelated
        # EPUB must never receive a certificate for today's manuscript.
        expected = publication(book, modified)
        if set(expected) != {i.filename for i in z.infolist() if not i.is_dir()} or any(
            z.read(k) != v for k, v in expected.items()
        ):
            raise ValueError("Stale or altered EPUB. Run inkseal build again before attest.")
    return data


def attest(book: Book, *, chars_per_page=None, pages=None) -> Path:
    size = positive(book.chars_per_page if chars_per_page is None else chars_per_page)
    n = positive(book.pages if pages is None else pages)
    epub = _verified_bytes(book)
    text = book.plain
    plain = text.encode("utf-8")
    excerpt = sample(text, size, n).encode("utf-8")
    now = datetime.now(UTC)
    record = f"""inkseal · 双层指纹 / Dual SHA-256
UTC    {now.isoformat(timespec="seconds")}
Local  {now.astimezone().isoformat(timespec="seconds")}

[1] 定稿文字母本 / Canonical text · UTF-8 LF
File    manuscript_plain.txt
Bytes   {len(plain)}
SHA-256 {hashlib.sha256(plain).hexdigest()}

[2] 当前 EPUB 成书包 / Distribution file
File    ../{book.filename}
Bytes   {len(epub)}
SHA-256 {hashlib.sha256(epub).hexdigest()}

登记抽样 / Sample · {size} units/page · first {n} + last {n}
File    registration_sample.txt
Bytes   {len(excerpt)}

时间来自本机系统时钟。Local clock, no trusted timestamp or digital signature.
"""
    out = local(book.root, "dist/attestation")
    atomic_write(out / "manuscript_plain.txt", plain)
    atomic_write(out / "registration_sample.txt", excerpt)
    atomic_write(out / "ATTESTATION_SHA256.txt", record.encode("utf-8"))
    return out
