#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Re-runnable assertions for markdown-organizer.

Usage:
    python -B tests/run_tests.py <fixture-root>

<fixture-root> is the <output-dir>/root created by make_fixtures.py.
Only reads the fixture tree; never writes to it. Prints a one-line summary
and exits 1 when any assertion fails (blocked checks do not fail the run).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
INVENTORY = SCRIPTS / "inventory_markdown.py"
CHECK = SCRIPTS / "check_local_links.py"

REQUIRED_STATUSES = {
    "missing",
    "missing-anchor",
    "undefined-reference",
    "case-mismatch",
    "outside-root",
    "unc-unchecked",
    "absolute-outside-root",
    "empty-target",
    "unused-definition",
    "duplicate-headings",
    "external",
}
FAKE_TARGETS = ("fake-inline.md", "fake-fence.md", "fake-indent.md", "fake-comment.md", "fake-escaped.md")


class Results:
    def __init__(self):
        self.total = 0
        self.passed = 0
        self.failed = 0
        self.blocked = 0
        self.messages = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.total += 1
        if ok:
            self.passed += 1
        else:
            self.failed += 1
            self.messages.append(f"FAIL {name}: {detail}")

    def block(self, name: str, reason: str) -> None:
        self.total += 1
        self.blocked += 1
        self.messages.append(f"BLOCK {name}: {reason}")


def run_script(script: Path, root: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(script), str(root), *extra],
        cwd=str(HERE.parent),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1"),
    )


def parse_json(proc: subprocess.CompletedProcess, label: str, r: Results):
    try:
        return json.loads(proc.stdout)
    except (ValueError, TypeError) as exc:
        r.check(f"{label}: valid json", False, f"{exc}; stdout head={proc.stdout[:160]!r}")
        return None


def snapshot(root: Path) -> dict:
    """Path -> (size, mtime_ns, sha256), skipping generated junctions."""
    data = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not d.startswith("link-")]
        for name in filenames:
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            st = path.stat()
            data[rel] = (st.st_size, st.st_mtime_ns, hashlib.sha256(path.read_bytes()).hexdigest())
    return data


