"""Console entry point."""

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .attest import attest
from .audit import audit
from .book import atomic_write, load, stats_input
from .epub import build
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
        elif args.command == "attest":
            path = attest(load(args.input), chars_per_page=args.chars_per_page, pages=args.pages)
            print(f"PASS · {path}")
            print((path / "ATTESTATION_SHA256.txt").read_text(encoding="utf-8"), end="")
        else:
            result = audit(args.input, args.punctuation)
            print(result.summary())
            return 0 if result.ok else 1
    except (ValueError, OSError, OverflowError) as e:
        print(f"inkseal: {e}", file=sys.stderr)
        return 2
    return 0
