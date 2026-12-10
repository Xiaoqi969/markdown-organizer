# 变更记录

## 未发布 — 2026-12-10

仅更新指令文档，脚本与工具版本不变。

- `SKILL.md`：明确授权判定——用户在本轮原话同时点名范围与动作时视为授权，不再重复确认；「清理一下」这类含糊表述不算授权。
- `SKILL.md`：写入前的清单有两种处理——原话已点名则直接执行，否则列出清单等确认；删除/覆盖/批量重写仍需核实目标、依赖与恢复路径。
- `SKILL.md`：补充 `__pycache__` 说明——外部工具以 `import` 或 `python -m` 加载脚本时生成的缓存属正常，可随时删除。
- `SKILL.md`：输出要求按任务规模缩放——轻任务只交范围、明细、命令与未解决项，完整整理才交全部 5 类。
- `README.md`：同步 `__pycache__` 说明。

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
