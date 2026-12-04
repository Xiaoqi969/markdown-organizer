#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared helpers for the markdown-organizer scripts.

Contents
  * read_text / sha256_file        - read-only file access with encoding fallback
  * scan_markdown                   - bounded, root-confined directory walk
  * parse_document                  - tested Markdown tokenizer (links, headings,
                                     reference definitions, front matter)
  * anchor maps                     - GFM / Obsidian / CommonMark anchor rules

Everything here is read-only: no function opens a file for writing and no
function creates temporary files. Markdown content is treated as inert data;
nothing in a document is ever executed or interpreted as an instruction.

This is a tokenizer, not a full CommonMark parser. Known limitations are
documented in references/link-validation.md.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

DEFAULT_EXTENSIONS: Tuple[str, ...] = (".md", ".markdown", ".mdown", ".mkd")

DEFAULT_EXCLUDES = frozenset(
    {
        ".git", ".hg", ".svn", ".bzr",
        "node_modules", "bower_components", "vendor",
        "dist", "build", "out", "target", ".next", ".nuxt",
        ".venv", "venv", "env", "site-packages", "__pycache__",
        ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox",
        ".gradle", ".terraform", ".cache", ".idea", ".vscode",
    }
)

# Filename / front-matter tokens that only ever count as *clues* about status.
STATUS_TOKENS = (
    "final", "draft", "archive", "archived", "backup", "copy", "old", "new",
    "wip", "tmp", "temp", "deprecated", "candidate", "release", "latest",
    "定稿", "草稿", "归档", "备份", "副本", "旧", "新", "候选", "废弃", "历史", "最终",
)
STATUS_FRONTMATTER_KEYS = (
    "status", "state", "stage", "phase", "version", "rev", "revision",
    "状态", "阶段", "版本",
)

DIALECTS = ("commonmark", "gfm", "obsidian")

_REPARSE_POINT = 0x400
_GFM_PUNCT = set("!\"#$%&'()*+,./:;<=>?@[\\]^`{|}~")
_ESCAPABLE = set("\\`*_{}[]()#+-.!|<>~\"'")


# --------------------------------------------------------------------------
# data types
# --------------------------------------------------------------------------
@dataclass
class Link:
    kind: str            # inline | image | reference | autolink | html | wikilink | embed | literal
    target: str          # destination exactly as written (not URL-decoded)
    label: str           # link text / alt text / reference label / tag name
    line: int            # 1-based line in the file
    raw: str             # source snippet
    title: str = ""
    def_line: int = 0    # reference usages: line of the matching definition
    def_label: str = ""  # reference usages: normalized label


@dataclass
class Heading:
    level: int
    text: str
    line: int
    explicit_id: str = ""


@dataclass
class Definition:
    label: str
    target: str
    line: int
    title: str = ""


@dataclass
class Document:
    front_matter: Optional[dict] = None
    headings: List[Heading] = field(default_factory=list)
    links: List[Link] = field(default_factory=list)
    definitions: Dict[str, Definition] = field(default_factory=dict)
    unused_definitions: List[Definition] = field(default_factory=list)
    undefined_references: List[Link] = field(default_factory=list)
    explicit_ids: set = field(default_factory=set)
    notes: List[str] = field(default_factory=list)
    line_count: int = 0
    encoding: str = ""
    encoding_warning: str = ""
    wikilink_count: int = 0


@dataclass
class ScanItem:
    path: str
    rel: str          # POSIX-style path relative to root
    size: int
    mtime: float


@dataclass
class ScanResult:
    files: List[ScanItem] = field(default_factory=list)
    skipped: List[Tuple[str, str]] = field(default_factory=list)  # (rel, reason)
    dirs_scanned: int = 0
    max_depth_reached: int = 0
    truncated: bool = False
    truncation_reason: str = ""
    ignored_non_markdown: int = 0


