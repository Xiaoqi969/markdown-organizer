# 测试与验收

本文记录可复现的验证方法、本次实测结果，以及仍未覆盖的范围。
测试代码在 `tests/`，夹具只写你指定的临时目录，不修改仓库内容。

## 运行环境

本次实测：Windows / Python 3.13.14，仅标准库。
脚本声明支持 Python 3.8+；3.8 / 3.9 未在本次验证。

## 运行方式

```bash
# 1. 生成夹具（目标目录必须为空或不存在）
python -B tests/make_fixtures.py /tmp/md-fixtures

# 2. 运行断言
python -B tests/run_tests.py /tmp/md-fixtures/root

# 输出：total=41 passed=41 failed=0 blocked=0
```

`make_fixtures.py` 会创建 14 个 Markdown 文件、1 个非 Markdown 附件、1 个被排除的依赖目录，
以及 2 个目录联接点（一个指向根外、一个指向根内）。联接点创建失败时会跳过，`run_tests.py`
会把相关的 `--follow-links` 检查标记为 blocked 而不是 failed。

夹具位于 `tests/fixtures/` 时会被 `.gitignore` 排除，不会误提交。
清理时请先摘除 `root/link-to-outside` 与 `root/link-inside` 两个联接点，再删除目录。

## 覆盖项

| 组 | 验证内容 |
| --- | --- |
| 盘点 | 14 个文件、未截断、SHA-256、front matter、中文/空格/括号/`#`/`%` 文件名、GB18030 回退、BOM、默认排除目录 |
| 重复分级 | 字节相同、空白等价、同标题三组分列 |
| 上限 | `--max-files` 触发退出码 3 并置 `truncated` |
| 链接状态 | GFM 下 `missing`、`missing-anchor`、`undefined-reference`、`case-mismatch`、`outside-root`、`absolute-outside-root`、`empty-target`、`unused-definition`、`duplicate-headings`、`external` 全部命中 |
| 假链接 | 围栏、行内代码、缩进代码、HTML 注释、转义括号中的链接一律不报 |
| 路径安全 | 越界目标只报告不读取；`outside/secret.md` 内容不出现在报告 |
| 方言 | GFM 重复标题加 `-1` 后缀；CommonMark 锚点只报 `unverified-anchor`；Obsidian 报 `wikilink-missing` 与 `ambiguous-anchor`，且不报 `wikilink-not-checked` |
| 开关 | `--no-anchors` 关闭锚点校验 |
| 只读 | 夹具树在全部脚本运行前后路径/大小/修改时间/哈希一致；`scripts/` 未生成 `__pycache__` |
| 联接点 | `--follow-links` 下根外目标按 `link-target-outside-root` 跳过 |

## 本次结果

```
$ python -B tests/run_tests.py <fixture-root>
total=41 passed=41 failed=0 blocked=0
```

本次环境中两个目录联接点均可被 `os.stat` 遍历，因此 `--follow-links` 两项实际执行并通过，
没有出现早期验收记录中的 2 项阻塞。早期记录基于受限沙箱，联接点遍历报 WinError 3，
属于环境差异，不是脚本行为变化。

## 未覆盖与已知限制

- Python 3.8 / 3.9 未实测，仅 3.13.14（早期记录为 3.10.6）实测。
- 未在真实用户文档库上跑过；夹具覆盖规则，不代表具体库的整理结论。
- tokenizer 不是完整 CommonMark 解析器：跨行链接标签不识别，列表上下文中的缩进代码块按普通文本处理，
  裸 HTML 属性解析为尽力而为，Obsidian 块引用锚点不验证，外链可用性不检查。
  完整清单见 `references/link-validation.md`。
- 外链只记录不请求网络；UNC、盘符绝对路径、越界路径一律不访问文件系统。

## 报告示例

`python -B scripts/check_local_links.py <根目录> --dialect gfm --format text` 的开头：

```
check_local_links
  root      : <fixture-root>
  dialect   : gfm
  scanned   : 14 markdown files
  links ok  : 11
  issues    : 4 error, 3 warning, 6 info
  external  : 1 recorded, none requested
  truncated : no
```
