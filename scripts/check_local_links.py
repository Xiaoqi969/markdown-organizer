#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only local Markdown link checker.

Extracts links with the tested tokenizer in md_common.py (code fences, code
spans, escapes, front matter, HTML comments and reference definitions are
handled), then verifies local targets, anchors and reference labels.

Guarantees
  * never writes, creates or deletes anything (stdout only)
  * never requests the network: external links are only recorded
  * never touches a path that resolves outside the root

Exit codes
  0  no errors
  1  at least one error-severity issue
  2  usage or fatal error
  3  no errors, but the scan was truncated by a limit
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from md_common import (  # noqa: E402
    DEFAULT_EXCLUDES,
    DEFAULT_EXTENSIONS,
    DIALECTS,
    anchor_map,
    classify_target,
    duplicate_headings,
    is_within,
    parse_document,
    percent_decode,
    read_text,
    scan_markdown,
    split_target,
)

TOOL_VERSION = "1.0.0"

SEVERITY = {
    "missing": "error",
    "missing-anchor": "error",
    "undefined-reference": "error",
    "wikilink-missing": "error",
    "empty-target": "warning",
    "outside-root": "warning",
    "case-mismatch": "warning",
    "ambiguous-anchor": "warning",
    "wikilink-ambiguous": "warning",
    "external": "info",
    "unc-unchecked": "info",
    "absolute-outside-root": "info",
    "unverified-anchor": "info",
    "anchor-not-applicable": "info",
    "target-is-directory": "info",
    "unused-definition": "info",
    "duplicate-headings": "info",
    "wikilink-not-checked": "info",
}


@dataclass
class Issue:
    severity: str
    status: str
    file: str
    line: int
    kind: str
    target: str
    detail: str = ""


class DocCache:
    def __init__(self, dialect: str, encoding: str, max_file_size: int):
        self.dialect = dialect
        self.encoding = encoding
        self.max_file_size = max_file_size
        self._cache: dict = {}
        self.oversize: set = set()

    def get(self, path: str):
        if path in self._cache:
            return self._cache[path]
        try:
            if os.path.getsize(path) > self.max_file_size:
                self._cache[path] = None
                self.oversize.add(path)
                return None
            text, _enc, _warn, _bom = read_text(path, self.encoding)
        except OSError:
            self._cache[path] = None
            return None
        doc = parse_document(text, self.dialect)
        self._cache[path] = doc
        return doc


def resolve_case_insensitive(root: str, components, listing_cache=None):
    """Walk components from root, tolerating case differences.

    Directory listings are compared by exact stored name, because Windows path
    lookups are case-insensitive and would otherwise hide a case mismatch.
    Returns (path, mismatches, blocked_reason).
    """
    cache = listing_cache if listing_cache is not None else {}
    current = root
    mismatches = []
    for comp in components:
        if comp in ("", "."):
            continue
        if comp == "..":
            current = os.path.dirname(current)
            if not is_within(root, current):
                return None, [], "outside-root"
            continue
        if current not in cache:
            try:
                cache[current] = os.listdir(current)
            except OSError:
                return None, [], "missing"
        entries = cache[current]
        if comp in entries:
            current = os.path.join(current, comp)
        else:
            matches = [e for e in entries if e.lower() == comp.lower()]
            if len(matches) != 1:
                return None, [], "missing"
            mismatches.append(f"{comp} -> {matches[0]}")
            current = os.path.join(current, matches[0])
        real = os.path.realpath(current)
        if not is_within(root, real):
            return None, [], "outside-root"
    return current, mismatches, ""


def check_anchor(doc, fragment: str, dialect: str):
    frag = percent_decode(fragment).strip()
    if not frag:
        return "ok", ""
    if frag.startswith("^"):
        return "unverified-anchor", "块引用锚点未验证（需查看器支持）"
    if frag in doc.explicit_ids:
        return "ok", ""
    if dialect == "commonmark":
        return (
            "unverified-anchor",
            "CommonMark 未定义标题锚点；确认查看器行为或改用 --dialect gfm/obsidian",
        )
    mapping = anchor_map(doc, dialect)
    lines = mapping.get(frag)
    if lines is None:
        return "missing-anchor", f"目标文档中未找到锚点 #{frag}"
    if len(lines) > 1:
        return "ambiguous-anchor", f"锚点 #{frag} 对应多处标题（行 {lines}）"
    return "ok", ""


