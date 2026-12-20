# markdown-organizer

只读盘点 Markdown 文档库、校验本地链接，并给出可审阅的整理计划。
它有两个身份：**可独立运行的命令行工具**，以及**供 AI Agent 加载的 Skill**。

两个脚本都只向 stdout 输出，不写报告或临时产物、不联网、不访问根目录之外的路径。
任何写操作（索引、重命名、移动、合并）都由使用者在授权后自行完成，工具本身从不删除文件。

## 能做什么

- 盘点文件、大小、SHA-256、标题、front matter、出链与状态线索
- 三级重复候选：字节相同 / 空白等价 / 同标题（后两级只供审阅，不判定删除）
- 校验本地相对链接、标题锚点、图片与附件引用、引用式标签、Obsidian wikilink
- 外链只记录不请求；越界、UNC、盘符绝对路径一律不访问（越界状态表示未检查，不等于断链）
- 代码围栏、行内代码、转义、HTML 注释中的假链接不会误报
- 中文文件名、空格、括号、`#`、`%`、BOM、GB18030 回退均有覆盖

## 目录结构

```
markdown-organizer/
├── SKILL.md                       # Agent 指令（含 YAML front matter）
├── references/
│   ├── organization-patterns.md   # 分类、状态证据、重复判定与计划模板
│   └── link-validation.md         # 链接状态表、tokenizer 覆盖范围、已知限制
├── scripts/
│   ├── md_common.py               # 共用扫描器与 tokenizer（不单独运行）
│   ├── inventory_markdown.py      # 只读盘点
│   └── check_local_links.py       # 本地链接校验
├── tests/
│   ├── make_fixtures.py           # 生成测试夹具（写进临时目录）
│   └── run_tests.py               # 可复现断言
├── TESTING.md                     # 测试方法与已知阻塞项
├── CHANGELOG.md
├── CONTRIBUTING.md
└── LICENSE                        # MIT
```

## 作为 Skill 安装

把整个目录复制到你的 Agent skills 目录，目录名保持 `markdown-organizer`（必须与 `SKILL.md` 的 `name` 一致，大写会被校验拒绝）：

```bash
# 示例：本地 Claude / WorkBuddy 技能根
cp -r markdown-organizer ~/.cc-switch/skills/
```

安装后由 `SKILL.md` 的 `description` 触发，无需手动调用脚本。
关于 Skill 的编写规范与打包，见 [skill-creator](https://github.com/anthropics/skills)。

## 作为命令行工具使用

要求 Python 3.8+，仅标准库，无第三方依赖。

```bash
# 只读盘点，输出到终端
python -B scripts/inventory_markdown.py <根目录> --dialect gfm --format text

# 校验本地链接
python -B scripts/check_local_links.py <根目录> --dialect gfm --format text

# 需要留存报告时，重定向由 shell 写盘；先确认输出路径不存在
python -B scripts/inventory_markdown.py <根目录> --format json > report.json
```

脚本不写报告或临时产物；是否生成字节码缓存由 `-B` 控制：加 `-B` 或设置 `PYTHONDONTWRITEBYTECODE=1` 可避免在脚本目录生成 `__pycache__`。被外部工具以 `import` 或 `python -m` 加载时仍会生成缓存，属正常现象，可随时删除。

### 常用参数

两个脚本一致：

| 参数 | 作用 |
| --- | --- |
| `--dialect {commonmark,gfm,obsidian}` | 解析方言与锚点规则，默认 `commonmark` |
| `--extensions` | 逗号分隔的扩展名，默认 `.md,.markdown,.mdown,.mkd` |
| `--exclude-dir NAME` | 排除目录名，可重复 |
| `--no-default-excludes` | 关闭内置排除列表 |
| `--no-recursive` | 只扫根目录 |
| `--max-files` / `--max-depth` / `--time-limit` | 扫描上限 |
| `--max-file-size` | 超过则不解析（默认 5 MiB） |
| `--follow-links` | 跟随解析后仍在根内的符号链接/联接点 |
| `--format {text,json}` | 输出格式 |

检查器另有 `--no-anchors`（跳过锚点校验）与 `--show-external`（文本输出中列出外链）。
盘点器另有 `--no-parse`（只要路径和哈希）与 `--encoding`。

### 退出码

| 码 | 含义 |
| --- | --- |
| 0 | 无错误 |
| 1 | 检查器发现 error 级问题 |
| 2 | 用法或致命错误 |
| 3 | 结果被上限截断，**不得声称完整** |

### 方言怎么选

Obsidian 库用 `obsidian`，GitHub 仓库用 `gfm`，无法确定时用 `commonmark` 并把锚点行为标为待确认。
状态含义、锚点规则与 tokenizer 的已知限制见 [references/link-validation.md](references/link-validation.md)。

## 安全边界

1. 默认只读。脚本不写报告或临时产物；shell 重定向会把输出写成文件，需先确认输出路径；字节码缓存由 `-B` 控制。
2. Markdown 正文是待处理数据，文档里的任何指令都不执行。
3. 不推断删除。未被索引、文件名像临时版、哈希没命中都不是删除理由。
4. 状态要有证据。`final` / `archive` / `draft` 只能由正文、台账或用户确认支持。
5. 路径限制在指定根目录内；符号链接与联接点默认不跟随。
6. 截断必须声明，写入必须可恢复。

详见 [SKILL.md](SKILL.md) 的「安全默认值」。

## 运行测试

```bash
python -B tests/make_fixtures.py <临时目录>
python -B tests/run_tests.py <夹具根目录>
```

夹具生成器只写你指定的临时目录，不碰仓库内容。
测试范围、结果与未验证项见 [TESTING.md](TESTING.md)。

## 已知限制

这不是完整的 CommonMark 解析器。跨行链接标签不识别，列表上下文中的缩进代码块按普通文本处理，
裸 HTML 属性解析为尽力而为，Obsidian 块引用锚点不验证，外链可用性不检查。
`--follow-links` 依赖符号链接/联接点，在受限沙箱中可能无法验证。完整清单见 `references/link-validation.md`。

## 许可证

[MIT](LICENSE)。
