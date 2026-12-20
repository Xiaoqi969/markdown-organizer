# 贡献指南

## 运行测试

改动 `scripts/` 或 `references/` 后，先跑一遍可复现断言：

```bash
python -B tests/make_fixtures.py <空的临时目录>
python -B tests/run_tests.py <临时目录>/root
```

目标是 `failed=0`。`blocked` 表示环境不支持（例如无法遍历目录联接点），不算失败，
但要在提交说明里写清楚。

## 几条硬约束

- 两个脚本必须保持只读、不联网、不写报告或临时产物；新增功能不得破坏这三条。
- 路径安全用文件标识（`st_dev` / `st_ino`）判定，不要用字符串前缀比较。
- 新增链接状态要同步更新 `scripts/check_local_links.py` 的 `SEVERITY` 映射、
  `references/link-validation.md` 的状态表，并在夹具中加对应用例。
- tokenizer 不是完整 CommonMark 解析器。若决定扩展语法支持，先补夹具再改解析。
- 新增文档指令请写进 `SKILL.md` 或 `references/`，不要重复两处。
- 只写你指定的临时目录，不要修改他人文档库。

## 提交前

- 不要提交 `__pycache__/`、`*.pyc`、`*.skill`、`tests/fixtures/`（已在 `.gitignore`）。
- 用 `-B` 或 `PYTHONDONTWRITEBYTECODE=1` 运行脚本。
- 更新 `CHANGELOG.md`，写明行为变化而非内部过程。
- 若改动影响 `SKILL.md` 的触发描述，重新校验 skill 目录（校验工具见本地 `skill-creator`）。

## 报告问题

请附上：触发命令、输入规模（文件数/方言/上限）、实际与预期的 JSON 字段差异、
以及是否能用 `tests/make_fixtures.py` 复现。不要附上真实文档库的私有内容。
