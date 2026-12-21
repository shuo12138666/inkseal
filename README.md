# inkseal

[![CI](https://github.com/shuo12138666/inkseal/actions/workflows/ci.yml/badge.svg)](https://github.com/shuo12138666/inkseal/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-1b5557)](pyproject.toml)
[![License](https://img.shields.io/badge/license-MIT-b25c36)](LICENSE)
[![Version](https://img.shields.io/badge/version-0.1.0-37424d)](CITATION.cff)

**Markdown in. A book and two verifiable fingerprints out.**

一本书，两枚指纹。定稿文字与读者下载的 EPUB 可以分别核验。

[English](#english) · [中文](#中文) · [Quickstart / 快速开始](#quickstart) · [Sample book / 原创样书](examples/sample-book/book.toml) · [Citation / 引用](CITATION.cff)

## English

Turn a folder of Chinese or English chapters into a reflowable EPUB 3. Count the reading text, prepare a first-and-last-page sample, inspect the packaged book, and verify or produce a complete release in one step. All commands run locally on Python 3.11+ with **no third-party runtime dependencies**.

A new cover changes the download. Did it change a sentence? Compare the text hash on the colophon with the hash of the UTF-8 manuscript. To verify the exact download, compare the separate EPUB hash.

## Quickstart

Run from a checkout in an activated virtual environment. 在仓库根目录、已激活的虚拟环境中运行。

```sh
python -m pip install -e .
inkseal build examples/sample-book/book.toml
inkseal stats examples/sample-book/book.toml
inkseal attest examples/sample-book/book.toml
inkseal audit examples/sample-book/dist/tide-post.epub --punctuation
inkseal verify examples/sample-book/dist/
# Or run build -> audit -> attest -> verify in one step:
inkseal release examples/sample-book/book.toml --punctuation
```

The original miniature [潮汐邮局](examples/sample-book/shore/01-window.md) has two volumes, four chapters and one note called twice. Both calls have their own return link. The book contains **234 Han characters, 7 English words and 3 number tokens**, or **244 effective units**.

| Command | Input | Result |
| --- | --- | --- |
| `build` | `book.toml` | EPUB 3 with an SVG or supplied cover, title page, colophon, volume openers, chapters, HTML navigation and NCX |
| `stats` | TOML, Markdown file or folder | Aligned volume and chapter counts, or UTF-8 JSON |
| `attest` | `book.toml` | Plain manuscript, a logical-page sample and a two-layer SHA-256 record |
| `audit` | `book.epub` | Offline PASS / FAIL report (including TOC vs spine reading order), optionally checking Chinese punctuation |
| `verify` | `dist/`, `book.toml`, or `ATTESTATION_SHA256.txt` | Independently verify `manuscript_plain.txt`, EPUB, OPF/colophon hash binding, and sample against `ATTESTATION_SHA256.txt` |
| `release` | `book.toml` | Run `build` → `audit` → `attest` → `verify` in one step so EPUB and fingerprints always stay in sync |

```sh
inkseal stats examples/sample-book --json
inkseal stats examples/sample-book/book.toml --json examples/sample-book/dist/stats.json
inkseal attest examples/sample-book/book.toml --chars-per-page 20 --pages 2
inkseal audit examples/sample-book/dist/tide-post.epub
```

`--json` alone writes a single JSON object to stdout. A directory containing `book.toml` uses that configuration. Otherwise, `stats` reads only the Markdown files directly inside it. Run `python -m inkseal` if your shell cannot find the console entry point.

## Book configuration

Paths resolve relative to `book.toml` and stay inside the book directory. Use one directory or one ordered list of chapters per volume. Directories use natural file order, so `2.md` comes before `10.md`.

```toml
[book]
title = "潮汐邮局"
author = "苇舟"
language = "zh-CN"
filename = "tide-post.epub"
theme = "paper"
# cover = "cover.png"
# css = "reader.css"
# copyright = "© 苇舟"
# registration = "..."
# identifier = "urn:uuid:..."

[metadata]
publisher = "小岬印社"
edition = "岸边初版"

[[volumes]]
title = "上卷 · 落潮"
directory = "shore"

[[volumes]]
title = "下卷 · 涨潮"
chapters = ["island/bell.md", "island/reply.md"]

[attestation]
chars_per_page = 500
pages = 30
```

- The minimum configuration needs a title, author and at least one titled volume. Defaults are `zh-CN`, `book.epub` and `paper`. Use `ink` for heavier headings. A UTF-8 stylesheet can extend the built-in CSS. Keep it self-contained.
- Supported covers and local illustrations are SVG, JPEG, PNG and GIF. Omitting the cover generates an original vector cover. A missing registration number is marked as pending.
- String metadata values for `publisher`, `description`, `subject`, `date`, `source` and `contributor` use Dublin Core. Other keys use the publication’s `ink:` vocabulary. An explicit identifier is optional.
- The first `#` heading supplies the chapter title. Without it, the file stem labels navigation and the page. Editorial text includes written headings, volume titles, visible link labels, image descriptions, code and each note once. It excludes generated labels, navigation, front matter and note markers.
- Supported Markdown includes paragraphs, ATX headings, emphasis, strong text, inline and fenced code, one-level lists, horizontal rules, line quotes, links, local images and chapter notes. Raw HTML is escaped. Tables, complex nesting and full CommonMark are outside this dialect.
- Link with `[label](other.md#heading)`. Heading IDs use lowercase words with spaces replaced by hyphens. Repeated headings gain `-1`, `-2` and so on. Define a note with `[^salt]: text` and refer to `[^salt]`. Duplicate, unused and undefined notes stop the build.

See [a repeated note](examples/sample-book/shore/02-stamp.md) and [a cross-chapter link](examples/sample-book/island/reply.md).

## Two hashes

`dist/` sits beside the configuration. `attest` builds a missing EPUB and compares an existing package with the current sources. A stale edition is rejected. Rebuild deliberately with `build` (which warns on `stderr` if an existing attestation in `dist/` becomes stale), verify any release directory anytime with `inkseal verify dist/`, or run `inkseal release book.toml` to refresh all artifacts atomically.

```text
dist/
├── tide-post.epub
└── attestation/
    ├── manuscript_plain.txt
    ├── registration_sample.txt
    └── ATTESTATION_SHA256.txt
```

| Layer | Exact bytes hashed | What may change independently |
| --- | --- | --- |
| Text | `manuscript_plain.txt`, UTF-8 without BOM, LF, one final newline | Cover, typography, metadata and ZIP compression |
| File | Every byte of the distributed EPUB | Repacking or changing the OPF timestamp can change this digest |

The record includes byte sizes, UTC and local time with an offset. Use `SOURCE_DATE_EPOCH` to fix the OPF modification time for repeatable builds in the same toolchain. ZIP timestamps are fixed. The record still reports the actual time of attestation.

Verify with Python from `dist/`.

```python
from hashlib import sha256
from pathlib import Path

for name in ("attestation/manuscript_plain.txt", "tide-post.epub"):
    data = Path(name).read_bytes()
    print(name, len(data), sha256(data).hexdigest())
```

**Counting and sampling.** One Han character, one English word or one numeric token contributes one effective unit. Latin contractions and hyphenated words stay together. A comma or point between digits stays inside the number. Punctuation outside tokens and other symbols are reported separately. `non_space` counts all non-whitespace Unicode code points. Each volume total includes its title. The sampler uses these same effective units, preserves punctuation and never splits a word. The default keeps 30 logical pages at either end, 500 units each. If the selections overlap or touch, the complete text appears once.

Hashes can be compared with a separately retained record. The local clock provides no trusted timestamp, digital signature, authorship finding or registration. Adjust the sample to the receiving office’s requirements.

## Checks

The builder validates the archive before replacing an existing book. The offline checker enforces a single-package EPUB 3 profile with both navigation formats. It checks ZIP headers and CRCs, unwanted files, container and OPF metadata, manifest coverage, spine bindings, linear spine reading order against TOC order (while ignoring non-TOC resources such as cover or nav pages), XML, per-document unique IDs, relative destinations, fragments and return links. It neither extracts files nor requests remote URLs. Limits are 20,000 entries, 64 MiB per member and 256 MiB uncompressed in total.

`--punctuation` checks matched and nested `“”`, `（）` and `《》` within each XHTML body. Review intentional exceptions. The checker targets this publishing workflow and does not implement every W3C rule. For independent conformance checks see [EPUBCheck](https://www.w3.org/publishing/epubcheck/) and the [EPUB specification](https://www.w3.org/TR/epub-33/).

Exit codes are `0` for success, `1` for a failed audit and `2` for invalid input or a command error.

## 中文

**inkseal 是一个面向中英混排书稿的本地出版工具。** 安装和核心命令见[快速开始](#quickstart)。运行时只用 Python 3.11 及以上标准库，书稿和成书留在本机。

### 编书

以[示例配置](examples/sample-book/book.toml)为起点。每卷用 `directory` 自动读取直属 Markdown 文件，或用 `chapters` 数组指定顺序。书名、作者、卷名和章节来源必填。封面可选，缺省生成 SVG。内置 `paper` 与 `ink` 两套排版，支持追加自定义 CSS，正文颜色继承阅读器设置。

`build` 输出到配置同级的 `dist/`。成书含封面、扉页、版权页、分卷页、章节、EPUB 3 导航及传统 NCX。可选登记号未填时，版权页显示“待登记”。同一条章末简注可以多次引用，各有独立的回跳入口。缺少定义、重复定义、未引用的简注和内部断链都会阻止替换旧书。

### 数字怎么读

`stats` 显示卷题、逐章、分卷小计和全书合计。加 `--json` 输出机器可读报告，后接 `.json` 路径可保存到文件。

- **有效字数**等于汉字数、英文词数和数字组数之和。英文缩合词、连字符复合词以及带小数点的数字各计一个单位。
- **非空白字符数**按 Unicode 码点计算，含标点。两种口径分栏展示。
- 卷名、原稿标题、正文、图片替代文本及每条简注计入一次。自动生成的扉页、目录、脚注序号和回跳符号不计入。段落间以空行分隔。
- 样书《潮汐邮局》上卷 120、下卷 124，合计 **244 个有效单位**，共 **306 个非空白字符**。

### 两层存证

`attest` 在 `dist/attestation/` 输出纯文本审读稿、登记抽样和双层指纹清单。版权页与审读稿绑定。更换封面或单纯重压 ZIP 时，文字母本指纹保持不变。读者下载的每一份 EPUB 可用成书包指纹单独核验。

默认按每页 500 个有效单位，取前后各 30 页。短稿完整保留一次。逻辑页与阅读器实际分页无关。封装前若检测到旧 EPUB 与当前源稿不一致，须先重新构建。

请将清单另行妥善保管。时间取自本机，指纹可用于后续比对。抽样规则可配置，具体材料以接收机构的要求为准。

### 交付前检查与一键发行

`audit` 逐项输出 PASS、FAIL 或 SKIP，失败返回非零退出码；同时核对线性 `spine` 阅读顺序与目录顺序是否一致（合理跳过封面、导航页等不参与目录排序的资源）。开启 `--punctuation` 会额外检查中文引号、全角圆括号和书名号。检查器按本工具的双导航出版要求工作，外部网址不联网验证。

重新运行 `build` 覆盖旧书后，若 `dist/attestation/ATTESTATION_SHA256.txt` 已过期，程序会在 `stderr` 给出明确提醒。你也可以随时运行 `inkseal verify dist/` 独立核对发行目录内全部文件与指纹清单是否一致，或直接运行 `inkseal release book.toml` 一次完成“**构建 → 审计 → 存证 → 最终核验**”。

## Development

```sh
python -m pip install -e ".[dev]"
pytest -v
```

The [CI workflow](.github/workflows/ci.yml) runs the suite and the four-command sample on Python 3.11, 3.12 and 3.13. The sample includes only original, fictional text. Generated editions and local environments are ignored by Git.

[MIT](LICENSE) · Shuo · Australian National University · [ORCID](https://orcid.org/0009-0008-8039-6418)
