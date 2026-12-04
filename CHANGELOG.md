# 变更记录

## 1.0.0 — 2026-12-05

首个公开发布版本。

**核心能力**

- `SKILL.md`：5 步工作流、9 条安全默认值、退出码语义与输出要求
- `references/organization-patterns.md`：分类、状态证据等级、重复判定、计划模板
- `references/link-validation.md`：18 种链接状态、tokenizer 覆盖范围、11 条已知限制
- `scripts/md_common.py`：共用扫描器与 Markdown tokenizer，按文件标识判定符号链接越界
- `scripts/inventory_markdown.py`：只读盘点，SHA-256 基线与三级重复候选
- `scripts/check_local_links.py`：本地链接、锚点、引用与 wikilink 校验，外链只记录不请求

**仓库外壳**

- 增加 `LICENSE`（MIT）、`README.md`、`.gitignore`
- 增加可复现测试 `tests/make_fixtures.py` 与 `tests/run_tests.py`
- 增加 `TESTING.md`（本次实测 41/41 通过）、`CHANGELOG.md`、`CONTRIBUTING.md`

**说明**

脚本版本号 `TOOL_VERSION` 保持 `1.0.0`，与本次仓库补齐无关。