class Checker:
    def __init__(self, root: str, args, markdown_rels):
        self.root = root
        self.args = args
        self.dialect = args.dialect
        self.cache = DocCache(args.dialect, args.encoding, args.max_file_size)
        self.markdown_exts = {e.lower() for e in args.extensions}
        self.markdown_rels = markdown_rels
        self.basename_index: dict = {}
        for rel in markdown_rels:
            base = os.path.basename(rel).lower()
            self.basename_index.setdefault(base, []).append(rel)
            stem = os.path.splitext(base)[0]
            self.basename_index.setdefault(stem, []).append(rel)
        self.issues: list = []
        self.external: list = []
        self.ok_count = 0
        self._listing_cache: dict = {}

    def add(self, status: str, file_rel: str, line: int, kind: str, target: str, detail: str = ""):
        self.issues.append(
            Issue(SEVERITY.get(status, "info"), status, file_rel, line, kind, target, detail)
        )

    # -- target resolution -------------------------------------------------
    def resolve_local(self, base_dir: str, path_part: str):
        """Resolve path_part against base_dir. Return (status, abs_path, detail)."""
        decoded = percent_decode(path_part).replace("/", os.sep)
        if not decoded:
            return "empty-target", None, ""
        candidate = os.path.normpath(os.path.join(base_dir, decoded))
        if not is_within(self.root, candidate):
            traversal = ".." in decoded.replace("\\", "/").split("/")
            return (
                "outside-root",
                None,
                "路径穿越根目录，未检查" if traversal else "目标在根目录外，未检查",
            )
        components = os.path.relpath(candidate, self.root).split(os.sep)
        resolved, mismatches, blocked = resolve_case_insensitive(
            self.root, components, self._listing_cache
        )
        if blocked == "outside-root":
            return "outside-root", None, "经链接/联接点解析后越出根目录，未检查"
        if resolved is None:
            return "missing", None, ""
        if mismatches:
            return (
                "case-mismatch",
                resolved,
                "大小写不一致: " + "; ".join(mismatches),
            )
        return "ok", resolved, ""

    def check_markdown_anchor(self, target_abs: str, fragment: str, file_rel: str, line: int,
                              kind: str, raw_target: str):
        if not self.args.check_anchors or not fragment:
            return
        ext = os.path.splitext(target_abs)[1].lower()
        if ext not in self.markdown_exts:
            self.add("anchor-not-applicable", file_rel, line, kind, raw_target,
                     "目标不是 Markdown 文档，锚点未验证")
            return
        doc = self.cache.get(target_abs)
        if doc is None:
            if target_abs in self.cache.oversize:
                self.add("unverified-anchor", file_rel, line, kind, raw_target,
                         "目标文件超过 --max-file-size，未解析")
            return
        status, detail = check_anchor(doc, fragment, self.dialect)
        if status != "ok":
            self.add(status, file_rel, line, kind, raw_target, detail)

    # -- per link ----------------------------------------------------------
    def check_link(self, file_abs: str, file_rel: str, link):
        raw = link.target
        kind = link.kind
        if kind in ("wikilink", "embed"):
            self.check_wikilink(file_abs, file_rel, link)
            return

        bucket = "external" if kind == "literal" else classify_target(raw)
        if bucket == "empty":
            self.add("empty-target", file_rel, link.line, kind, raw, "链接目标为空")
            return
        if bucket == "external":
            self.external.append(
                {"file": file_rel, "line": link.line, "kind": kind, "target": raw}
            )
            self.add("external", file_rel, link.line, kind, raw, "外链，仅记录，未请求网络")
            return
        if bucket == "unc":
            self.add("unc-unchecked", file_rel, link.line, kind, raw, "UNC 路径，未访问网络")
            return
        if bucket == "absolute":
            path_part, fragment, _query = split_target(raw)
            candidate = os.path.normpath(percent_decode(path_part).replace("/", os.sep))
            if not is_within(self.root, candidate):
                self.add("absolute-outside-root", file_rel, link.line, kind, raw,
                         "绝对路径在根目录外，未检查")
                return
            status, resolved, detail = self.resolve_local(os.path.dirname(file_abs), path_part)
        elif bucket == "anchor":
            path_part, fragment, _query = split_target(raw)
            if not self.args.check_anchors:
                self.ok_count += 1
                return
            doc = self.cache.get(file_abs)
            if doc is None:
                return
            status, detail = check_anchor(doc, fragment, self.dialect)
            if status != "ok":
                self.add(status, file_rel, link.line, kind, raw, detail)
            else:
                self.ok_count += 1
            return
        else:
            path_part, fragment, _query = split_target(raw)
            status, resolved, detail = self.resolve_local(os.path.dirname(file_abs), path_part)

        if status == "missing":
            hint = ""
            if "#" in raw or "%23" in raw:
                hint = "（目标含 # 或 %23：若文件名本身含 #，请确认已使用 %23 编码）"
            self.add("missing", file_rel, link.line, kind, raw, f"目标不存在{hint}")
            return
        if status in ("outside-root", "empty-target"):
            self.add(status, file_rel, link.line, kind, raw, detail)
            return
        if status == "case-mismatch":
            self.add("case-mismatch", file_rel, link.line, kind, raw, detail)
            # 仍继续检查锚点，路径按修正后的结果处理
        if resolved and os.path.isdir(resolved):
            self.add("target-is-directory", file_rel, link.line, kind, raw, "目标为目录")
            return
        if fragment and resolved:
            self.check_markdown_anchor(resolved, fragment, file_rel, link.line, kind, raw)
        self.ok_count += 1

    def check_wikilink(self, file_abs: str, file_rel: str, link):
        raw = link.target
        target, fragment, _query = split_target(raw)
        target = target.strip()
        if not target:
            if fragment:
                if not self.args.check_anchors:
                    self.ok_count += 1
                    return
                doc = self.cache.get(file_abs)
                if doc is not None:
                    status, detail = check_anchor(doc, fragment, self.dialect)
                    if status != "ok":
                        self.add(status, file_rel, link.line, link.kind, raw, detail)
                    else:
                        self.ok_count += 1
                return
            self.add("empty-target", file_rel, link.line, link.kind, raw, "wikilink 目标为空")
            return

        if "/" in target or "\\" in target:
            status, resolved, detail = self.resolve_local(os.path.dirname(file_abs), target)
            if status == "missing":
                rel_try = self.resolve_local(self.root, target)
                if rel_try[0] in ("ok", "case-mismatch"):
                    status, resolved, detail = rel_try
            if status == "missing":
                self.add("wikilink-missing", file_rel, link.line, link.kind, raw, "未找到目标")
                return
            if status in ("outside-root", "empty-target"):
                self.add(status, file_rel, link.line, link.kind, raw, detail)
                return
            if status == "case-mismatch":
                self.add("case-mismatch", file_rel, link.line, link.kind, raw, detail)
            if fragment and resolved:
                self.check_markdown_anchor(resolved, fragment, file_rel, link.line,
                                           link.kind, raw)
            self.ok_count += 1
            return

        key = target.lower()
        matches = self.basename_index.get(key, [])
        if not matches and not key.endswith(tuple(self.markdown_exts)):
            matches = self.basename_index.get(key + ".md", [])
        if not matches:
            self.add("wikilink-missing", file_rel, link.line, link.kind, raw,
                     "库内未找到同名文档")
            return
        if len(matches) > 1:
            self.add("wikilink-ambiguous", file_rel, link.line, link.kind, raw,
                     "同名文档多处: " + ", ".join(sorted(matches)))
            return
        resolved = os.path.join(self.root, matches[0].replace("/", os.sep))
        if fragment:
            self.check_markdown_anchor(resolved, fragment, file_rel, link.line, link.kind, raw)
        self.ok_count += 1


