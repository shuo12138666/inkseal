import hashlib
import json
import re
import zipfile
from dataclasses import replace
from datetime import datetime

import pytest

from inkseal.attest import attest, sample, verify
from inkseal.book import load, stats_input
from inkseal.cli import main
from inkseal.epub import build
from inkseal.stats import COLUMNS, count, page_ranges, report, table, width


def test_mixed_units_and_extensions():
    text = "海𠀀〇，don't re-enter 3.14 ５！🌙"
    assert count(text) == {
        "han": 3,
        "english": 2,
        "numbers": 2,
        "punctuation": 2,
        "effective": 7,
        "non_space": len("".join(text.split())),
        "other": 1,
    }
    assert count("Hello，海！")["non_space"] == 8
    assert count("   \n\t") == dict.fromkeys(COLUMNS, 0)


def test_totals_align_with_canonical_manuscript(book):
    data = report(book)
    assert data["total"] == count(book.plain)
    assert data["total"] == {
        "han": 234,
        "english": 7,
        "numbers": 3,
        "punctuation": 39,
        "other": 0,
        "effective": 244,
        "non_space": 306,
    }
    for vol in data["volumes"]:
        for k in COLUMNS:
            assert vol["total"][k] == vol["heading"][k] + sum(
                ch["counts"][k] for ch in vol["chapters"]
            )
    assert len({width(s) for s in table(data).splitlines()}) == 1
    assert not any(mark in book.plain for mark in ("#", "**", "[^", "`", ".md", ">"))
    assert book.plain.count("遇浪就化") == 1


