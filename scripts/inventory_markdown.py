#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only Markdown inventory.

Enumerates Markdown files under a root, records size / hash / headings /
front matter / outgoing references, and groups duplicate candidates.

Guarantees
  * never writes, creates or deletes anything (stdout only)
  * never leaves the root: links and junctions are skipped unless they resolve
    inside the root and --follow-links is given
  * never claims completeness when a limit truncated the walk

Exit codes
  0  complete inventory
  2  usage or fatal error
  3  inventory printed but truncated by a limit
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from md_common import (  # noqa: E402
    DEFAULT_EXCLUDES,
    DEFAULT_EXTENSIONS,
    DIALECTS,
    classify_target,
    duplicate_headings,
    parse_document,
    read_text,
    scan_markdown,
    sha256_file,
    status_clues,
)

TOOL_VERSION = "1.0.0"


def _title_of(doc) -> str:
    for heading in doc.headings:
        if heading.level == 1 and heading.text.strip():
            return heading.text.strip()
    for heading in doc.headings:
        if heading.text.strip():
            return heading.text.strip()
    return ""


def _normalized_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def build_inventory(args) -> dict:
    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        print(f"error: not a directory: {root}", file=sys.stderr)
        raise SystemExit(2)

    extensions = [e if e.startswith(".") else "." + e for e in args.extensions]
    excludes = [] if args.no_default_excludes else sorted(DEFAULT_EXCLUDES)
    excludes += list(args.exclude_dir or [])

    scan = scan_markdown(
        root,
        extensions=extensions,
        exclude_dirs=excludes,
        max_files=args.max_files,
        max_depth=0 if args.no_recursive else args.max_depth,
        time_limit=args.time_limit,
        follow_links=args.follow_links,
    )

    files = []
    warnings = []
    by_sha: dict = {}
    by_norm: dict = {}
    by_title: dict = {}

    for item in scan.files:
        record = {
            "path": item.rel,
            "size": item.size,
            "mtime": datetime.datetime.fromtimestamp(item.mtime).isoformat(
                timespec="seconds"
            ),
            "sha256": "",
            "lines": 0,
            "title": "",
            "headings": [],
            "front_matter": {"present": False, "keys": [], "lines": 0},
            "links": [],
            "link_counts": {},
            "undefined_references": [],
            "unused_definitions": [],
            "duplicate_headings": [],
            "status_clues": {},
            "encoding": "",
            "notes": [],
        }
        try:
            record["sha256"] = sha256_file(item.path)
        except OSError as exc:
            warnings.append(f"{item.rel}: unreadable ({exc.strerror or exc})")
            files.append(record)
            continue
        by_sha.setdefault(record["sha256"], []).append(item.rel)

        if args.no_parse:
            files.append(record)
            continue

        if item.size > args.max_file_size:
            record["notes"] = [
                f"skipped-parse: size {item.size} exceeds --max-file-size {args.max_file_size}"
            ]
            warnings.append(
                f"{item.rel}: not parsed (size {item.size} > --max-file-size)"
            )
            files.append(record)
            continue

        try:
            text, encoding, enc_warning, _bom = read_text(item.path, args.encoding)
        except OSError as exc:
            warnings.append(f"{item.rel}: unreadable ({exc.strerror or exc})")
            files.append(record)
            continue

        doc = parse_document(text, args.dialect)
        record["encoding"] = encoding
        record["lines"] = doc.line_count
        record["title"] = _title_of(doc)
        record["headings"] = [
            {"level": h.level, "text": h.text, "line": h.line, "id": h.explicit_id}
            for h in doc.headings
        ]
        if doc.front_matter:
            record["front_matter"] = {
                "present": True,
                "keys": doc.front_matter["keys"],
                "lines": doc.front_matter["lines"],
            }
        record["links"] = [
            {
                "kind": link.kind,
                "target": link.target,
                "label": link.label,
                "line": link.line,
                "definition_line": link.def_line,
            }
            for link in doc.links
        ]
        counts: dict = {}
        for link in doc.links:
            if link.kind in ("wikilink", "embed"):
                bucket = "wikilink"
            elif link.kind == "literal":
                bucket = "external"
            else:
                bucket = classify_target(link.target)
            counts[bucket] = counts.get(bucket, 0) + 1
        record["link_counts"] = counts
        record["undefined_references"] = [
            {"label": link.label, "reference": link.target, "line": link.line}
            for link in doc.undefined_references
        ]
        record["unused_definitions"] = [
            {"label": d.label, "target": d.target, "line": d.line}
            for d in doc.unused_definitions
        ]
        record["duplicate_headings"] = [
            {"text": text_key, "lines": lines}
            for text_key, lines in duplicate_headings(doc)
        ]
        record["status_clues"] = status_clues(item.rel, doc)
        notes = list(doc.notes)
        if enc_warning:
            notes.append(enc_warning)
        if doc.wikilink_count and args.dialect != "obsidian":
            notes.append(
                f"wikilinks-not-checked: {doc.wikilink_count} (use --dialect obsidian)"
            )
        record["notes"] = notes

        norm_key = hashlib.sha256(_normalized_text(text).encode("utf-8")).hexdigest()
        by_norm.setdefault(norm_key, []).append(item.rel)
        if record["title"]:
            by_title.setdefault(
                re.sub(r"\s+", " ", record["title"]).casefold(), []
            ).append(item.rel)
        files.append(record)

    sha_of = {rec["path"]: rec["sha256"] for rec in files}

    byte_identical = [
        sorted(paths) for _h, paths in sorted(by_sha.items()) if len(paths) > 1
    ]
    whitespace_equivalent = []
    for _h, paths in sorted(by_norm.items()):
        if len(paths) < 2:
            continue
        if len({sha_of[p] for p in paths}) == 1:
            continue
        whitespace_equivalent.append(sorted(paths))
    same_title = []
    for _key, paths in sorted(by_title.items()):
        if len(paths) < 2:
            continue
        if len({sha_of[p] for p in paths}) == 1:
            continue
        same_title.append(sorted(paths))

    return {
        "tool": "inventory_markdown",
        "tool_version": TOOL_VERSION,
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "root": root,
        "options": {
            "recursive": not args.no_recursive,
            "extensions": extensions,
            "exclude_dirs": excludes,
            "max_files": args.max_files,
            "max_depth": 0 if args.no_recursive else args.max_depth,
            "time_limit": args.time_limit,
            "max_file_size": args.max_file_size,
            "follow_links": args.follow_links,
            "dialect": args.dialect,
            "parsed": not args.no_parse,
        },
        "truncated": scan.truncated,
        "truncation_reason": scan.truncation_reason,
        "counts": {
            "files": len(files),
            "bytes": sum(rec["size"] for rec in files),
            "dirs_scanned": scan.dirs_scanned,
            "max_depth_reached": scan.max_depth_reached,
            "skipped": len(scan.skipped),
            "ignored_non_markdown": scan.ignored_non_markdown,
        },
        "files": files,
        "skipped": [{"path": rel, "reason": reason} for rel, reason in scan.skipped],
        "duplicate_groups": {
            "byte_identical": byte_identical,
            "whitespace_equivalent": whitespace_equivalent,
            "same_title_candidates": same_title,
        },
        "warnings": warnings,
    }