# --------------------------------------------------------------------------
# filesystem helpers (read-only)
# --------------------------------------------------------------------------
def read_text(path: str, encoding: str = "utf-8") -> Tuple[str, str, str, bool]:
    """Return (text, encoding_used, warning, had_bom)."""
    with open(path, "rb") as fh:
        data = fh.read()
    had_bom = data.startswith(b"\xef\xbb\xbf")
    if had_bom:
        data = data[3:]
    for enc in (encoding, "gb18030"):
        try:
            return data.decode(enc), enc, "", had_bom
        except UnicodeDecodeError:
            continue
    return (
        data.decode(encoding, errors="replace"),
        f"{encoding}(replace)",
        "decode-fallback: undecodable bytes replaced",
        had_bom,
    )


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_within(root: str, candidate: str) -> bool:
    """True when candidate resolves inside root (case-insensitive on Windows)."""
    root_n = os.path.normcase(os.path.realpath(root))
    cand_n = os.path.normcase(os.path.realpath(candidate))
    return cand_n == root_n or cand_n.startswith(root_n + os.sep)


def link_target(path: str) -> Optional[str]:
    """Return the resolved target if path is a symlink / junction / reparse point."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return os.path.realpath(path)
    if getattr(st, "st_file_attributes", 0) & _REPARSE_POINT:
        return os.path.realpath(path)
    return None


def to_posix_rel(root: str, path: str) -> str:
    rel = os.path.relpath(path, root)
    return rel.replace(os.sep, "/")


def scan_markdown(
    root: str,
    *,
    extensions: Sequence[str] = DEFAULT_EXTENSIONS,
    exclude_dirs: Sequence[str] = (),
    max_files: int = 5000,
    max_depth: int = 12,
    time_limit: float = 120.0,
    follow_links: bool = False,
) -> ScanResult:
    """Bounded walk that never leaves root and never reads file contents.

    Containment of symlinks / junctions is decided by file identity
    (st_dev, st_ino) collected from the root subtree, not by comparing path
    strings: resolved link targets can come back in device-path form, which
    makes string prefix tests unreliable. Anything that cannot be proven to
    live inside the root is skipped, never followed.
    """
    result = ScanResult()
    exts = {e.lower() for e in extensions}
    excludes = {e.lower() for e in exclude_dirs}
    deadline = time.monotonic() + max(0.0, time_limit)
    root = os.path.abspath(root)
    dir_ids: set = set()
    file_ids: set = set()
    link_walked: set = set()
    state = {"stop": False}

    def note_truncation(reason: str) -> None:
        result.truncated = True
        result.truncation_reason = result.truncation_reason or reason

    def add_file(path: str, rel: str) -> None:
        try:
            st = os.stat(path)
        except OSError as exc:
            result.skipped.append((rel, f"unreadable-file: {exc.strerror or exc}"))
            return
        if len(result.files) >= max_files:
            note_truncation(f"max-files>{max_files}")
            result.skipped.append((rel, "max-files-exceeded"))
            state["stop"] = True
            return
        file_ids.add((st.st_dev, st.st_ino))
        result.files.append(ScanItem(path, rel, st.st_size, st.st_mtime))

    def walk(start: str, start_depth: int, pending: List[Tuple[str, str, int]]) -> None:
        stack: List[Tuple[str, int]] = [(start, start_depth)]
        while stack and not state["stop"]:
            current, depth = stack.pop()
            result.dirs_scanned += 1
            result.max_depth_reached = max(result.max_depth_reached, depth)
            if depth > max_depth:
                note_truncation(f"max-depth>{max_depth}")
                result.skipped.append((to_posix_rel(root, current), "max-depth-exceeded"))
                continue
            try:
                st = os.stat(current)
                dir_ids.add((st.st_dev, st.st_ino))
            except OSError as exc:
                result.skipped.append(
                    (to_posix_rel(root, current), f"unreadable-dir: {exc.strerror or exc}")
                )
                continue
            try:
                entries = sorted(os.scandir(current), key=lambda e: e.name)
            except OSError as exc:
                result.skipped.append(
                    (to_posix_rel(root, current), f"unreadable-dir: {exc.strerror or exc}")
                )
                continue

            for entry in entries:
                if state["stop"]:
                    break
                if time.monotonic() > deadline:
                    note_truncation("time-limit")
                    state["stop"] = True
                    break
                path = entry.path
                rel = to_posix_rel(root, path)
                if link_target(path) is not None:
                    pending.append((path, rel, depth + 1))
                    if not follow_links:
                        result.skipped.append((rel, "symlink-or-junction"))
                    continue
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                    is_file = entry.is_file(follow_symlinks=False)
                except OSError as exc:
                    result.skipped.append((rel, f"unreadable-entry: {exc.strerror or exc}"))
                    continue
                if is_dir:
                    if entry.name.lower() in excludes:
                        result.skipped.append((rel, "excluded-dir"))
                        continue
                    stack.append((path, depth + 1))
                elif is_file:
                    if os.path.splitext(entry.name)[1].lower() not in exts:
                        result.ignored_non_markdown += 1
                        continue
                    add_file(path, rel)
                else:
                    result.skipped.append((rel, "not-a-regular-file"))

    pending: List[Tuple[str, str, int]] = []
    walk(root, 0, pending)

    if follow_links:
        queue = list(pending)
        while queue and not state["stop"]:
            path, rel, depth = queue.pop(0)
            if time.monotonic() > deadline:
                note_truncation("time-limit")
                state["stop"] = True
                break
            try:
                st = os.stat(path)
            except OSError as exc:
                result.skipped.append((rel, f"unreadable-link: {exc.strerror or exc}"))
                continue
            ident = (st.st_dev, st.st_ino)
            if stat.S_ISDIR(st.st_mode):
                if ident not in dir_ids:
                    result.skipped.append((rel, "link-target-outside-root"))
                    continue
                if ident in link_walked:
                    result.skipped.append((rel, "link-target-already-covered"))
                    continue
                link_walked.add(ident)
                walk(path, depth, queue)
            elif stat.S_ISREG(st.st_mode):
                if ident not in file_ids:
                    result.skipped.append((rel, "link-target-outside-root"))
                    continue
                if os.path.splitext(path)[1].lower() not in exts:
                    result.ignored_non_markdown += 1
                    continue
                add_file(path, rel)
            else:
                result.skipped.append((rel, "not-a-regular-file"))

    result.files.sort(key=lambda item: item.rel)
    result.skipped.sort()
    return result


# --------------------------------------------------------------------------
# tokenizer
# --------------------------------------------------------------------------
FENCE_RE = re.compile(r"^(?P<indent> {0,3})(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
ATX_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(?P<text>.*?))?[ \t]*$")
SETEXT_RE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
LIST_RE = re.compile(r"^ {0,3}(?:[-*+]|\d{1,9}[.)])[ \t]+")
DEF_RE = re.compile(
    r"^ {0,3}\[(?P<label>(?:[^\[\]\\]|\\.){0,999})\]:[ \t]*"
    r"(?P<dest><(?:[^<>\\]|\\.)*>|(?:[^\s\\]|\\.)+)"
    r"(?:[ \t]+(?P<title>\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|\((?:[^)\\]|\\.)*\)))?"
    r"[ \t]*$"
)
EXPLICIT_ID_RE = re.compile(r"\{#([A-Za-z0-9_.:\-]+)\}[ \t]*$")
HTML_ID_RE = re.compile(
    r"\b(?:id|name)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.IGNORECASE
)
HTML_TAG_RE = re.compile(
    r"<(img|a|link|source|video|audio|iframe|embed|object)\b([^>]*)>", re.IGNORECASE
)
ATTR_RE = re.compile(
    r"\b(src|href|poster|data)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))",
    re.IGNORECASE,
)
AUTOLINK_RE = re.compile(r"<([A-Za-z][A-Za-z0-9+.\-]{1,31}:[^<>\s]*)>")
EMAIL_AUTOLINK_RE = re.compile(r"<([^<>\s@]+@[^<>\s@]+\.[^<>\s@]+)>")
WIKI_RE = re.compile(r"(!?)\[\[([^\[\]\n]*)\]\]")
GFM_URL_RE = re.compile(r"(?<![A-Za-z0-9@._\-/])(https?://[^\s<>\"']+)")
GFM_WWW_RE = re.compile(r"(?<![A-Za-z0-9@._\-/])(www\.[^\s<>\"']+)")


def normalize_label(label: str) -> str:
    return re.sub(r"\s+", " ", label.strip()).casefold()


def unescape(text: str) -> str:
    """Resolve CommonMark backslash escapes."""
    out: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "\\" and i + 1 < n and text[i + 1] in _ESCAPABLE:
            out.append(text[i + 1])
            i += 2
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _indent_width(line: str) -> int:
    width = 0
    for ch in line:
        if ch == " ":
            width += 1
        elif ch == "\t":
            width += 4 - (width % 4)
        else:
            break
    return width


def _mask_escapes(s: str) -> str:
    out = list(s)
    i = 0
    n = len(s)
    while i < n - 1:
        if s[i] == "\\" and s[i + 1] in _ESCAPABLE:
            out[i] = "\x01"
            out[i + 1] = "\x02"
            i += 2
        else:
            i += 1
    return "".join(out)


def _mask_code_spans(s: str) -> str:
    out = list(s)
    i = 0
    n = len(s)
    while i < n:
        if s[i] != "`":
            i += 1
            continue
        j = i
        while j < n and s[j] == "`":
            j += 1
        run = j - i
        k = j
        close = -1
        while k < n:
            if s[k] == "`":
                m = k
                while m < n and s[m] == "`":
                    m += 1
                if m - k == run:
                    close = k
                    break
                k = m
            else:
                k += 1
        if close >= 0:
            for p in range(i, close + run):
                out[p] = " "
            i = close + run
        else:
            i = j
    return "".join(out)


def _parse_inline_dest(masked: str, orig: str, k: int):
    """Parse `(dest "title")` starting at index k (just after the paren)."""
    n = len(masked)
    while k < n and masked[k] in " \t":
        k += 1
    if k >= n:
        return None
    if masked[k] == "<":
        end = masked.find(">", k + 1)
        if end < 0:
            return None
        dest = orig[k + 1:end]
        k = end + 1
    else:
        dstart = k
        depth = 0
        while k < n:
            ch = masked[k]
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    break
                depth -= 1
            elif ch in " \t":
                break
            k += 1
        if k >= n or depth != 0:
            return None
        dest = orig[dstart:k]
    while k < n and masked[k] in " \t":
        k += 1
    title = ""
    if k < n and masked[k] in "\"'(":
        close = ")" if masked[k] == "(" else masked[k]
        end = masked.find(close, k + 1)
        if end < 0:
            return None
        title = orig[k + 1:end]
        k = end + 1
        while k < n and masked[k] in " \t":
            k += 1
    if k >= n or masked[k] != ")":
        return None
    return dest, title, k


def _trim_url(url: str) -> str:
    while url and url[-1] in "?!.,:;*_~'\"":
        url = url[:-1]
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1]
    return url


def _scan_inline(
    orig: str,
    masked: str,
    lineno: int,
    dialect: str,
    doc: Document,
    ref_usages: list,
    shortcuts: list,
) -> None:
    n = len(masked)
    used = [False] * n

    def mark(a: int, b: int) -> None:
        for p in range(max(0, a), min(n, b)):
            used[p] = True

    # 1) Obsidian wikilinks / embeds
    for m in WIKI_RE.finditer(masked):
        if any(used[p] for p in range(m.start(), m.end())):
            continue
        mark(m.start(), m.end())
        doc.wikilink_count += 1
        if dialect != "obsidian":
            continue
        body = orig[m.start(2):m.end(2)]
        target = body
        label = body
        if "|" in body:
            target, label = body.split("|", 1)
        doc.links.append(
            Link(
                "embed" if m.group(1) == "!" else "wikilink",
                target.strip(),
                label.strip(),
                lineno,
                orig[m.start():m.end()],
            )
        )

    # 2) inline links, images, reference usages, shortcut candidates
    i = 0
    while i < n:
        if masked[i] != "[" or used[i]:
            i += 1
            continue
        is_image = i > 0 and masked[i - 1] == "!" and not used[i - 1]
        start = i - 1 if is_image else i
        depth = 1
        j = i + 1
        while j < n and depth:
            if masked[j] == "[":
                depth += 1
            elif masked[j] == "]":
                depth -= 1
            j += 1
        if depth:
            i += 1
            continue
        label_end = j - 1
        label = orig[i + 1:label_end]
        after = j

        if after < n and masked[after] == "(":
            parsed = _parse_inline_dest(masked, orig, after + 1)
            if parsed:
                dest, title, end_idx = parsed
                doc.links.append(
                    Link(
                        "image" if is_image else "inline",
                        dest,
                        label,
                        lineno,
                        orig[start:end_idx + 1],
                        title,
                    )
                )
                mark(start, end_idx + 1)
                i = end_idx + 1
                continue
            i += 1
            continue

        if after < n and masked[after] == "[":
            end = masked.find("]", after + 1)
            if end > after:
                ref = orig[after + 1:end]
                if not ref.strip():
                    ref = label
                if not ref.startswith("^"):
                    ref_usages.append(
                        (lineno, label, ref, orig[start:end + 1], is_image)
                    )
                mark(start, end + 1)
                i = end + 1
                continue
            i += 1
            continue

        if label.strip() and not label.startswith("^"):
            shortcuts.append((lineno, label, orig[start:label_end + 1], is_image))
        i = label_end + 1

    # 3) raw HTML src/href
    for m in HTML_TAG_RE.finditer(masked):
        if any(used[p] for p in range(m.start(), m.end())):
            continue
        mark(m.start(), m.end())
        attrs = orig[m.start(2):m.end(2)]
        for am in ATTR_RE.finditer(attrs):
            value = am.group(2) or am.group(3) or am.group(4) or ""
            if not value:
                continue
            doc.links.append(
                Link(
                    "html",
                    value,
                    m.group(1).lower(),
                    lineno,
                    orig[m.start():m.end()],
                    am.group(1).lower(),
                )
            )

    # 4) autolinks
    for regex in (AUTOLINK_RE, EMAIL_AUTOLINK_RE):
        for m in regex.finditer(masked):
            if any(used[p] for p in range(m.start(), m.end())):
                continue
            mark(m.start(), m.end())
            doc.links.append(
                Link("autolink", orig[m.start(1):m.end(1)], "", lineno, orig[m.start():m.end()])
            )

    # 5) GFM literal autolinks
    if dialect == "gfm":
        for regex in (GFM_URL_RE, GFM_WWW_RE):
            for m in regex.finditer(masked):
                if any(used[p] for p in range(m.start(), m.end())):
                    continue
                url = _trim_url(orig[m.start():m.end()])
                if len(url) < 8:
                    continue
                mark(m.start(), m.start() + len(url))
                doc.links.append(Link("literal", url, "", lineno, url))

    # 6) explicit HTML anchors
    for m in HTML_ID_RE.finditer(masked):
        value = m.group(1) or m.group(2) or m.group(3) or ""
        if value:
            doc.explicit_ids.add(value)


def parse_document(text: str, dialect: str = "commonmark") -> Document:
    """Tokenize a Markdown document. Never raises on malformed input."""
    if dialect not in DIALECTS:
        raise ValueError(f"unknown dialect: {dialect}")

    doc = Document()
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    doc.line_count = len(lines) - 1 if lines and lines[-1] == "" else len(lines)

    body_start = 0
    if lines and lines[0].strip() == "---":
        end = None
        for idx in range(1, min(len(lines), 5000)):
            if lines[idx].strip() in ("---", "..."):
                end = idx
                break
        if end is None:
            doc.notes.append("front-matter-not-closed")
        else:
            keys: List[str] = []
            for ln in lines[1:end]:
                km = re.match(r"^([A-Za-z0-9_\-\u4e00-\u9fff]+)\s*:", ln)
                if km and km.group(1) not in keys:
                    keys.append(km.group(1))
            doc.front_matter = {
                "raw": "\n".join(lines[1:end]),
                "keys": keys,
                "lines": end + 1,
            }
            body_start = end + 1

    text_lines: List[Tuple[int, str]] = []
    in_fence: Optional[Tuple[str, int]] = None
    in_indent_code = False
    in_comment = False
    prev_blank = True
    in_list = False
    prev_paragraph: Optional[int] = None

    i = body_start
    while i < len(lines):
        raw = lines[i]
        lineno = i + 1
        i += 1

        if in_comment:
            pos = raw.find("-->")
            if pos < 0:
                continue
            in_comment = False
            raw = raw[pos + 3:]

        if in_fence is not None:
            ch, length = in_fence
            m = FENCE_CLOSE_RE.match(raw)
            if m and m.group(1)[0] == ch and len(m.group(1)) >= length:
                in_fence = None
            continue

        if in_indent_code:
            if not raw.strip():
                continue
            if _indent_width(raw) >= 4:
                continue
            in_indent_code = False

        if "<!--" in raw:
            start = raw.find("<!--")
            endpos = raw.find("-->", start + 4)
            if endpos >= 0:
                raw = raw[:start] + " " * (endpos + 3 - start) + raw[endpos + 3:]
            else:
                in_comment = True
                raw = raw[:start] + " " * (len(raw) - start)

        m = FENCE_RE.match(raw)
        if m:
            fence = m.group("fence")
            info = m.group("info")
            if not (fence[0] == "`" and "`" in info):
                in_fence = (fence[0], len(fence))
                prev_blank = False
                in_list = False
                prev_paragraph = None
                continue

        if not raw.strip():
            prev_blank = True
            prev_paragraph = None
            continue

        if _indent_width(raw) >= 4 and prev_blank and not in_list:
            in_indent_code = True
            continue

        m = ATX_RE.match(raw)
        if m:
            level = len(m.group(1))
            htext = (m.group("text") or "").strip()
            htext = re.sub(r"[ \t]+#+[ \t]*$", "", htext)
            explicit = ""
            em = EXPLICIT_ID_RE.search(htext)
            if em:
                explicit = em.group(1)
                htext = htext[: em.start()].rstrip()
                doc.explicit_ids.add(explicit)
            doc.headings.append(Heading(level, htext, lineno, explicit))
            prev_blank = False
            in_list = False
            prev_paragraph = None
            continue

        m = SETEXT_RE.match(raw)
        if m and prev_paragraph is not None:
            _, pline, ptext = text_lines[prev_paragraph]
            level = 1 if m.group(1)[0] == "=" else 2
            explicit = ""
            em = EXPLICIT_ID_RE.search(ptext)
            if em:
                explicit = em.group(1)
                ptext = ptext[: em.start()].rstrip()
                doc.explicit_ids.add(explicit)
            doc.headings.append(Heading(level, ptext.strip(), pline, explicit))
            text_lines.pop(prev_paragraph)
            prev_paragraph = None
            prev_blank = False
            in_list = False
            continue

        m = DEF_RE.match(raw)
        if m:
            label_raw = m.group("label")
            if not label_raw.startswith("^"):
                dest = m.group("dest")
                if dest.startswith("<") and dest.endswith(">"):
                    dest = dest[1:-1]
                norm = normalize_label(label_raw)
                if norm and norm not in doc.definitions:
                    doc.definitions[norm] = Definition(
                        label_raw,
                        dest,
                        lineno,
                        (m.group("title") or "").strip("\"'()"),
                    )
            prev_blank = False
            prev_paragraph = None
            continue

        if LIST_RE.match(raw):
            in_list = True
            prev_paragraph = None
        else:
            if _indent_width(raw) < 4:
                in_list = False
            prev_paragraph = len(text_lines)
        text_lines.append((lineno, raw))
        prev_blank = False

    if in_fence is not None:
        doc.notes.append("unclosed-code-fence")
    if in_comment:
        doc.notes.append("unclosed-html-comment")

    ref_usages: list = []
    shortcuts: list = []
    for lineno, raw in text_lines:
        masked = _mask_code_spans(_mask_escapes(raw))
        _scan_inline(raw, masked, lineno, dialect, doc, ref_usages, shortcuts)

    used_labels = set()
    for lineno, label, ref, raw_snippet, is_image in ref_usages:
        norm = normalize_label(ref)
        definition = doc.definitions.get(norm)
        if definition:
            doc.links.append(
                Link(
                    "image" if is_image else "reference",
                    definition.target,
                    label,
                    lineno,
                    raw_snippet,
                    definition.title,
                    definition.line,
                    norm,
                )
            )
            used_labels.add(norm)
        else:
            doc.undefined_references.append(
                Link("reference", ref, label, lineno, raw_snippet, "", 0, norm)
            )
    for lineno, label, raw_snippet, is_image in shortcuts:
        norm = normalize_label(label)
        definition = doc.definitions.get(norm)
        if definition:
            doc.links.append(
                Link(
                    "image" if is_image else "reference",
                    definition.target,
                    label,
                    lineno,
                    raw_snippet,
                    definition.title,
                    definition.line,
                    norm,
                )
            )
            used_labels.add(norm)

    doc.unused_definitions = [
        d for norm, d in sorted(doc.definitions.items()) if norm not in used_labels
    ]
    doc.links.sort(key=lambda link: (link.line, link.kind, link.target))
    return doc


# --------------------------------------------------------------------------
# anchors
# --------------------------------------------------------------------------
def gfm_slug_base(text: str) -> str:
    stripped = re.sub(r"<[^>]+>", "", text).strip().lower()
    out: List[str] = []
    for ch in stripped:
        if ch in _GFM_PUNCT:
            continue
        if ch in (" ", "\t"):
            out.append("-")
        else:
            out.append(ch)
    return "".join(out)


def anchor_map(doc: Document, dialect: str) -> Dict[str, List[int]]:
    """Map resolvable anchor -> heading lines that provide it."""
    mapping: Dict[str, List[int]] = {}
    for value in sorted(doc.explicit_ids):
        mapping.setdefault(value, [])
    if dialect == "commonmark":
        return mapping
    if dialect == "gfm":
        seen: Dict[str, int] = {}
        for heading in doc.headings:
            base = gfm_slug_base(heading.text)
            if base:
                count = seen.get(base, 0)
                anchor = base if count == 0 else f"{base}-{count}"
                seen[base] = count + 1
                mapping.setdefault(anchor, []).append(heading.line)
            if heading.explicit_id:
                mapping.setdefault(heading.explicit_id, []).append(heading.line)
        return mapping
    # obsidian: heading text verbatim, slug accepted as a tolerant fallback
    for heading in doc.headings:
        for key in {heading.text.strip(), gfm_slug_base(heading.text)}:
            if key:
                mapping.setdefault(key, []).append(heading.line)
        if heading.explicit_id:
            mapping.setdefault(heading.explicit_id, []).append(heading.line)
    return mapping


def duplicate_headings(doc: Document) -> List[Tuple[str, List[int]]]:
    groups: Dict[str, List[int]] = {}
    for heading in doc.headings:
        key = re.sub(r"\s+", " ", heading.text.strip()).casefold()
        if not key:
            continue
        groups.setdefault(key, []).append(heading.line)
    return [(key, lines) for key, lines in sorted(groups.items()) if len(lines) > 1]


# --------------------------------------------------------------------------
# link target classification (shared so inventory and checker agree)
# --------------------------------------------------------------------------
SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*):")
DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def classify_target(raw: str) -> str:
    """Coarse classification: empty | anchor | unc | absolute | external | local."""
    target = raw.strip()
    if not target:
        return "empty"
    if target.startswith("#"):
        return "anchor"
    if target.startswith("\\\\"):
        return "unc"
    if target.startswith("//"):
        return "external"
    if DRIVE_RE.match(target):
        return "absolute"
    match = SCHEME_RE.match(target)
    if match and len(match.group(1)) > 1:
        return "external"
    if target.startswith("\\"):
        return "absolute"
    return "local"


def split_target(raw: str) -> Tuple[str, str, str]:
    """Return (path_part, fragment, query) with backslash escapes resolved."""
    text = unescape(raw.strip())
    fragment = ""
    if "#" in text:
        idx = text.index("#")
        text, fragment = text[:idx], text[idx + 1:]
    query = ""
    if "?" in text:
        qidx = text.index("?")
        text, query = text[:qidx], text[qidx + 1:]
    return text, fragment, query


def percent_decode(text: str) -> str:
    return urllib.parse.unquote(text)


def status_clues(rel_path: str, doc: Document) -> dict:
    """Collect status *clues* only; never a verdict."""
    stem = os.path.splitext(os.path.basename(rel_path))[0].lower()
    filename_tokens: List[str] = []
    for token in STATUS_TOKENS:
        if token.isascii():
            if re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", stem):
                filename_tokens.append(token)
        elif token in stem:
            filename_tokens.append(token)
    for match in re.finditer(r"(?<![a-z0-9])v\d+(?:\.\d+)*(?![a-z0-9])", stem):
        filename_tokens.append(match.group(0))
    filename_tokens = sorted(set(filename_tokens))

    frontmatter_values: Dict[str, str] = {}
    if doc.front_matter:
        for line in doc.front_matter["raw"].split("\n"):
            km = re.match(r"^([A-Za-z0-9_\-\u4e00-\u9fff]+)\s*:\s*(.*)$", line)
            if km and km.group(1).lower() in STATUS_FRONTMATTER_KEYS:
                frontmatter_values[km.group(1)] = km.group(2).strip()

    return {
        "filename_tokens": filename_tokens,
        "front_matter_status": frontmatter_values,
    }
