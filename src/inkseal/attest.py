"""Bind the canonical UTF-8 text to an actual, verified distribution file."""

from __future__ import annotations

import hashlib
import io
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from .audit import audit
from .book import Book, atomic_write, local, positive
from .epub import build, publication
from .format import OPF, XHTML
from .stats import page_ranges

VERIFY_CHECKS = ("TEXT", "EPUB", "BINDING", "SAMPLE")
RECORD_NAME = "ATTESTATION_SHA256.txt"
_HEX64 = re.compile(r"^[0-9a-f]{64}$")


@dataclass
class VerifyReport:
    record: Path
    details: dict[str, str] = field(default_factory=dict)
    issues: dict[str, list[str]] = field(default_factory=dict)
    completed: set[str] = field(default_factory=set)

    def fail(self, check: str, message: str) -> None:
        self.issues.setdefault(check, []).append(message)

    @property
    def ok(self) -> bool:
        return not self.issues and self.completed.issuperset(VERIFY_CHECKS)

    def summary(self) -> str:
        lines = []
        for name in VERIFY_CHECKS:
            errors = self.issues.get(name, [])
            state = "FAIL" if errors else "PASS" if name in self.completed else "SKIP"
            detail = self.details.get(name, "")
            suffix = f"  {detail}" if detail else ""
            lines.append(f"[{state}] {name}{suffix}")
            lines.extend(f"       {msg}" for msg in errors)
        n = sum(len(v) for v in self.issues.values())
        lines.append(f"{'PASS' if self.ok else 'FAIL'} · {n} issue(s)")
        return "\n".join(lines)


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
SHA-256 {hashlib.sha256(excerpt).hexdigest()}

