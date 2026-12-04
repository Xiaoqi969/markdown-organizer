#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate the fixture tree used by run_tests.py.

Usage:
    python -B tests/make_fixtures.py <output-dir>

Creates <output-dir>/root/ (14 Markdown files) and <output-dir>/outside/.
Refuses to run when the output directory already contains anything.
Junction creation is best effort: on platforms or sandboxes where it fails,
the runner marks the --follow-links checks as blocked instead of failing.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

INDEX = """\
---
title: 夹具索引
status: draft
---

# 夹具索引

[正常](target.md)
[正常锚点](target.md#第一节)
[断链](missing.md)
[缺锚点](target.md#不存在的节)
[未定义][undefined-label]
[空目标]()
[大小写](TARGET.md)
[越界](../outside/secret.md)
[UNC]({UNC_TARGET})
[盘符](C:\\outside\\secret.md)
[外链](https://example.com/docs)
[井号](file%23tag.md)
[百分号](100%25.md)
[空格括号](<入门 指南 (v1).md>)
[子目录](sub/nested.md)
[重复标题](#重复标题)

## 第一节

## 重复标题

## 重复标题

`[假链接行内](fake-inline.md)`

```md
[假链接围栏](fake-fence.md)
```

    [假链接缩进](fake-indent.md)

<!-- [假链接注释](fake-comment.md) -->

\\[假链接转义\\](fake-escaped.md)

[引用式][defined]

[defined]: target.md

[unused]: target.md

[[不存在的笔记]]
[[入门 指南 (v1)]]
![[assets/图片 1.png]]
"""

TARGET = """\
# 目标文档

## 第一节

内容。

## 第二节

更多内容。
"""

NESTED = """\
# 子目录文档

[上级](index.md)
[同级](anchor.md#锚点)
"""

ANCHOR = """\
# 子目录锚点

## 锚点

内容。
"""


def write(path: Path, content: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Path.write_text(newline=...) requires Python 3.10; this project supports 3.8+.
    with path.open("w", encoding=encoding, newline="\n") as handle:
        handle.write(content)


def make_junction(link: Path, target: Path) -> bool:
    if not target.is_dir():
        return False
    if os.name != "nt":
        try:
            link.symlink_to(target, target_is_directory=True)
            return True
        except OSError:
            return False
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
        errors="replace",  # cmd.exe emits GBK on Chinese Windows
    )
    return proc.returncode == 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        print("usage: make_fixtures.py <output-dir>", file=sys.stderr)
        return 2

    out = Path(argv[0]).resolve()
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        print(f"error: output dir is not empty: {out}", file=sys.stderr)
        return 2
    root = out / "root"
    outside = out / "outside"
    root.mkdir(parents=True, exist_ok=True)
    outside.mkdir(parents=True, exist_ok=True)

    # 14 Markdown files under root/
    # Four backslashes in Markdown become two after unescape -> classified as UNC.
    unc_target = "\\\\" * 2 + "server" + "\\\\" * 2 + "share" + "\\\\" * 2 + "secret.md"
    write(root / "index.md", INDEX.replace("{UNC_TARGET}", unc_target))
    write(root / "target.md", TARGET)
    write(root / "dup-a.md", "# 重复文档\n相同内容\n")
    write(root / "dup-b.md", "# 重复文档\n相同内容\n")
    write(root / "near-a.md", "# 近似文档\n内容 A\n")
    write(root / "near-b.md", "# 近似文档\n内容  A\n")
    write(root / "入门 指南 (v1).md", "# 入门 指南 (v1)\n内容\n")
    write(root / "file#tag.md", "# 井号文件\n内容\n")
    write(root / "100%.md", "# 百分号文件\n内容\n")
    write(root / "gbk.md", "# GBK 标题\n正文内容\n", encoding="gb18030")
    write(root / "bom.md", "\ufeff# BOM 标题\n内容\n", encoding="utf-8")
    write(root / "empty.md", "")
    write(root / "sub" / "nested.md", NESTED)
    write(root / "sub" / "anchor.md", ANCHOR)

    # Non-Markdown attachment and an excluded dependency directory
    write(root / "assets" / "图片 1.png", "not-a-real-png")
    write(root / "node_modules" / "ignored.md", "# 被排除\n")

    # Target outside the root; must never be read by the scripts
    write(outside / "secret.md", "# 越界秘密\n不应被读取\n")

    junctions = {
        "link-to-outside": outside,
        "link-inside": root / "sub",
    }
    made = []
    for name, target in junctions.items():
        if make_junction(root / name, target):
            made.append(name)

    count = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not d.startswith("link-")]
        count += sum(1 for n in filenames if n.lower().endswith(".md") and "node_modules" not in Path(dirpath).parts)
    print(f"fixtures ready: {root} ({count} markdown files)")
    print("junction ok: " + (", ".join(made) if made else "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