def run(args) -> dict:
    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        print(f"error: not a directory: {root}", file=sys.stderr)
        raise SystemExit(2)

    args.extensions = [e if e.startswith(".") else "." + e for e in args.extensions]
    excludes = [] if args.no_default_excludes else sorted(DEFAULT_EXCLUDES)
    excludes += list(args.exclude_dir or [])

    scan = scan_markdown(
        root,
        extensions=args.extensions,
        exclude_dirs=excludes,
        max_files=args.max_files,
        max_depth=0 if args.no_recursive else args.max_depth,
        time_limit=args.time_limit,
        follow_links=args.follow_links,
    )

    checker = Checker(root, args, [item.rel for item in scan.files])
    warnings = []
    skipped_extra: list = []

    for item in scan.files:
        if item.size > args.max_file_size:
            warnings.append(
                f"{item.rel}: not parsed (size {item.size} > --max-file-size)"
            )
            skipped_extra.append(
                {"path": item.rel, "reason": "max-file-size-exceeded"}
            )
            continue
        try:
            text, _enc, enc_warning, _bom = read_text(item.path, args.encoding)
        except OSError as exc:
            warnings.append(f"{item.rel}: unreadable ({exc.strerror or exc})")
            continue
        doc = parse_document(text, args.dialect)
        if enc_warning:
            warnings.append(f"{item.rel}: {enc_warning}")
        if doc.wikilink_count and args.dialect != "obsidian":
            checker.add(
                "wikilink-not-checked",
                item.rel,
                0,
                "wikilink",
                "",
                f"检测到 {doc.wikilink_count} 个 wikilink；用 --dialect obsidian 检查",
            )
        for text_key, lines in duplicate_headings(doc):
            checker.add(
                "duplicate-headings",
                item.rel,
                lines[0],
                "heading",
                text_key,
                f"重复标题（行 {lines}），锚点可能歧义",
            )
        for link in doc.links:
            checker.check_link(item.path, item.rel, link)
        for link in doc.undefined_references:
            checker.add(
                "undefined-reference",
                item.rel,
                link.line,
                "reference",
                link.target,
                f"引用标签 [{link.target}] 无对应定义",
            )
        for definition in doc.unused_definitions:
            status, _resolved, _detail = checker.resolve_local(
                os.path.dirname(item.path), definition.target
            )
            detail = "定义未被引用"
            if status == "missing":
                detail += "；目标不存在"
            elif status == "outside-root":
                detail += "；目标在根目录外"
            checker.add(
                "unused-definition",
                item.rel,
                definition.line,
                "reference-definition",
                definition.target,
                detail,
            )

    issues = sorted(
        checker.issues,
        key=lambda i: ({"error": 0, "warning": 1, "info": 2}.get(i.severity, 3), i.file, i.line),
    )
    summary = {"error": 0, "warning": 0, "info": 0}
    for issue in issues:
        summary[issue.severity] = summary.get(issue.severity, 0) + 1

    return {
        "tool": "check_local_links",
        "tool_version": TOOL_VERSION,
        "root": root,
        "dialect": args.dialect,
        "options": {
            "recursive": not args.no_recursive,
            "extensions": args.extensions,
            "exclude_dirs": excludes,
            "max_files": args.max_files,
            "max_depth": 0 if args.no_recursive else args.max_depth,
            "time_limit": args.time_limit,
            "max_file_size": args.max_file_size,
            "follow_links": args.follow_links,
            "check_anchors": args.check_anchors,
        },
        "truncated": scan.truncated,
        "truncation_reason": scan.truncation_reason,
        "files_scanned": len(scan.files),
        "skipped": [
            {"path": rel, "reason": reason} for rel, reason in scan.skipped
        ] + skipped_extra,
        "links_ok": checker.ok_count,
        "summary": summary,
        "issues": [asdict(issue) for issue in issues],
        "external": checker.external,
        "warnings": warnings,
    }


