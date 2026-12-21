"""One token definition for reports and logical sample pages."""

import re
import unicodedata as ud

from .book import Book, positive

HAN = (
    r"[\u3007\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    r"\U00020000-\U0002A6DF\U0002A700-\U0002EE5F\U0002F800-\U0002FA1F"
    r"\U00030000-\U0003347F]"
)
TOKEN = re.compile(
    rf"(?P<han>{HAN})|(?P<english>[a-zA-Z]+(?:['’\-][a-zA-Z]+)*)"
    r"|(?P<numbers>\d+(?:[.,]\d+)*)|(?P<unit>\S)"
)
COLUMNS = ("han", "english", "numbers", "punctuation", "other", "effective", "non_space")


def tokens(text: str):
    for match in TOKEN.finditer(text):
        kind = match.lastgroup
        if kind == "unit":
            kind = "punctuation" if ud.category(match[0]).startswith("P") else "other"
        yield kind, match


def count(text: str) -> dict[str, int]:
    """Punctuation inside a word or a number belongs to that token."""
    result = dict.fromkeys(COLUMNS, 0)
    for kind, match in tokens(text):
        result[kind] += 1
        result["non_space"] += len(match[0])
    result["effective"] = result["han"] + result["english"] + result["numbers"]
    return result


def page_ranges(text: str, size: int) -> list[tuple[int, int]]:
    """Return contiguous slices. No split inside a word or after an opening quote."""
    positive(size)
    cuts, seen = [0], 0
    for kind, match in tokens(text):
        if kind not in ("han", "english", "numbers"):
            continue
        if seen and seen % size == 0:
            i = match.start()
            while i > cuts[-1] and ud.category(text[i - 1]) in ("Ps", "Pi"):
                i -= 1
            cuts.append(i)
        seen += 1
    return list(zip(cuts, cuts[1:] + [len(text)], strict=True))


def report(book: Book) -> dict:
    volumes = []
    total = dict.fromkeys(COLUMNS, 0)
    for volume in book.volumes:
        heading = count(volume.title)
        subtotal = heading.copy()
        chapters = []
        for chapter in volume.chapters:
            values = count(chapter.plain)
            chapters.append({"title": chapter.title, "counts": values})
            for k in COLUMNS:
                subtotal[k] += values[k]
        volumes.append(
            {"title": volume.title, "heading": heading, "chapters": chapters, "total": subtotal}
        )
        for k in COLUMNS:
            total[k] += subtotal[k]
    return {
        "title": book.title,
        "volumes": volumes,
        "total": total,
        "manuscript_sha256": book.digest,
    }


def width(s: str) -> int:
    return sum(0 if ud.combining(c) else 2 if ud.east_asian_width(c) in "FW" else 1 for c in s)


def table(data: dict) -> str:
    rows = [["卷 / 章", "汉字", "English", "数字", "标点", "其他", "有效", "非空白"]]

    def add(label, values):
        rows.append([label, *(str(values[k]) for k in COLUMNS)])

    for vol in data["volumes"]:
        if vol["title"]:
            add(vol["title"] + " · 卷题", vol["heading"])
        for chapter in vol["chapters"]:
            add("  " + chapter["title"], chapter["counts"])
        if vol["title"]:
            add("  卷计", vol["total"])
    add("合计", data["total"])
    sizes = [max(map(width, column)) for column in zip(*rows, strict=True)]
    lines = []
    for i, row in enumerate(rows):
        if i in (1, len(rows) - 1):
            lines.append("─" * (sum(sizes) + 2 * (len(sizes) - 1)))
        cells = []
        for col, s in enumerate(row):
            pad = " " * (sizes[col] - width(s))
            cells.append(pad + s if col else s + pad)
        lines.append("  ".join(cells))
    return "\n".join(lines)
