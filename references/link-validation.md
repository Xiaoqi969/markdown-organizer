# 链接校验规则与限制

目录

- [方言与锚点](#方言与锚点)
- [链接状态表](#链接状态表)
- [tokenizer 覆盖范围](#tokenizer-覆盖范围)
- [已知限制](#已知限制)
- [报告字段](#报告字段)
- [常见误报与处理](#常见误报与处理)
- [修复原则](#修复原则)

## 方言与锚点

| 方言 | 标题锚点 | 额外语法 | 锚点无法确认时 |
| --- | --- | --- | --- |
| `commonmark`（默认基线） | 规范未定义标题锚点 | — | 报 `unverified-anchor`，仅显式 `id` / `name` / `{#id}` 可确认 |
| `gfm` | GitHub 规则：小写、去掉标点、空格转连字符；重复标题依次加 `-1`、`-2` | 裸 URL 与 `www.` 字面量、脚注 `[^1]` | 报 `missing-anchor` |
| `obsidian` | 标题原文；slug 作为宽松回退 | `[[wikilink]]`、`![[embed]]`、`#^块引用` | 重复标题报 `ambiguous-anchor`；块引用报 `unverified-anchor` |

选择规则：Obsidian 库用 `obsidian`，GitHub 仓库用 `gfm`，无法确定时用 `commonmark` 并把锚点行为标为待确认。方言只影响解析与锚点判定，不影响路径安全规则。

## 链接状态表

| 状态 | 级别 | 含义 | 处理建议 |
| --- | --- | --- | --- |
| `missing` | error | 目标不存在 | 修正路径或补文件 |
| `missing-anchor` | error | 目标文档没有该锚点 | 核对标题或改用显式 `{#id}` |
| `undefined-reference` | error | `[文本][标签]` 没有对应定义 | 补定义或改内联链接 |
| `wikilink-missing` | error | 库内找不到同名文档 | 补文档或改链接 |
| `empty-target` | warning | 目标为空 | 补目标或删除该链接 |
| `outside-root` | warning | 路径越出根目录，未检查 | 确认是否有意；需要时把目标纳入根目录 |
| `case-mismatch` | warning | 实际存在但大小写不同 | 改成与磁盘一致，保证跨平台可用 |
| `ambiguous-anchor` | warning | 锚点对应多处标题 | 改用显式 `{#id}` 或消除重复标题 |
| `wikilink-ambiguous` | warning | 同名文档多处 | 改成带路径的链接 |
| `external` | info | 外链，仅记录，未请求网络 | 需要时人工核验 |
| `unc-unchecked` | info | UNC 路径，未访问 | 人工确认 |
| `absolute-outside-root` | info | 盘符绝对路径在根外，未检查 | 改成相对路径或纳入根目录 |
| `unverified-anchor` | info | 当前方言无法确认锚点 | 指定方言或改用显式 `{#id}` |
| `anchor-not-applicable` | info | 目标不是 Markdown，锚点未验证 | 确认查看器行为 |
| `target-is-directory` | info | 目标为目录 | 改为指向目录内的入口文件 |
| `unused-definition` | info | 引用定义未被使用 | 保留或清理，需确认 |
| `duplicate-headings` | info | 同名标题多处，锚点可能歧义 | 视需要改名或加显式 `{#id}` |
| `wikilink-not-checked` | info | 非 obsidian 方言下检测到 wikilink | 用 `--dialect obsidian` 复查 |

## tokenizer 覆盖范围

以下内容会被正确识别或正确忽略：

- YAML front matter（首行 `---` 到闭合 `---`/`...`），不参与链接扫描。
- 围栏代码块（``` 与 ~~~，含信息串），块内文本不当作链接。
- 缩进代码块（4 空格或制表符，且前一行为空）。
- 行内代码跨度（可变长度反引号），跨度内文本不当作链接。
- 反斜杠转义：`\[`、`\]`、`\(`、`\)`、`` \` `` 等。
- HTML 注释（可跨行）。
- 内联链接与图片：尖括号目标、平衡括号目标、标题引号。
- 引用式链接：`[文本][标签]`、`[文本][]`、shortcut `[标签]`；标签匹配不区分大小写并压缩空白。
- 引用定义：未被引用的定义只报 `unused-definition`，不当作真实链接。
- GFM 脚注 `[^1]` 及其定义，不当作引用链接。
- 自动链接 `<scheme:...>` 与 `<email>`。
- 裸 HTML 标签的 `src` / `href` / `poster` / `data`。
- GFM 字面量 URL（仅 `gfm` 方言）。
- Obsidian `[[目标]]`、`[[目标|别名]]`、`[[目标#标题]]`、`![[嵌入]]`（仅 `obsidian` 方言）。
- ATX 标题、Setext 标题、标题尾部的 `{#id}`、正文中的 HTML `id` / `name`。

## 已知限制

如实告知，不要当成已验证：

- 跨行的链接标签或目标不识别，只在单行内解析。
- 缩进代码块在列表上下文中按普通文本处理，可能把列表续行误判为文本（安全方向：可能漏报真实链接，不会误报假链接）。
- `[[x]]` 在非 obsidian 方言下优先按 wikilink 跳过，可能漏掉同名的 shortcut 引用链接。
- 裸 HTML 属性解析为尽力而为，不处理脚本生成的内容。
- Obsidian 块引用 `^id` 不验证。
- URL 查询串被忽略，不参与路径解析。
- 绝对路径、UNC、越界路径一律不访问文件系统，只报告。
- 符号链接与联接点：扫描默认跳过；检查器对无法证明仍在根内的解析结果按越界处理。
- 编码：默认 UTF-8，失败时回退 GB18030，再失败按替换字符读取并告警。
- 单文件超过 `--max-file-size`（默认 5 MiB）时不解析：盘点只在 `notes` 标注，检查器记入 `skipped` 与 `warnings`。
- 外链不请求网络，锚点与可用性都不验证。

## 报告字段

`--format json` 的主要字段：

- `root`、`dialect`、`options`：边界与上限。
- `truncated`、`truncation_reason`：是否被上限截断。
- `files_scanned`、`links_ok`、`summary`：规模与各级别计数。
- `issues[]`：`severity`、`status`、`file`、`line`、`kind`、`target`、`detail`。
- `external[]`：记录的外链，不请求网络。
- `skipped[]`：跳过的路径与原因（排除目录、符号链接、不可读、上限）。
- `warnings[]`：读取告警。

`inventory_markdown.py` 的 `files[]` 含 `path`、`size`、`sha256`、`mtime`、`lines`、`title`、`headings`、`front_matter`、`links`、`link_counts`、`undefined_references`、`unused_definitions`、`duplicate_headings`、`status_clues`、`encoding`、`notes`；`duplicate_groups` 分三级；`status_clues` 只是线索。

## 常见误报与处理

- **大小写警告**：Windows 上路径大小写不敏感，但 Git、Linux、多数静态站点区分大小写，按警告修正。
- **文件名含 `#`**：目标里的 `#` 会被当成片段起始，文件名本身含 `#` 时必须写 `%23`。
- **含空格或括号的路径**：用尖括号包住目标，或用 `%20` 编码。
- **中文锚点**：不同查看器的 slug 规则不同，`commonmark` 下只报未验证，不要直接断言错误。
- **代码块里的示例链接**：已被忽略；若确需检查示例链接，人工单独确认。
- **未被引用的定义**：不算断链，只提示未使用。

## 修复原则

- 优先改路径和链接，不改文档正文。
- 重命名或移动后必须同步更新引用，并重跑检查器。
- 不要为了让检查通过而删除链接或目标文件。
- 修不了的项写进未解决项，注明原因和需要谁确认。