def render_text(data: dict, show_external: bool) -> str:
    out = []
    summary = data["summary"]
    out.append("check_local_links")
    out.append(f"  root      : {data['root']}")
    out.append(f"  dialect   : {data['dialect']}")
    out.append(f"  scanned   : {data['files_scanned']} markdown files")
    out.append(f"  links ok  : {data['links_ok']}")
    out.append(
        f"  issues    : {summary['error']} error, {summary['warning']} warning, "
        f"{summary['info']} info"
    )
    out.append(f"  external  : {len(data['external'])} recorded, none requested")
    if data["truncated"]:
        out.append(
            f"  TRUNCATED : yes ({data['truncation_reason']}) - result is INCOMPLETE"
        )
    else:
        out.append("  truncated : no")
    out.append("")

    if not data["issues"]:
        out.append("no issues")
    for issue in data["issues"]:
        if issue["status"] == "external" and not show_external:
            continue
        out.append(
            f"[{issue['severity'].upper():7}] {issue['status']:22} "
            f"{issue['file']}:{issue['line']}  -> {issue['target']}"
        )
        if issue["detail"]:
            out.append(f"          {issue['detail']}")

    if data["skipped"]:
        out.append("")
        out.append("skipped:")
        for entry in data["skipped"]:
            out.append(f"  {entry['path']}: {entry['reason']}")
    if data["warnings"]:
        out.append("")
        out.append("warnings:")
        for warning in data["warnings"]:
            out.append(f"  {warning}")
    return "\n".join(out)


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(errors="backslashreplace")
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser(
        description="Read-only local Markdown link checker (stdout only, no network)."
    )
    parser.add_argument("root", help="directory to check")
    parser.add_argument("--no-recursive", action="store_true")
    parser.add_argument(
        "--extensions",
        default=",".join(DEFAULT_EXTENSIONS),
        help="comma separated extensions (default: %(default)s)",
    )
    parser.add_argument("--exclude-dir", action="append", default=[])
    parser.add_argument("--no-default-excludes", action="store_true")
    parser.add_argument("--max-files", type=int, default=5000)
    parser.add_argument("--max-depth", type=int, default=12)
    parser.add_argument("--time-limit", type=float, default=120.0)
    parser.add_argument(
        "--max-file-size",
        type=int,
        default=5 * 1024 * 1024,
        help="skip parsing files larger than this many bytes (default: %(default)s)",
    )
    parser.add_argument("--follow-links", action="store_true")
    parser.add_argument("--dialect", choices=DIALECTS, default="commonmark")
    parser.add_argument("--encoding", default="utf-8")
    parser.add_argument(
        "--no-anchors", dest="check_anchors", action="store_false", help="skip anchor checks"
    )
    parser.add_argument("--show-external", action="store_true", help="list external links in text output")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    args.extensions = [e.strip() for e in args.extensions.split(",") if e.strip()]

    try:
        data = run(args)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(render_text(data, args.show_external))
    if data["summary"]["error"]:
        return 1
    return 3 if data["truncated"] else 0


if __name__ == "__main__":
    sys.exit(main())