def render_text(data: dict) -> str:
    out = []
    counts = data["counts"]
    out.append("inventory_markdown")
    out.append(f"  root       : {data['root']}")
    out.append(f"  dialect    : {data['options']['dialect']}")
    out.append(
        "  limits     : max_files={max_files} max_depth={max_depth} "
        "time_limit={time_limit}s max_file_size={max_file_size} "
        "follow_links={follow_links}".format(**data["options"])
    )
    out.append(
        f"  files      : {counts['files']} ({counts['bytes']} bytes), "
        f"dirs_scanned={counts['dirs_scanned']}, "
        f"ignored_non_markdown={counts['ignored_non_markdown']}"
    )
    out.append(f"  skipped    : {counts['skipped']}")
    if data["truncated"]:
        out.append(
            f"  TRUNCATED  : yes ({data['truncation_reason']}) - inventory is INCOMPLETE"
        )
    else:
        out.append("  truncated  : no")

    out.append("")
    out.append("files:")
    for rec in data["files"]:
        bits = [f"  {rec['path']}", f"{rec['size']}B"]
        if rec["sha256"]:
            bits.append(f"sha256={rec['sha256'][:12]}")
        if rec["title"]:
            bits.append(f"title={rec['title']}")
        if rec["front_matter"]["present"]:
            bits.append("fm=yes")
        if rec["link_counts"]:
            bits.append(
                "links=" + ",".join(f"{k}:{v}" for k, v in sorted(rec["link_counts"].items()))
            )
        if rec["notes"]:
            bits.append("notes=" + ";".join(rec["notes"]))
        out.append("  ".join(bits))

    dup = data["duplicate_groups"]
    out.append("")
    out.append("duplicate groups:")
    if not any(dup.values()):
        out.append("  (none)")
    for label, groups in (
        ("byte-identical (safe duplicate candidate)", dup["byte_identical"]),
        ("whitespace-equivalent (review)", dup["whitespace_equivalent"]),
        ("same-title (semantic candidate, review only)", dup["same_title_candidates"]),
    ):
        for group in groups:
            out.append(f"  {label}: {', '.join(group)}")

    out.append("")
    out.append("status clues (clues only - confirm with body text, ledger or user):")
    clue_lines = []
    for rec in data["files"]:
        clues = rec["status_clues"]
        if not clues:
            continue
        parts = []
        if clues.get("filename_tokens"):
            parts.append("filename=" + ",".join(clues["filename_tokens"]))
        if clues.get("front_matter_status"):
            parts.append(
                "front_matter="
                + ",".join(f"{k}={v}" for k, v in clues["front_matter_status"].items())
            )
        if parts:
            clue_lines.append(f"  {rec['path']}: " + " | ".join(parts))
    out.extend(clue_lines or ["  (none)"])

    out.append("")
    out.append("skipped:")
    if data["skipped"]:
        for entry in data["skipped"]:
            out.append(f"  {entry['path']}: {entry['reason']}")
    else:
        out.append("  (none)")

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
        description="Read-only Markdown inventory (stdout only, no writes)."
    )
    parser.add_argument("root", help="directory to inventory")
    parser.add_argument("--no-recursive", action="store_true", help="only the root level")
    parser.add_argument(
        "--extensions",
        default=",".join(DEFAULT_EXTENSIONS),
        help="comma separated extensions (default: %(default)s)",
    )
    parser.add_argument(
        "--exclude-dir", action="append", default=[], help="directory name to skip (repeatable)"
    )
    parser.add_argument(
        "--no-default-excludes", action="store_true", help="do not apply the built-in skip list"
    )
    parser.add_argument("--max-files", type=int, default=5000)
    parser.add_argument("--max-depth", type=int, default=12)
    parser.add_argument("--time-limit", type=float, default=120.0)
    parser.add_argument(
        "--max-file-size",
        type=int,
        default=5 * 1024 * 1024,
        help="skip parsing files larger than this many bytes (default: %(default)s)",
    )
    parser.add_argument(
        "--follow-links",
        action="store_true",
        help="follow symlinks/junctions that resolve inside the root",
    )
    parser.add_argument("--dialect", choices=DIALECTS, default="commonmark")
    parser.add_argument("--encoding", default="utf-8")
    parser.add_argument("--no-parse", action="store_true", help="paths and hashes only")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    args.extensions = [e.strip() for e in args.extensions.split(",") if e.strip()]

    try:
        data = build_inventory(args)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(render_text(data))
    return 3 if data["truncated"] else 0


if __name__ == "__main__":
    sys.exit(main())
