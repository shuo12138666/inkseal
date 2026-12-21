"""Console entry point."""

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .attest import attest, stale_attestation_notice, verify
from .audit import audit
from .book import atomic_write, load, stats_input
from .epub import AuditError, build
from .stats import report, table


def parser():
    root = argparse.ArgumentParser(
        prog="inkseal", description="Local Markdown publishing · 本地出版"
    )
    root.add_argument("--version", action="version", version=f"inkseal {__version__}")
    commands = root.add_subparsers(required=True, dest="command")

    build_cmd = commands.add_parser("build", help="Build and preflight an EPUB 3 book")
    build_cmd.add_argument("input", type=Path, metavar="book.toml")

    stats_cmd = commands.add_parser("stats", help="Count Chinese and English manuscript units")
    stats_cmd.add_argument("input", type=Path, metavar="INPUT")
    stats_cmd.add_argument(
        "--json",
        nargs="?",
        const="-",
        metavar="REPORT.json",
        help="write JSON to stdout or to the specified .json file",
    )

    attest_cmd = commands.add_parser("attest", help="Sample text and fingerprint both layers")
    attest_cmd.add_argument("input", type=Path, metavar="book.toml")
    attest_cmd.add_argument("--pages", type=int, help="pages from each end (default 30)")
    attest_cmd.add_argument(
        "--chars-per-page", type=int, help="units per logical page (default 500)"
    )

    audit_cmd = commands.add_parser("audit", help="Check package structure, links and notes")
    audit_cmd.add_argument("input", type=Path, metavar="book.epub")
    audit_cmd.add_argument(
        "--punctuation", action="store_true", help="check Chinese paired punctuation"
    )

    verify_cmd = commands.add_parser(
        "verify", help="Verify a release directory against ATTESTATION_SHA256.txt"
    )
    verify_cmd.add_argument("input", type=Path, metavar="DIST_OR_RECORD")

    release_cmd = commands.add_parser(
        "release", help="Build, audit, attest, and verify a complete release in one step"
    )
    release_cmd.add_argument("input", type=Path, metavar="book.toml")
    release_cmd.add_argument(
        "--punctuation", action="store_true", help="check Chinese paired punctuation"
    )
    release_cmd.add_argument("--pages", type=int, help="pages from each end (default 30)")
    release_cmd.add_argument(
        "--chars-per-page", type=int, help="units per logical page (default 500)"
    )
    return root


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8")
    try:
        if args.command == "stats":
            data = report(stats_input(args.input))
            if args.json is None:
                print(table(data))
            else:
                payload = json.dumps(data, ensure_ascii=False, indent=2)
                if args.json == "-":
                    print(payload)
                else:
                    path = Path(args.json)
                    if path.suffix.lower() != ".json":
                        raise ValueError("Use .json for the report filename")
                    atomic_write(path, (payload + "\n").encode("utf-8"))
                    print(f"JSON · {path}")
        elif args.command == "build":
            book = load(args.input)
            path = build(book)
            print(f"PASS · {book.title} · {path} ({path.stat().st_size} bytes)")
            print(f"Text SHA-256 · {book.digest}")
            notice = stale_attestation_notice(book)
            if notice:
                print(notice, file=sys.stderr)
        elif args.command == "attest":
            path = attest(load(args.input), chars_per_page=args.chars_per_page, pages=args.pages)
            print(f"PASS · {path}")
            print((path / "ATTESTATION_SHA256.txt").read_text(encoding="utf-8"), end="")
        elif args.command == "verify":
            result = verify(args.input)
            print(result.summary())
            return 0 if result.ok else 1
        elif args.command == "release":
            book = load(args.input)
            try:
                epub_path = build(book, punctuation=args.punctuation)
            except AuditError as e:
                print(e.report.summary())
                return 1
            audit_res = audit(epub_path, punctuation=args.punctuation)
            if not audit_res.ok:
                print(audit_res.summary())
                return 1
            att_dir = attest(
                book, chars_per_page=args.chars_per_page, pages=args.pages
            )
            ver_res = verify(att_dir)
            print(f"PASS · {book.title} · {epub_path} ({epub_path.stat().st_size} bytes)")
            print(audit_res.summary())
            print(ver_res.summary())
            if not ver_res.ok:
                return 1
            print((att_dir / "ATTESTATION_SHA256.txt").read_text(encoding="utf-8"), end="")
        else:
            result = audit(args.input, args.punctuation)
            print(result.summary())
            return 0 if result.ok else 1
    except (ValueError, OSError, OverflowError) as e:
        print(f"inkseal: {e}", file=sys.stderr)
        return 2
    return 0