时间来自本机系统时钟。Local clock, no trusted timestamp or digital signature.
"""
    out = local(book.root, "dist/attestation")
    atomic_write(out / "manuscript_plain.txt", plain)
    atomic_write(out / "registration_sample.txt", excerpt)
    atomic_write(out / RECORD_NAME, record.encode("utf-8"))
    return out


def _resolve_record(target: Path) -> Path:
    path = target.resolve()
    if path.is_file():
        if path.name == RECORD_NAME:
            return path
        if path.suffix.lower() == ".toml":
            candidate = path.parent / "dist" / "attestation" / RECORD_NAME
            if candidate.is_file():
                return candidate
            raise ValueError(f"No attestation record found at {candidate}")
        raise ValueError(f"Expected a dist/ directory, book.toml, or {RECORD_NAME}: {target}")
    if path.is_dir():
        for candidate in (
            path / RECORD_NAME,
            path / "attestation" / RECORD_NAME,
            path / "dist" / "attestation" / RECORD_NAME,
        ):
            if candidate.is_file():
                return candidate
        raise ValueError(f"No {RECORD_NAME} found under {path}")
    raise ValueError(f"Path does not exist: {target}")


def _parse_record(text: str) -> dict[str, dict[str, str]]:
    sections: dict[str, dict[str, str]] = {}
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("[1]"):
            current = "TEXT"
            sections[current] = {}
        elif line.startswith("[2]"):
            current = "EPUB"
            sections[current] = {}
        elif line.startswith("登记抽样 / Sample"):
            current = "SAMPLE"
            sections[current] = {}
        elif current is not None:
            for key in ("File", "Bytes", "SHA-256"):
                if line.startswith(key + " "):
                    sections[current][key] = line[len(key) :].strip()
                    break
    for key in ("TEXT", "EPUB", "SAMPLE"):
        if key not in sections or "File" not in sections[key] or "Bytes" not in sections[key]:
            raise ValueError(f"Malformed {RECORD_NAME}: missing {key} entry")
    for key in ("TEXT", "EPUB"):
        digest = sections[key].get("SHA-256", "")
        if not _HEX64.fullmatch(digest):
            raise ValueError(f"Malformed {RECORD_NAME}: invalid {key} SHA-256")
    if "SHA-256" in sections["SAMPLE"] and not _HEX64.fullmatch(sections["SAMPLE"]["SHA-256"]):
        raise ValueError(f"Malformed {RECORD_NAME}: invalid SAMPLE SHA-256")
    return sections


def _resolve_artifact(record_dir: Path, dist_root: Path, rel: str) -> Path:
    if not rel or "\x00" in rel or Path(rel).anchor or "\\" in rel:
        raise ValueError(f"Unsafe artifact path in {RECORD_NAME}: {rel!r}")
    resolved = (record_dir / rel).resolve()
    if not resolved.is_relative_to(dist_root):
        raise ValueError(f"Artifact path escapes release directory: {rel!r}")
    return resolved


def _check_file(
    report: VerifyReport,
    section: str,
    entry: dict[str, str],
    record_dir: Path,
    dist_root: Path,
) -> bytes | None:
    rel = entry["File"]
    try:
        expected_size = int(entry["Bytes"])
    except ValueError as e:
        raise ValueError(f"Malformed {RECORD_NAME}: invalid {section} byte size") from e
    expected_sha = entry.get("SHA-256")
    target = _resolve_artifact(record_dir, dist_root, rel)
    label = target.name
    if not target.is_file():
        report.details[section] = label
        report.fail(section, f"Missing file: {target}")
        report.completed.add(section)
        return None
    data = target.read_bytes()
    actual_sha = hashlib.sha256(data).hexdigest()
    report.details[section] = f"{label} ({len(data)} bytes)"
    if len(data) != expected_size:
        report.fail(section, f"Size mismatch: recorded {expected_size} bytes, actual {len(data)} bytes")
    if expected_sha is not None and actual_sha != expected_sha:
        report.fail(
            section,
            f"SHA-256 mismatch: recorded {expected_sha[:16]}…, actual {actual_sha[:16]}…",
        )
    report.completed.add(section)
    return data


def _check_binding(
    report: VerifyReport,
    epub_bytes: bytes | None,
    recorded_text_sha: str,
    actual_text_sha: str | None,
) -> None:
    if epub_bytes is None:
        report.fail("BINDING", "Cannot verify EPUB binding because EPUB file is missing")
        report.completed.add("BINDING")
        return
    try:
        with zipfile.ZipFile(io.BytesIO(epub_bytes)) as z:
            opf_sha = None
            if "EPUB/content.opf" in z.namelist():
                opf_root = ET.fromstring(z.read("EPUB/content.opf"))
                opf_sha = (
                    opf_root.findtext(
                        f"{{{OPF}}}metadata/{{{OPF}}}meta[@property='ink:manuscript-sha256']"
                    )
                    or ""
                ).strip()
            colophon_sha = None
            if "EPUB/colophon.xhtml" in z.namelist():
                col_root = ET.fromstring(z.read("EPUB/colophon.xhtml"))
                for elem in col_root.iter(f"{{{XHTML}}}p"):
                    if elem.get("id") == "manuscript-sha256":
                        colophon_sha = (elem.text or "").strip()
                        break
    except (
        zipfile.BadZipFile,
        ET.ParseError,
        OSError,
        EOFError,
        ValueError,
        LookupError,
        RuntimeError,
        NotImplementedError,
        struct.error,
        zlib.error,
    ) as e:
        report.fail("BINDING", f"Unable to inspect EPUB metadata: {e}")
        report.completed.add("BINDING")
        return

    if not opf_sha or not colophon_sha:
        report.fail("BINDING", "Missing ink:manuscript-sha256 in OPF or colophon")
    elif opf_sha != colophon_sha:
        report.fail(
            "BINDING",
            f"EPUB OPF ({opf_sha[:16]}…) disagrees with colophon ({colophon_sha[:16]}…)",
        )
    elif opf_sha != recorded_text_sha:
        report.fail(
            "BINDING",
            f"EPUB embedded manuscript SHA-256 ({opf_sha[:16]}…) "
            f"disagrees with attested text ({recorded_text_sha[:16]}…)",
        )
    elif actual_text_sha is not None and opf_sha != actual_text_sha:
        report.fail(
            "BINDING",
            f"EPUB embedded manuscript SHA-256 ({opf_sha[:16]}…) "
            f"disagrees with manuscript_plain.txt on disk ({actual_text_sha[:16]}…)",
        )
    else:
        report.details["BINDING"] = "EPUB OPF & colophon match canonical text SHA-256"
    report.completed.add("BINDING")


def verify(target: Path) -> VerifyReport:
    """Verify an existing release directory or ATTESTATION_SHA256.txt against files on disk."""
    record_path = _resolve_record(target)
    record_dir = record_path.parent
    dist_root = record_dir.parent if record_dir.name == "attestation" else record_dir
    sections = _parse_record(record_path.read_text(encoding="utf-8-sig"))
    report = VerifyReport(record=record_path)
    text_bytes = _check_file(report, "TEXT", sections["TEXT"], record_dir, dist_root)
    epub_bytes = _check_file(report, "EPUB", sections["EPUB"], record_dir, dist_root)
    actual_text_sha = hashlib.sha256(text_bytes).hexdigest() if text_bytes is not None else None
    _check_binding(report, epub_bytes, sections["TEXT"]["SHA-256"], actual_text_sha)
    _check_file(report, "SAMPLE", sections["SAMPLE"], record_dir, dist_root)
    return report


def stale_attestation_notice(book: Book) -> str | None:
    """Return a warning message if an existing attestation in dist/ no longer matches the build."""
    record_path = local(book.root, "dist/attestation") / RECORD_NAME
    if not record_path.is_file():
        return None
    try:
        res = verify(record_path)
    except ValueError:
        return (
            f"WARN · Existing attestation at {record_path} could not be verified. "
            "Run `inkseal attest` or `inkseal release` to refresh it."
        )
    if not res.ok:
        return (
            f"WARN · Existing attestation at {record_path} is now stale and does not match "
            "the newly built EPUB. Run `inkseal attest` or `inkseal release` before distributing."
        )
    return None