def statuses_of(report: dict) -> set:
    return {issue["status"] for issue in report.get("issues", [])}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        print("usage: run_tests.py <fixture-root>", file=sys.stderr)
        return 2
    root = Path(argv[0]).resolve()
    if not root.is_dir():
        print(f"error: not a directory: {root}", file=sys.stderr)
        return 2

    r = Results()
    before = snapshot(root)

    # 1. Inventory: scope, duplicates, encoding, front matter, exclusions
    proc = run_script(INVENTORY, root, "--dialect", "gfm", "--format", "json")
    r.check("inventory exit 0", proc.returncode == 0, f"rc={proc.returncode} stderr={proc.stderr[:160]!r}")
    inv = parse_json(proc, "inventory", r)
    if inv is not None:
        r.check("inventory counts.files == 14", inv["counts"]["files"] == 14, f"got {inv['counts']['files']}")
        r.check("inventory not truncated", inv["truncated"] is False, str(inv.get("truncation_reason")))
        by_path = {rec["path"]: rec for rec in inv["files"]}
        dups = inv["duplicate_groups"]
        r.check("byte-identical dup-a/dup-b", ["dup-a.md", "dup-b.md"] in dups["byte_identical"], str(dups["byte_identical"]))
        r.check("whitespace-equivalent near-a/near-b", ["near-a.md", "near-b.md"] in dups["whitespace_equivalent"], str(dups["whitespace_equivalent"]))
        r.check("same-title near-a/near-b", ["near-a.md", "near-b.md"] in dups["same_title_candidates"], str(dups["same_title_candidates"]))
        r.check("GB18030 fallback", by_path.get("gbk.md", {}).get("encoding", "").startswith("gb18030"), str(by_path.get("gbk.md", {}).get("encoding")))
        r.check("BOM title parsed", "BOM" in by_path.get("bom.md", {}).get("title", ""), str(by_path.get("bom.md", {}).get("title")))
        r.check("hash filename inventoried", "file#tag.md" in by_path, str(sorted(by_path)[:20]))
        r.check("percent filename inventoried", "100%.md" in by_path, str(sorted(by_path)[:20]))
        r.check("node_modules excluded", any("node_modules" in s["path"] for s in inv["skipped"]), str(inv["skipped"][:5]))
        r.check("sha256 recorded", len(by_path.get("target.md", {}).get("sha256", "")) == 64, "missing or short hash")
        fm = by_path.get("index.md", {}).get("front_matter", {})
        r.check("front matter parsed", fm.get("present") is True and "title" in fm.get("keys", []), str(fm))

    # 2. Inventory truncation contract
    proc = run_script(INVENTORY, root, "--max-files", "2", "--format", "json")
    r.check("max-files exit 3", proc.returncode == 3, f"rc={proc.returncode}")
    trunc = parse_json(proc, "inventory-truncated", r)
    if trunc is not None:
        r.check("max-files truncated flag", trunc["truncated"] is True, str(trunc.get("truncation_reason")))

    # 3. Link checker under GFM: every expected status, no false positives
    proc = run_script(CHECK, root, "--dialect", "gfm", "--format", "json")
    r.check("checker exit 1", proc.returncode == 1, f"rc={proc.returncode} stderr={proc.stderr[:160]!r}")
    rep = parse_json(proc, "checker-gfm", r)
    if rep is not None:
        found = statuses_of(rep)
        for status in sorted(REQUIRED_STATUSES):
            r.check(f"gfm status {status}", status in found, f"statuses={sorted(found)}")
        r.check("external recorded", len(rep["external"]) >= 1, str(rep["external"][:3]))
        r.check("no fake links reported", not any(f in json.dumps(rep["issues"], ensure_ascii=False) for f in FAKE_TARGETS), "fake target appeared in issues")
        r.check("links_ok > 0", rep["links_ok"] > 0, f"got {rep['links_ok']}")
        r.check("outside file never read", "越界秘密" not in json.dumps(rep, ensure_ascii=False), "outside content leaked into report")

    # 4. CommonMark anchors are unverified, not missing
    proc = run_script(CHECK, root, "--dialect", "commonmark", "--format", "json")
    cm = parse_json(proc, "checker-commonmark", r)
    if cm is not None:
        found = statuses_of(cm)
        r.check("commonmark unverified-anchor", "unverified-anchor" in found, f"statuses={sorted(found)}")
        r.check("commonmark no missing-anchor", "missing-anchor" not in found, f"statuses={sorted(found)}")

    # 5. Obsidian wikilinks
    proc = run_script(CHECK, root, "--dialect", "obsidian", "--format", "json")
    ob = parse_json(proc, "checker-obsidian", r)
    if ob is not None:
        found = statuses_of(ob)
        r.check("obsidian wikilink-missing", "wikilink-missing" in found, f"statuses={sorted(found)}")
        r.check("obsidian ambiguous-anchor", "ambiguous-anchor" in found, f"statuses={sorted(found)}")
        r.check("obsidian no wikilink-not-checked", "wikilink-not-checked" not in found, f"statuses={sorted(found)}")
        wiki = [i for i in ob["issues"] if i["status"] == "wikilink-missing"]
        r.check("missing wiki target identified", any("不存在的笔记" in i["target"] for i in wiki), str(wiki[:3]))

    # 6. --no-anchors disables anchor checks
    proc = run_script(CHECK, root, "--dialect", "gfm", "--no-anchors", "--format", "json")
    na = parse_json(proc, "checker-no-anchors", r)
    if na is not None:
        r.check("no-anchors omits missing-anchor", "missing-anchor" not in statuses_of(na), f"statuses={sorted(statuses_of(na))}")

    # 7. Read-only proof
    after = snapshot(root)
    r.check("fixture tree unchanged", before == after, "files changed during checks")
    r.check("no __pycache__ in scripts", not list(SCRIPTS.glob("__pycache__")), "bytecode cache created")

    # 8. --follow-links is blocked when junctions cannot be traversed
    junction = root / "link-to-outside"
    if not junction.exists():
        r.block("follow-links junction", "no junction available on this platform")
    else:
        try:
            os.stat(junction)
        except OSError as exc:
            r.block("follow-links junction", f"cannot stat junction: {exc}")
        else:
            proc = run_script(CHECK, root, "--follow-links", "--format", "json")
            fl = parse_json(proc, "checker-follow-links", r)
            if fl is not None:
                r.check("follow-links skipped outside target", any(
                    s.get("reason") == "link-target-outside-root" for s in fl["skipped"]
                ), str(fl["skipped"][:8]))

    print(f"total={r.total} passed={r.passed} failed={r.failed} blocked={r.blocked}")
    for message in r.messages[:30]:
        print(message)
    return 1 if r.failed else 0


if __name__ == "__main__":
    sys.exit(main())