def test_stats_input_types_and_json(config, tmp_path, capsys):
    path = config.parent / "shore/01-window.md"
    assert report(stats_input(path))["total"]["effective"] == 46
    assert report(stats_input(path.parent))["total"]["effective"] == 116
    assert stats_input(config.parent) == load(config)
    assert main(["stats", str(config), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == report(load(config))
    out = tmp_path / "count.json"
    assert main(["stats", str(config), "--json", str(out)]) == 0
    assert json.loads(out.read_bytes()) == payload


def test_logical_pages_and_selection():
    text = "甲，乙。“潮水”\nlow tide! 丙丁"
    pages = [text[a:b] for a, b in page_ranges(text, 2)]
    assert "".join(pages) == text
    assert len(pages) == 4 and pages[1].startswith("“")
    assert all(count(p)["effective"] == 2 for p in pages)
    assert pages[2] == "low tide! "
    short = sample(text, 2, 2)
    assert short.count(text) == 1 and "完整保留" in short
    selected = sample(text, 2, 1)
    assert "甲，乙。" in selected and "丙丁" in selected
    assert "low tide" not in selected and "潮水" not in selected
    assert "Page 1" in selected and "Page 4" in selected


@pytest.mark.parametrize("n", [0, -2, 1.1, True])
def test_bad_page_size(n):
    with pytest.raises(ValueError):
        sample("甲", n, 1)
    with pytest.raises(ValueError):
        sample("乙", 1, n)


def test_default_thirty_each_end():
    text = "甲" * 15000 + "乙" * 500 + "丙" * 15000
    out = sample(text, 500, 30)
    assert "乙" not in out
    assert out.count("甲") == out.count("丙") == 15000
    assert "Page 31]" not in out and "Page 32]" in out
    assert sample("甲" * 30000, 500, 30).count("甲") == 30000


def test_fingerprints_round_trip(book):
    out = attest(book)
    plain = (out / "manuscript_plain.txt").read_bytes()
    assert plain == book.plain.encode() and b"\r" not in plain
    record = (out / "ATTESTATION_SHA256.txt").read_text(encoding="utf-8")
    for data in (plain, book.output.read_bytes()):
        assert f"Bytes   {len(data)}\nSHA-256 {hashlib.sha256(data).hexdigest()}" in record
    times = re.findall(r"^(?:UTC|Local)\s+(\S+)", record, flags=re.M)
    assert len(times) == 2 and datetime.fromisoformat(times[0]) == datetime.fromisoformat(times[1])
    with zipfile.ZipFile(book.output) as z:
        assert book.digest.encode() in z.read("EPUB/colophon.xhtml")
    assert (out / "registration_sample.txt").read_bytes().endswith(plain)


def test_repack_and_theme_change(book, epub):
    old = epub.read_bytes()
    with zipfile.ZipFile(epub) as z:
        files = {n: z.read(n) for n in z.namelist()}
    with zipfile.ZipFile(epub, "w", zipfile.ZIP_STORED) as z:
        for n, b in files.items():
            z.writestr(n, b)
    assert epub.read_bytes() != old
    record = (attest(book) / "ATTESTATION_SHA256.txt").read_text(encoding="utf-8")
    assert hashlib.sha256(epub.read_bytes()).hexdigest() in record
    assert book.digest in record
    other = replace(book, theme="ink")
    assert other.digest == book.digest
    assert build(other).read_bytes() != old


def test_stale_book_cannot_be_attested(config, book, epub):
    out = attest(book)
    previous = (out / "ATTESTATION_SHA256.txt").read_bytes()
    with (config.parent / "island/reply.md").open("a", encoding="utf-8") as f:
        f.write("\n\n潮落。")
    changed = load(config)
    assert changed.digest != book.digest
    with pytest.raises(ValueError, match="Stale"):
        attest(changed)
    assert (out / "ATTESTATION_SHA256.txt").read_bytes() == previous


def test_sample_overrides(book):
    out = attest(book, pages=1, chars_per_page=10)
    selection = (out / "registration_sample.txt").read_text(encoding="utf-8")
    assert "Page 1]" in selection and "Page 25]" in selection
    assert "Page 2]" not in selection


def test_verify_and_stale_warning_after_rebuild(config, capsys):
    assert main(["build", str(config)]) == 0
    assert main(["attest", str(config)]) == 0
    capsys.readouterr()

    dist = config.parent / "dist"
    assert verify(dist).ok
    assert verify(config).ok
    assert verify(dist / "attestation" / "ATTESTATION_SHA256.txt").ok
    assert main(["verify", str(dist)]) == 0
    assert "PASS · 0 issue(s)" in capsys.readouterr().out

    # Edit manuscript and rebuild without re-running attest.
    with (config.parent / "island/reply.md").open("a", encoding="utf-8") as f:
        f.write("\n\n灯塔又亮了一次。")
    assert main(["build", str(config)]) == 0
    captured = capsys.readouterr()
    assert "PASS" in captured.out
    assert "WARN" in captured.err and "stale" in captured.err

    stale_res = verify(dist)
    assert not stale_res.ok
    assert "EPUB" in stale_res.issues
    assert "BINDING" in stale_res.issues
    assert main(["verify", str(dist)]) == 1
    assert "[FAIL] EPUB" in capsys.readouterr().out

    # One-command release refreshes build, audit, attestation, and verification.
    assert main(["release", str(config), "--punctuation"]) == 0
    rel_out = capsys.readouterr().out
    assert "PASS · 0 issue(s)" in rel_out
    assert "SHA-256" in rel_out
    assert verify(dist).ok


def test_verify_tampering_and_legacy_record(book):
    out = attest(book)
    dist = book.output.parent
    record_path = out / "ATTESTATION_SHA256.txt"
    original_record = record_path.read_text(encoding="utf-8")

    # Legacy v0.1.0 records lacked a SHA-256 line under Sample; size check still succeeds.
    lines = original_record.splitlines(keepends=True)
    legacy = "".join(
        line
        for i, line in enumerate(lines)
        if not (i > 0 and "registration_sample.txt" in "".join(lines[max(0, i - 2) : i]) and line.startswith("SHA-256 "))
    )
    record_path.write_text(legacy, encoding="utf-8")
    assert verify(dist).ok

    # Restore full record and verify tampering detection on sample and text.
    record_path.write_text(original_record, encoding="utf-8")
    sample_path = out / "registration_sample.txt"
    sample_bytes = sample_path.read_bytes()
    sample_path.write_bytes(sample_bytes + b"!")
    res = verify(dist)
    assert not res.ok and set(res.issues) == {"SAMPLE"}
    sample_path.write_bytes(sample_bytes)

    plain_path = out / "manuscript_plain.txt"
    plain_path.write_bytes(plain_path.read_bytes() + b"!")
    res = verify(dist)
    assert not res.ok and {"TEXT", "BINDING"}.issubset(res.issues)


def test_release_punctuation_failure_keeps_previous_good_release(config, capsys):
    assert main(["release", str(config), "--punctuation"]) == 0
    capsys.readouterr()
    dist = config.parent / "dist"
    good_epub = (dist / "tide-post.epub").read_bytes()
    good_record = (dist / "attestation" / "ATTESTATION_SHA256.txt").read_bytes()

    with (config.parent / "shore/01-window.md").open("a", encoding="utf-8") as f:
        f.write("\n\n“未闭合引号")

    assert main(["release", str(config), "--punctuation"]) == 1
    out = capsys.readouterr().out
    assert "[FAIL] PUNCTUATION" in out
    assert (dist / "tide-post.epub").read_bytes() == good_epub
    assert (dist / "attestation" / "ATTESTATION_SHA256.txt").read_bytes() == good_record
    assert verify(dist).ok
