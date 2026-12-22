# Paper Library 1.5 开发报告

> [协作开发档案](README.md) · 历史文档，保留当时的设计、问题和结论。安装与操作请以[当前说明](../../README.md)为准。

> 日期：2026-12-21。范围与优先级以 [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) 顶部「实施决定」为准。
> 本轮连续完成其中 M1（原地建库与增量整理）和 M2（Skill、README 与一次验收），未发布版本，未操作真实论文库。
>
> **复审更新：** 已按 [REVIEW-1.5.md](REVIEW-1.5.md) 完成程序侧 P1/P2 修复。最新复现、修复后结果、CLI 行为差异与给 Codex 的同步事项以第 8 节为准；前文保留首轮实施记录，早期测试计数和已修订行为不再作为最新结论。
>
> **二审更新：** 已按 [REVIEW-1.5-R2.md](REVIEW-1.5-R2.md) 完成两项 P1、三项 P2。最新结论、返回值和给 Codex 的同步事项以第 9 节为准。
>
> **三审更新：** 已按 [REVIEW-1.5-R3.md](REVIEW-1.5-R3.md) 完成最后的路径失效与混合清单修复。功能已冻结，可进入小样本实际使用；最终记录见第 10 节。

## 1. 完成结论

用户现在可以选一个已有的普通 PDF 文件夹：人工最短路径是安装后运行 `papers init "<库根>"`，Agent 路径是先读统一的 [paper-library Skill](../../skills/paper-library/SKILL.md)，盘点后先预览再提交。根目录和多层子目录都能原地登记；新 PDF 放回原来的子目录后，`scan --recursive` 可见，`plan-import` 只新增未登记文件。原有 ID、阅读状态、链接、标签、笔记关系和 PDF 位置不会被改写。

首轮定义的功能、自动化回归、安装后的命令验收和浏览器副本回归均通过；未通过的必测项为零。实测范围与未人工复验的环境边界见第 6 节。复审修复后的最新验证见第 8 节。

## 2. 实际改动

### 2.1 先保护已有网页

- [render.py](../../src/paper_library/render.py) 识别本工具生成的新旧页面：标题与内嵌目录数据是兼容签名，不依赖某个版本号或新增持久字段。普通同名网页、损坏页面、目录、链接等无法确认归属的情况全部拒绝覆盖。
- [library.py](../../src/paper_library/library.py) 在生成目录计划前检查，在提交前与写 `library.json` 前复查；`build` 在渲染前和替换页面前也检查。`init`、`migrate`、原地导入、后续状态/链接写入和重建共用这一保护。
- 首次建库遇到无关网页时不会创建分类目录、`library.json` 或半成品库；预览后才放入同名网页，也会在 `apply` 的写入前被拦截。存在有效目录时，旧版本工具生成的页面仍可重建；缺少目录文件的旧网页保护见第 8 节，原网页字节在冲突场景中保持不变。

### 2.2 共用一种递归盘点

- [inventory.py](../../src/paper_library/inventory.py) 增加递归遍历，`papers scan --recursive` 可列出根目录和多层目录中未登记的 PDF。`plan-import` 复用同一盘点。
- 默认 `scan` 仍保持轻量，不自动登记所有深层新文件；但会核对已登记文件的实际路径，所以散放或嵌套的已登记文件不再出现在 `missing`，`check` 也不会误报。
- 链接（含 Windows junction）不跟随；库外目录实测被跳过并写入 `skipped`；隐藏目录、循环、工具自身检出目录、常见缓存、`assets` 不纳入。收件箱只保留原语义，递归列表和导入都不重复处理它。
- 仅联机文件仅报告 `online_only`，不读字节、不计算摘要；原地导入把它列为 `review` 等用户将其设为本地可用，不会触发占位下载。

### 2.3 原地导入与简化 `init`

- 新增 [importer.py](../../src/paper_library/importer.py)，[library.py](../../src/paper_library/library.py) 和 [cli.py](../../src/paper_library/cli.py) 接入 `plan-import`、`plan-import --choices`、`init [directory]`。
- `papers --root "<库根>" plan-import` 只预览，沿用现有 `apply` 的写入锁、修订/摘要绑定、审批计划、恢复和幂等。计划只登记原路径，不产生复制/移动操作；`apply` 只新增目录、缺失的库内 README 和页面，不改原 PDF。新分类或空库所需的 `00_待读论文`、`01_未分类` 只在提交时创建。
- 新库与已有库使用同一个导入器。已有库只追加未登记文件；用户通过 `--choices` 对已有文件提出的覆盖只进入 `review`，不覆盖人工字段。选中文件可覆盖 `collection`、`tags`、有依据的 `title`，定义新分类或复用已有目录；未知分类、缺少依据、越界路径、重复选择直接拒绝。
- 首次导入默认每个不同内容的实际 PDF 一条记录，标题取文件名、历史状态 `unknown`、语言/角色 `unknown`，不猜作者、年份、版面或发表信息。`title_provisional` 只出现在当次结果中，没有新增持久字段。
- 先比内容摘要：已有或本批相同内容跳过并给出原登记路径；同名不同内容分别登记；后续再复制已有文件也仍只报告重复。原地导入重复运行没有新增时返回 `unchanged`，不增修订。
- `papers init "<库根>"` 可直接处理空目录或普通 PDF 目录，内部复用同一导入器；已有库只返回复用与增量提示。保留原无参数 `init` 的编号目录空库流程；遇到旧 README 清单只提示迁移，不写入。显式目录 `init` 不写本机配置，`config.json` 保持原值或不存在。
- [validation.py](../../src/paper_library/validation.py) 仅放宽“文件必须直接位于其分类目录内”的关系限制：主分类仍必须在 `collections` 中存在，路径仍由存储层、JSON Schema 与引用校验约束扩展名、唯一性、越界和 Windows 保留名。原有分类与归档目录映射不变，Schema 文件无需改形状。

### 2.4 批量阅读状态

- 在 [library.py](../../src/paper_library/library.py) 的现有单篇状态逻辑旁加入轻量 `plan_status`，[cli.py](../../src/paper_library/cli.py) 接入 `plan-status <文件>`；没有新增状态规划模块。
- 文件是数组，每项字段为 `paper_id`、`expected_status`、`status`、`rule`。预览用 `add`、`skip`、`review` 表示变更、无变化、需复核；旧的预期不符、无法定位、无效状态、缺少依据、同一 ID 的重复或矛盾项都不写入，其他明确条目可继续。
- 有变化的整个批次只写一份计划、只提交一次、`revision` 只加一；无变化不写目录。重放已应用计划是 `already_applied`；在状态计划之后发生网页/链接等修改时旧计划过期，不能覆盖后来编辑。单篇 `status` 和网页批量标注保留。

### 2.5 Skill、README、示例与版本

- 新增唯一入口 [skills/paper-library/SKILL.md](../../skills/paper-library/SKILL.md) 和四份简短指南：[安装](../../skills/paper-library/references/installation.md)、[整理](../../skills/paper-library/references/organization.md)、[补录](../../skills/paper-library/references/enrichment.md)、[扩展](../../skills/paper-library/references/extension.md)。主入口只识别意图、授权边界和路由；安装先盘点、集中询问三类决定、先离线交付再按授权复用 `plan-links`。
- 旧的 `skills/organize-papers/SKILL.md` 入口已移除，空目录已清理；原迁移专用提示 [legacy-hints.json](../../templates/legacy-hints.json) 与 [migration.py](../../src/paper_library/migration.py) 的旧格式适配保留，不进入通用推荐。
- [templates/library-readme.md](../../templates/library-readme.md) 去掉个人目录编号、学科和团队习惯，保留通用分类、查重、状态、笔记与恢复约定；只用于新库或明确要求替换的迁移，已有库 README 及用户原始 README 不改写。
- 重构 [README.md](../../README.md)：首屏是 Agent 安装用语与最短人工命令；说明普通目录、空目录、旧清单、已有库、再次运行、增量导入、批量状态、可选补录、只读与授权编辑、常见错误处理和恢复。不要求普通用户手写 JSON。
- 新增 [导入选择示例](../../examples/import-choices.example.json)、[状态示例](../../examples/statuses.example.json)；原提议、链接示例继续使用。Skill 与 README 只写实际可用的命令。
- [pyproject.toml](../../pyproject.toml) 版本由 `0.1.0` 升至 `0.2.0`，未构建或发布发行包。

## 3. 新增或变化的用户接口

| 接口 | 行为 |
| --- | --- |
| `papers init "<库根>"` | 处理空/普通目录；复用同一原地导入器；不改默认库。无参数 `init` 保留。 |
| `papers scan --recursive` | 默认不递归登记；此选项只读列出根及多层未登记 PDF，仍不读正文。 |
| `papers --root "<库根>" plan-import [--choices "<文件>"]` | 为未登记 PDF 预览原地登记；`--choices` 只覆盖分类、标签、有依据的题名，可声明新分类。 |
| `papers --root "<库根>" plan-status "<文件>"` | 按 ID 批量预览；字段 `paper_id`、`expected_status`、`status`、`rule`；确认后仍用 `apply`。 |
| 既有 `apply` / `recover` / `build` / `check` | 参数兼容；内部增加受控目录创建、首次建库 README 和页面归属复查，原复制/移动、迁移、状态、链接流程继续。 |

没有添加 `doctor`、`title_status`、长期偏好系统、统一 `summary`、独立状态规划模块、联网服务或界面改版。原有网页 CSS、JS 和模板布局未改，仍为静态离线页面。

## 4. 测试与实测

### 4.1 Python 与文档回归

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
python -m unittest discover -s tests -v
```

**首轮结果：61 项全部通过，最终复跑 5.225 秒。** 基线 22 项全部保留并通过，首轮新增 39 项覆盖以下行为（复审后总数为 80 项，见第 8 节）：

- [test_inplace.py](../../tests/test_inplace.py)：无关页面在 `init`、`migrate`、预览后新增冲突、`build`、状态更新时均保留；本工具旧页面可重建；默认/递归视图；已登记嵌套文件不缺失；缓存、工具目录、收件箱排除；真实目录 junction 到库外被跳过；仅联机补丁下禁止打开 PDF；新库原地导入、原字节与修改时间不变；已有库增量、字段/ID/状态/链接保留；重复版本与同名异文；后续复制重复；自定义分类/标签/题名；未知分类拒绝；已有/不存在选择项复核；显式空目录初始化；旧清单重定向；提交前目录创建的中断恢复。
- [test_status_plan.py](../../tests/test_status_plan.py)：批次一次修订、无变化/空数组不增修订、旧值不符/未知/非法/重复矛盾复核、其他明确项继续、链接编辑后旧计划过期、提交后中断只恢复一次。
- [test_cli.py](../../tests/test_cli.py)：真实子进程走安装后最短命令等价流程；`config` 默认库不被显式 `init` 修改；递归发现 C、首次导入、重复无变更、批量状态、补链接、页面内链接可见与 `check`；页面冲突退出码 2 且无半成品。
- [test_skill_contract.py](../../tests/test_skill_contract.py)：唯一 Skill、四份引用、本地链接、通用文档无个人习惯、双路径 README、示例字段与禁用范围检查。它是结构检查，不冒充真实 Agent 对话质量验证。

### 4.2 实际安装后的命令与浏览器验收

使用新增的 [acceptance_installed.py](../../tests/acceptance_installed.py)：把项目复制到系统临时目录，创建独立虚拟环境，通过 pip 安装项目副本并用其中的 `papers.exe` 执行；全部测试库和 `PAPERS_HOME` 都是新的临时目录。命令：

```powershell
# 若 Playwright 不在默认搜索路径，请将 NODE_PATH 指向本机的 node_modules。
python tests/acceptance_installed.py --browser
```

实际输出：

```json
{"installed_version": "0.2.0", "empty_init": "ok", "protected_page": "ok", "manual_flow": "ok", "agent_flow": "ok", "legacy_flow": "ok", "browser": "passed on disposable copy"}
```

这次验收观察到：

| 场景 | 实测结果 |
| --- | --- |
| 空目录 `init` | 生成空目录与页面，修订 1；本机配置未创建/未更换。 |
| 临时目录自有 `index.html` + PDF，运行 `init` | 退出码 2，原网页字节不变，未写 `library.json`。 |
| 根目录 `A.pdf`、`资料/2025/B.pdf` | 人工与 Agent 两条独立路径各登记 2 篇；SHA-256 与 `mtime_ns` 前后不变，页面含嵌套文件路径。 |
| 人工路径：批量标注 A、B 再补官方项目链接 | 导入修订 1 → 状态批次修订 2（一次）→ 链接修订 3；页面含项目网址。 |
| 再放 `资料/2025/C.pdf`，递归盘点并导入两次 | 首次只新增 C，修订 4；第二次 `results: []`、`unchanged`，前两篇记录逐字段保持；之后 `check` 无问题且计 3 篇。 |
| Agent 路径：同一组三篇，`--choices` 自定义分类/标签/题名，再批量状态与同一链接 | 最终三篇、文件关联、阅读状态和项目链接与人工路径一致；有依据题名不带 `title_provisional`。原件不变。 |
| 旧 README 清单迁移 | 计划可用，提交后一篇 `unknown`，旧 README 原文保留，原件不变，`check` 无问题。 |
| 浏览器回归 | Playwright 1.62.1 在本机 Node.js 26.7.0 上，对安装后生成的三篇论文副本运行既有 `status_editor.cjs` 通过；原测试库的 `library.json`、`index.html` 字节未变。 |

运行环境为 Windows、Python 3.14.9、Node.js 26.7.0、本机 Chrome（浏览器脚本使用模拟目录选择器）。未使用 `.local` 旧测试库或任何真实论文库来产生上述结果。

## 5. 变更文件清单

因项目目录不是 Git 仓库，无可提交的 Git diff；以下为本轮实际变更盘点。

| 类别 | 文件 |
| --- | --- |
| 新增源码 | [importer.py](../../src/paper_library/importer.py) |
| 修改源码 | [render.py](../../src/paper_library/render.py)、[inventory.py](../../src/paper_library/inventory.py)、[validation.py](../../src/paper_library/validation.py)、[migration.py](../../src/paper_library/migration.py)、[library.py](../../src/paper_library/library.py)、[cli.py](../../src/paper_library/cli.py) |
| 新增文档与示例 | `skills/paper-library/SKILL.md`、该目录下四份参考指南、[导入选择示例](../../examples/import-choices.example.json)、[状态示例](../../examples/statuses.example.json)、本报告 |
| 修改文档与模板 | [README.md](../../README.md)、[templates/library-readme.md](../../templates/library-readme.md) |
| 新增测试 | [test_inplace.py](../../tests/test_inplace.py)、[test_status_plan.py](../../tests/test_status_plan.py)、[test_skill_contract.py](../../tests/test_skill_contract.py)、[acceptance_installed.py](../../tests/acceptance_installed.py) |
| 修改测试 | [test_cli.py](../../tests/test_cli.py) |
| 移除 | `skills/organize-papers/SKILL.md` 及其空目录 |
| 仅版本元数据 | [pyproject.toml](../../pyproject.toml) → `0.2.0` |

首轮明确未改：[library.schema.json](../../library.schema.json)（原 `relative_path` 已允许嵌套路径，数据形状和 `schema_version: 1` 不变）、[planner.py](../../src/paper_library/planner.py)、`templates/index.html`、`catalog.js`、`catalog.css`、`editor.js`、[ARCHITECTURE.md](ARCHITECTURE.md)、[ARCHITECTURE-v2.md](ARCHITECTURE-v2.md)、原迁移提示及用户审核的 [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md)。其中 [storage.py](../../src/paper_library/storage.py) 在复审阶段新增保留名校验，详见第 8 节。

## 6. 未覆盖边界、限制与后续

- **无未通过的必测项。** 真实浏览器文件夹授权弹窗、OneDrive/其他同步客户端的真实占位文件、实际只读 ACL 未在本轮人工操作；仅联机路径用受控属性模拟并断言未打开 PDF，真实目录 junction 已测试，浏览器选择器由既有脚本模拟。默认统计与构建环境已实测，未在 Python 3.11 的其他版本矩阵上复跑。
- 0.2.0 读取旧库、旧网页与旧清单；被原地导入到非分类目录的新式记录需要 0.2.0 的校验器，旧 0.1.0 CLI 会拒绝这类路径。旧库本身不被强制迁移或改写，升级命令行工具即可继续。
- 初始导入只登记引用，不物理重排、重命名或删除既有 PDF；后续按内容推荐由 Agent 提议并经选择文件确认，CLI 不调用模型。新分类需要目录时会创建空目录，未选择时按 README/指南写明的保守归类规则处理。
- 补录联网查找仍由获授权的 Agent 在库外进行；用户跳过时没有网络调用，已有不同链接不覆盖。长期自动重试、自动迁移真实库和后台同步不在本轮。
- `doctor`、`title_status`、偏好系统、统一 `summary`、独立状态模块、界面改版与 2.0 扩展均按实施决定未做，不算本轮故障。后续只建议先收集真实小样本的安装反馈，再由用户决定是否推进这些独立事项；本轮没有开始 2.0。

## 8. REVIEW-1.5 程序侧修复记录（最新）

> 本节对应 2026-12-21 的 [REVIEW-1.5.md](REVIEW-1.5.md)。分工遵循评审第 7 行：Skill、其专项测试、README 的 Agent 安装部分未改；程序修复、程序回归和人工说明由本轮完成。包版本仍为 `0.2.0`，未发布。

### 8.1 四项 P1：修复前复现与修复后结果

先在原程序上运行新增的 [test_review_fixes.py](../../tests/test_review_fixes.py)（19 个测试方法），复现了评审问题，再修改程序：

| 评审项 | 修复前实测 | 修复后结果与回归 |
| --- | --- | --- |
| **P1-1 缺目录文件时覆盖有标注旧网页** | `initialize_at`、`plan_import`、缺失目录后的 `migration_plan` 均未抛错；会回到修订 1 并替换旧页。预览后才出现本工具旧网页，`apply` 也未被拦截。 | [render.py](../../src/paper_library/render.py) 的页面检查现在同时看目录是否存在：已有本工具生成的网页但无 `library.json` 时，预览、提交前和写目录前都拒绝，提示保留网页、等同步或恢复目录。`init`、`plan-import`、`migrate` 均覆盖；恢复原目录字节后 `build` 保留原 ID、`read` 和项目链接。已有有效目录时的正常重建继续可用。 |
| **P1-2 限定范围与写入不一致** | **不是程序 `apply` 的缺陷**：新增回归在旧代码上已通过——预览 A 后再放 B，提交原计划只登记 A。问题在于旧指南把仅覆盖元数据的 `--choices` 当筛选器，以及预览后改用 `init` 会生成新计划。 | 按评审“暂不要求新增白名单接口”，命令行形态保持不变；`--choices` 仍只覆盖分类、标签、题名，不筛选文件。回归确认原计划的 A 的 ID、标签、题名、分类均与预览一致，B 保持未登记；再次预览才只新增 B。人工说明同步写明“每次只提交核对过的原计划，不能缩小范围时停在预览”。只登记 C 时，须按 Codex 已修正的指南不提交同时列出 B、C 的宽计划。 |
| **P1-3 普通 README 被误判／GBK 卡住安装** | 普通根目录链接、普通嵌套链接均被要求 `migrate`；GBK README 在初始化时抛 `UnicodeDecodeError`。普通目录显式 `migrate` 会落到空 `collections` 的校验错误。 | [migration.py](../../src/paper_library/migration.py) 只有在“发现顶层编号分类目录”且“README 的待办 PDF 链接指向这些分类”时才判为旧清单；非 UTF-8 归类为无法判定，不再抛异常。普通根链接、普通嵌套链接、GBK 说明均由 `init` 正常登记，README 原字节不变，并输出 `notices` 说明保留及可用的 `plan-import`／`init` 入口。合法旧清单仍转 `migrate`；旧清单缺文件仍 `plan=None`、`missing`/`issues` 可见，不生成计划。显式 `migrate` 遇到普通或非 UTF-8 说明改为明确错误与原地入口。 |
| **P1-4 扫描未完成却显示成功** | 模拟 `secret` 目录列举抛 `PermissionError`：`init` 仍返回修订 1，结果没有 `incomplete`；CLI 预览也没有该字段。隐藏目录中的论文随后既不在目录，也没有提示。 | [inventory.py](../../src/paper_library/inventory.py) 将影响完整性的读取失败记录为 `{path, reason, retry}`；缓存、隐藏目录、链接等正常跳过不进入该列表。预览计划、`init`/`apply` 结果及 CLI 输出现在带 `incomplete`（以及对应的 `issues`）；可提交已读到的文件，但命令不再表现为完整成功（有 `issues` 时退出码为 1）。恢复访问后重新 `plan-import` 只新增遗漏论文，修订 1 → 2，完整时不再带问题字段。 |

#### 四项 P1 的关键实测

1. **缺目录旧页**：登记 A → 设为 `read` → 加官方项目链接 → 移走 `library.json`。`init`、`plan-import` 均报缺少 `library.json`，不写目录也不改旧页；把同一旧页放到预览 A 的目标目录，原 `apply` 被阻止且未创建分类目录。合法旧库缺目录时再次 `migrate` 同样被阻止。恢复原目录字节后 `build`、`check` 成功，原 ID、`read`、链接和页面内容都在。相关回归：`MissingCatalogPageTest` 的 3 项。
2. **范围稳定**：预览只含 A（有确认标签与题名），然后放 B；原 `apply` 后目录只有预览中的同一 A 记录，修订 1，B 仍可在递归盘点中看到且未登记；新计划才把 B 加为修订 2，A 的标签不变。`--choices` 未变成白名单。相关回归：`PreviewScopeTest`。
3. **README**：普通根目录链接和嵌套链接均返回 `notices.code=readme_preserved`；GBK 返回 `readme_unreadable`；三者原文 SHA 级别字节断言相等、论文均成功登记。合法旧清单仍 `migrate`；缺文件的旧清单仍要求复核。相关回归：`ReadmeDetectionTest` 的 5 项。
4. **不完整扫描**：模拟拒绝访问后 `init` 的 `incomplete[0]["path"]=="secret"`、原因含拒绝信息、带恢复后重跑的说明，`issues` 非空，只有 `good.pdf` 已登记。恢复后下一次预览/提交只新增 `secret/a.pdf`。`cli.execute` 预览的输出、保存的计划 JSON 与提交结果均含该信息。相关回归：`IncompleteScanTest` 的 2 项。

### 8.2 四项 P2：同轮完成

| 项目 | 修复 |
| --- | --- |
| **保留目录名** | [storage.py](../../src/paper_library/storage.py) 统一识别根保留文件与目录冲突副本名；[importer.py](../../src/paper_library/importer.py) 在预览阶段按大小写不敏感规则拒绝 `index.html`、`library.json`、`README.md`、`README.legacy.md` 以及 `library-*.json` 等冲突副本名。[library.py](../../src/paper_library/library.py) 在预检和 `_commit` 任何复制、目录创建之前再次校验。测试覆盖 6 个保留/冲突名与直接传入非法计划。 |
| **默认归类** | [importer.py](../../src/paper_library/importer.py) 仅当 PDF 的顶层目录与已有分类文件夹同名时直接映射；无直接映射且无显式选择一律进入“未分类”。新库无现成“未分类”时取空闲编号创建 `<编号>_未分类`，已有 `01` 被占用就用 `02`；不再猜测唯一或编号最小的分类。实测 `10_Math/ABC.pdf` → `10`，根目录 `Other.pdf` → `01_未分类`；已有库只有 `11_显式主题` 时，新散放论文不会落入 `11`，而会创建未分类。 |
| **内容摘要复核** | [library.py](../../src/paper_library/library.py) 的新计划只记录本次原地新增文件 `inplace_hashes`。`_check_base` 在其预检与提交前复核本地内容摘要，文件仅联机或同大小、同 `mtime` 但内容变化时要求重新预览；不读取既有登记文件或仅联机占位。测试把 A 改成同字节数、恢复原 `mtime_ns`，旧计划被拒绝且未创建目录/目录文件；重新预览后保存新摘要。另一个测试确认补 C 时只有 C 被计算摘要。 |
| **候选比较性能** | [importer.py](../../src/paper_library/importer.py) 复用本次盘点结果按大小分组已有文件，只对同大小候选重新核对指纹/摘要，无持久缓存。合成 100 个已有文件与 10 个大小均不匹配的新文件：修复前调用 `fingerprint` **1020 次**（旧文件 1000 次），修复后 **20 次**且全属于 10 个新文件（每个前后各一次），旧文件重核 0 次。 |

### 8.3 CLI 调用形态与行为差异（请 Codex 同步）

命令名和参数**没有改名或新增**；仍不需要白名单参数。以下是调用方可见的新增输出和行为差异：

| 命令／情景 | 现在应如何理解与处理 |
| --- | --- |
| `papers scan --recursive`（及默认 scan） | 返回结果新增 `incomplete: [{path, reason, retry}]`；相应错误也在 `issues`。正常跳过的 `skipped`（链接、缓存）不属于 `incomplete`。 |
| `papers --root ... plan-import [--choices ...]` | 正常时仍有 `plan`、`results`。若扫描不完整，额外返回 `incomplete`、`notices`（如 README 被保留）以及非空 `issues`；CLI 退出码为 1，但计划文件仍可存在并可部分提交。Agent 必须把它当“预览不完整”，先报告缺失目录/原因/重试，不能称为完整成功。 |
| `papers init "<目录>"` / `papers apply "<计划>"` | 正常返回字段不变。`notices` 可能出现于新库首次接管普通或非 UTF-8 README；`incomplete` 与非空 `issues` 表示只完成可读部分，且退出码为 1。若写入的是部分成果，页面/已登记记录可能已存在，不能当零写入。 |
| 仅有本工具旧网页、无 `library.json` | `init`、`plan-import`、`migrate` 都报错并保留页面；错误含 `library.json`。不要创建新库或原计划重试，先等同步/恢复目录，再 `check` → 必要时 `build`。 |
| 普通 README／GBK 等说明 | 不再被要求迁移。新库 `init`/`plan-import` 可继续并返回 `notices.code` 为 `readme_preserved` 或 `readme_unreadable`。显式 `migrate` 对这两类返回明确错误和 `plan-import`／`init` 入口。只有结构匹配的旧清单才迁移。 |
| `--choices` | 仍只覆盖元数据，**不是范围白名单**。现在分类目录名若为保留名会在预览报错；无显式选择时“唯一或最小已有分类”不再作为兜底，只有顶层目录直接映射或未分类。 |
| 内容已变的旧导入计划 | `apply` 可能因 `inplace_hashes` 不符返回“请重新预览”，即使大小和修改时间未变；重新运行 `plan-import`，不要绕过。 |

**给 Codex 的同步事项**：`skills/paper-library/references/organization.md` 仍写“自动分配可能把散放文件放进唯一分类或编号最小的分类”，该行为已移除，请改为“顶层目录直接映射，否则未分类”；安装/整理指南可补充：`incomplete`/`issues` 表示尚未完整扫描、`notices` 只是保留 README 的信息、退出码 1 不一定是零写入，以及仅旧网页缺目录的处理。未新增命令、参数或白名单语义。按分工本轮未改 Skill 文件、`tests/test_skill_contract.py` 或 README 第 1–21 行（Agent 安装部分）；该 README 前 21 行修改前后 SHA-256 相同。

### 8.4 修复后的回归与文件边界

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
python -m unittest discover -s tests -v
```

**最终结果：80 项全部通过，8.152 秒。** 首轮 61 项全部保留，其中旧的自相矛盾用例已改正：缺目录的旧网页现在预期被阻止；迁移差异用例改为有真实旧结构但缺失文件；默认归类测试更新为新规则。新增 [test_review_fixes.py](../../tests/test_review_fixes.py) 19 项覆盖四项 P1 与四项 P2。上述 `test_skill_contract.py` 6 项由 Codex 维护并原样通过。

实际安装后的验收再次通过：

```powershell
# 若 Playwright 不在默认搜索路径，请将 NODE_PATH 指向本机的 node_modules。
python tests/acceptance_installed.py --browser
```

```json
{"installed_version": "0.2.0", "empty_init": "ok", "protected_page": "ok", "manual_flow": "ok", "agent_flow": "ok", "legacy_flow": "ok", "ordinary_readme": "ok", "missing_catalog_page": "ok", "browser": "passed on disposable copy"}
```

本轮复审修改的程序文件：`storage.py`、`render.py`、`inventory.py`、`migration.py`、`importer.py`、`library.py`、`cli.py`。程序测试/验收：[test_inplace.py](../../tests/test_inplace.py)、[test_library.py](../../tests/test_library.py)、新增 [test_review_fixes.py](../../tests/test_review_fixes.py)、[acceptance_installed.py](../../tests/acceptance_installed.py)。文档：[README.md](../../README.md) 的人工安装/排错部分、[templates/library-readme.md](../../templates/library-readme.md)、本报告。未改：`skills/` 全部、`tests/test_skill_contract.py`、README 的 Agent 安装部分、[library.schema.json](../../library.schema.json)、[DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md)、[REVIEW-1.5.md](REVIEW-1.5.md)、页面模板/样式/JavaScript、`pyproject.toml`（仍 `0.2.0`）。

**未通过项与限制：** 必测项无失败；未做真实 OneDrive 同步/ACL 或真实浏览器文件夹授权弹窗实测，权限拒绝与缺目录用独立临时库、受控异常和移出 `library.json` 复现，浏览器仍用既有 Playwright 脚本与模拟目录选择器。新的“默认归类”规则已由程序执行，但 Codex 维护的 Skill 文案尚未同步（见 8.3）；这是待分工方更新，不是程序回归失败。范围白名单按评审明确未新增：若 B、C 都符合且用户只要 C，必须按已修正指南停在预览，不提交会同时登记两者的原计划。

## 9. REVIEW-1.5-R2 程序侧修复记录（最新）

> 对应 2026-12-22 的 [REVIEW-1.5-R2.md](REVIEW-1.5-R2.md)。范围保持轻量：不新增命令、参数、依赖、常驻服务或数据字段，不改界面/Schema/版本。Skill 全部及其专项测试、README 的 Agent 安装段未改。

### 9.1 两项 P1：修复前复现与修复后结果

先在原 0.2.0 程序上运行新增 [test_review_r2.py](../../tests/test_review_r2.py) 的前 12 项：只有“旧网页较旧可重建”和“真实旧清单缺件仍拦截”2 项通过，其余 10 项失败或报错，复现了两项 P1 和三项 P2。修复后该文件共 13 项全部通过。

#### P1-1：原目录仍在的失效原地导入 `pending` 再也无法正常写入

- **修复前实测**：新库、增量库分别放入新 PDF 并预览，在 `atomic_write(pending.json)` 正常落盘后立即替换该 PDF（保持大小和修改时间）。首次 `apply` 报“源文件内容已变化／指纹变化”，但 `pending.json` 留下；`recover` 重复同一错误。之后的 `plan-import` 可以生成新计划，却被“上次提交未完成，请先执行 recover”阻断，单篇标注同样受阻。3 项待恢复回归均失败。
- **程序修复**：[library.py](../../src/paper_library/library.py) 新增严格限定的作废路径，只处理同时满足以下条件的待处理任务：目录尚未提交；计划是原地登记（有 `inplace_hashes`、`copies` 为空）；没有 `--move`／替换 README 授权；计划中待创建的任何目录都尚未出现。此时才把 `pending` 标为 `invalidated` 保存到库外 `PAPERS_HOME` 工作目录的 `<计划摘要>.invalidated.json`，记录原计划、任务、原因，再移除 `pending.json`。计划文件、源 PDF、目录文件、快照均不删除。
- **正常使用**：首次提交在源文件变化后即安全作废，并报错提示“尚未创建目录或文件，已安全作废保留诊断，请重新预览”；也兼容旧版本遗留的无副作用 `pending`——`recover` 会作废并说明，新计划直接 `apply` 也可先确认旧计划已失效、作废后再提交新计划。不会返回虚假的成功，也不新增 `state: invalidated` 结果。
- **保守边界**：已提交目录、有空目录或复制目标等副作用的计划绝不走该分支；有副作用仍是原 `recover` 机制。通用异常不会清 `pending`。已提交目录后的构建失败、收件箱复制/移动、迁移与目标冲突恢复等原测试全部继续通过。
- **修复后实测**：新库重新预览提交后修订 1、原新文件的新摘要入库，再标 `read` 修订 2；增量库失败前后 `library.json`、`index.html` 字节不变且 `check` 无问题，重新预览后新增为修订 2、标注为修订 3。诊断记录存在且原 `pending.json` 已移除；无新目录、页面或目录文件提前产生。相关回归：`StalePendingTest` 的 4 项。

#### P1-2：有效的旧目录覆盖修订更新的网页

- **修复前实测**：A 首次建库为修订 1、状态 `unknown`；标为 `read` 后网页和目录为修订 2；只把目录恢复为修订 1、保留修订 2 网页。此时 `build` 成功并写回修订 1／`unknown`；状态更新和导入也没有被阻止。同修订 2 但网页状态被改为 `unread` 时，`build` 仍直接覆盖。
- **程序修复**：[render.py](../../src/paper_library/render.py) 复用内嵌目录解析，新增页面修订与内容比较：忽略 `generated` 生成时间和各笔记的 `preview`，仅比较目录数据、ID、阅读状态、链接、标签、笔记关系等。网页修订大于当前 `library.json` 时拒绝并提示等待同步或核对备份；同修订但规范化内容不同也拒绝；网页较旧才允许从有效目录重建。
- **基准正确**：[library.py](../../src/paper_library/library.py) 的写前检查使用**提交前磁盘上的当前目录** `self.data`，不是在旧修订上加一后的计划目标。计划预览、`_preflight`、`_commit` 在任何目录/页面写入前和 `build` 均复用该比较，所以状态更新不会被新计划修订号掩盖；`_commit` 也在目录创建前复核一次，缩小并发窗口。
- **修复后实测**：网页 2、目录 1 时，`build`、状态更新、导入都在写入前报错，双方字节和目录修订不变；目录仍为修订 1、网页仍为修订 2。将目录恢复为修订 2 后 `build`、`check` 成功，原 ID、`read` 保留。反向网页 1、目录 2 可以重建为修订 2／`read`；同修订仅改生成时间可以正常重建，同修订状态分歧则阻止 `build` 和状态更新并保留双方。相关回归：`PageCatalogConflictTest` 的 3 项。

### 9.2 三项 P2：轻量处理结果

| 项目 | 最小修改与实测 |
| --- | --- |
| **旧清单识别与迁移器路径对齐** | [migration.py](../../src/paper_library/migration.py) 只把“顶层编号分类下、直接两段 Path 的 PDF 待办链接”认作旧清单；`10_Papers/2025/A.pdf` 这类多层链接不再触发迁移。`init` 原样保留 README，以普通目录登记该嵌套文件并给出 `readme_preserved`；显式 `migrate` 仍有明确的非旧清单入口。直接结构且缺件的真实旧清单仍被拦截、列出 `missing`、不生成计划。没有扩展嵌套迁移，也没有改动归档复核规则。 |
| **所有返回路径保留诊断** | [library.py](../../src/paper_library/library.py) 统一 `plan_diagnostics` 提取 `incomplete`、`notices`、`issues`；[cli.py](../../src/paper_library/cli.py) 复用同一函数。`apply` 的首次提交、`unchanged`、`already_applied` 均保留该计划原始遗漏/提示字段。移走收件箱且无新增时，`apply` 虽为 `unchanged` 仍返回 `incomplete` 与非空 `issues`；有新增时首次提交及重放同计划均为退出码 1 且诊断不丢。恢复收件箱后新预览干净；`notices` 在 `already_applied` 也保留。 |
| **减少新增文件摘要重复读取** | [library.py](../../src/paper_library/library.py) 将轻量 `fingerprint` 核查与完整 `file_hash` 分开：盘点预演仍为每篇新增算 1 次；提交只在新计划写入任何目录或目录文件之前的 `_verify_inplace_content` 完整算 1 次，并前后复查元数据；预检、提交前段和最终快速复核只验大小/修改时间等元数据，不再重复读新 PDF。测试两篇新 PDF：预览 2 次、提交从 6 次降为 2 次（每篇总读取从 4 遍降为 2 遍），总计 4 次；同大小同修改时间替换内容仍被拒绝且不得产生目录副作用。 |

### 9.3 命令返回值与同步事项（请 Codex 知悉）

没有新增/改名命令或参数，也没有新增白名单；以下均为现有命令的返回/退出行为差异：

| 命令／情景 | 最新行为 |
| --- | --- |
| 无副作用原地导入首次遇到源文件变化 | `apply` 退出码 2，stderr 含“安全作废”；`pending.json` 已清除，诊断文件为库外 `<PAPERS_HOME>/<库摘要>/<计划摘要>.invalidated.json`。重新检查文件并运行新的 `plan-import`，再 `apply` 新计划即可，无需先反复 `recover`。没有成功 JSON 返回。 |
| 旧版本遗留的无副作用失效 `pending` | 运行 `recover` 也会安全作废并报同一类错误；直接 `plan-import` 后 `apply` 新计划会先核对旧计划确实失效并完成作废，再提交新计划。已提交或已有副作用的 `pending` 仍要求原恢复流程。 |
| `apply` 返回 `unchanged` / `already_applied` | 现在保留该计划原有的 `incomplete`、`notices`；有 `incomplete` 时同时带 `issues`，CLI 退出码为 1。`unchanged` 表示这次没有写入，不表示先前遗漏已消失；恢复访问后需重新预览。 |
| 网页比当前目录新，或同修订但内容不同 | `build`、状态/链接等提交、导入均在写入前失败（退出码 2），双方保留。网页较旧允许重建。同修订比较忽略生成时间与笔记预览，不忽略 ID、状态、链接等。 |
| 多层 README 链接（编号目录下再有子目录） | 不再要求迁移；`init`／`plan-import` 按普通说明保留 README 并原地登记。只有直接 `编号分类/文件.pdf` 的旧结构才走 `migrate`。 |
| `apply` 的完整摘要读取 | 每篇新增在预览一次、提交最终验证一次；不再在预检/提交前段重复读取。 |

**给 Codex 的同步事项**：`skills/paper-library/references/organization.md` 的恢复段目前写“recover 仍报源文件变化则保留计划日志并报告阻塞”，对**无副作用原地登记**现已由程序安全作废，应改为按错误提示重新预览；已提交、复制、移动或已创建目录的仍报告受阻。`installation.md` 中关于 `migrate` 把嵌套文件报 `missing` 的提醒可注明：现在识别器只认迁移器支持的直接两段清单，嵌套链接按普通说明原地登记。其余网页修订比较、`incomplete` 在 `unchanged/already_applied` 保留的说明已与新程序一致。按分工本轮未改 Skill 文件及 `tests/test_skill_contract.py`；README 只改人工安装段，Agent 段前 22 行修改前后 SHA-256 相同。

### 9.4 回归、实装验收与文件边界

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
python -m unittest discover -s tests -v
```

**最终结果：93 项全部通过，9.079 秒。** 首轮/复审的 80 项与原有用例全部保留；新增 [test_review_r2.py](../../tests/test_review_r2.py) 13 项，Skill 专项测试仍由 Codex 维护并原样通过，本轮 Windows 目录联接也实际执行通过，无跳过。

```powershell
# 若 Playwright 不在默认搜索路径，请将 NODE_PATH 指向本机的 node_modules。
python tests/acceptance_installed.py --browser
```

```json
{"installed_version": "0.2.0", "empty_init": "ok", "protected_page": "ok", "manual_flow": "ok", "agent_flow": "ok", "legacy_flow": "ok", "ordinary_readme": "ok", "missing_catalog_page": "ok", "browser": "passed on disposable copy"}
```

本轮修改的程序文件：[render.py](../../src/paper_library/render.py)、[migration.py](../../src/paper_library/migration.py)、[library.py](../../src/paper_library/library.py)、[cli.py](../../src/paper_library/cli.py)。新增程序回归：[test_review_r2.py](../../tests/test_review_r2.py)。人工说明：[README.md](../../README.md) 第 23 行以后、[templates/library-readme.md](../../templates/library-readme.md)、本报告。明确未改：`skills/` 全部、`tests/test_skill_contract.py`、README Agent 段、Schema、`importer.py`、`storage.py`、`inventory.py`、`pyproject.toml`（仍 `0.2.0`）、页面模板/样式/JavaScript、`DEVELOPMENT_PLAN.md`、两份评审文档。

**未通过项与限制**：必测项无失败。真实 OneDrive 同步错序、真实 ACL 与真实浏览器授权仍未人工复验；“在 pending 落盘后源文件变化”用包装 `atomic_write` 的合成场景复现，移走收件箱用临时目录改名复现，摘要次数与字节保持不变均由自动化断言验证。安全作废只覆盖无副作用的原地登记；只要已有目录或其他副作用，程序不会猜测清理，仍保留原恢复/保留双方策略。未新增手动“强制放弃”命令，未扩大功能范围。

## 10. REVIEW-1.5-R3 最终修复记录

> 对应 2026-12-22 的 [REVIEW-1.5-R3.md](REVIEW-1.5-R3.md)。本轮只做路径失效分类和混合旧清单的一致性修复，不新增命令、参数、字段、依赖或功能，不改界面、Schema、部署方式和 Skill。

### 10.1 P1：新增 PDF 改名/移动后安全作废，不再卡住恢复和写入

- **修复前复现**：在 [test_review_r3.py](../../tests/test_review_r3.py) 中先用 7 个测试方法（含新库/已有库子场景）验证现状。权限错误保留 `pending`、嵌套引用缺失时阻止预览这 2 个既有正确边界通过；其余 5 个方法失败或报错。正常写完 `pending.json` 后把 `New.pdf` 改名为 `Moved.pdf`，首次 `apply`、进程中断后的 `recover` 均从 `fingerprint -> path.stat` 抛出 `FileNotFoundError`，绕过安全作废；重新 `plan-import` 能发现新路径，但 `apply` 新计划仍报“先执行 recover”，已有论文的单篇/批量标注也被阻断。
- **最小程序修复**：[library.py](../../src/paper_library/library.py) 的 `_check_base` 和 `_verify_inplace_content` 只在读取**本次原地新增源文件**（`inplace_hashes` 中的路径）的元数据/摘要时，单独捕获 `FileNotFoundError`，转换为明确的计划失效 `ValueError`：“原地导入源文件已不存在，请重新预览 `<旧路径>`”。该 `ValueError` 才进入已有 `_retire_stale_inplace_pending` 的严格无副作用判定，诊断 `reason` 保留旧路径与“重新预览”，随后仍按原规则写 `*.invalidated.json`、清 `pending`。
- **没有扩大作废范围**：`PermissionError` 等其他 `OSError` 不捕获；临时拒绝访问仍保留 `pending`，待权限恢复后可 `recover` 成功。非原地计划、迁移/复制源文件缺失、计划文件缺失、写盘失败都没有被归为“可安全作废”。已提交、已创建目录、复制或移动中的任务仍不走该分支。
- **修复后实测**（新库、已有库分别覆盖）：
  1. **首次提交中改名**：首次 `apply` 返回退出码 2，错误含“安全作废”；`pending` 已清除，诊断记录含 `New.pdf` 与重新预览提示。原目录/网页字节不变，没有提前创建目录；重新预览只把 `Moved.pdf` 登记，已有论文仍可标 `read`，新文件也能继续标注。
  2. **进程恢复前改名**：在写完 `pending` 后注入中断，确认 `pending=true`、旧文件仍存在；改名后运行 `recover`，安全作废并保留诊断，不再循环 `FileNotFoundError`。随后新预览、提交、已有论文标注和检查均成功。
  3. **已有失效任务时直接提交新计划**：中断后改名，不先手动运行 `recover`；新计划 `plan-import` 列出 `Moved.pdf`，`apply` 先确认旧原地计划确已失效且无副作用，完成作废后提交新计划。新库最终修订 1，已有库从修订 1 增量到修订 2；原论文状态保持。
  4. **临时权限拒绝对照**：在 `pending` 后模拟 `PermissionError`，没有产生 `*.invalidated.json`，`pending` 仍在；权限恢复后直接 `recover` 成功提交，修订正常增加。
  5. 既有“提交后构建失败恢复、收件箱复制/移动、目标冲突、已创建目录恢复”等回归全部保留并通过。
- 相关回归：`MovedSourcePendingTest` 的 4 个方法，覆盖上述新库/已有库共 7 个子场景（含权限对照）。

### 10.2 P2：同一 README 的直属与嵌套链接共用一组路径

- **修复前复现**：`10_Papers/A.pdf` 与 `10_Papers/2025/B.pdf` 均存在，README 同时写两条列表链接。识别器因 A 的直属链接触发旧迁移；解析器把 A、B 都读入，但非递归盘点只看见 A，B 被列为 `missing`，`migration_plan` 返回无计划；程序又因旧清单识别拒绝原地导入，两边都卡住。
- **最小修改**：[migration.py](../../src/paper_library/migration.py) 提供统一的 `is_direct_pdf_path`（直属于分类目录的两段路径）供识别、预览和提交复核使用。`migrate` 保留“直属归档 vs 直属清单”的 `missing`/`unlisted` 检查；对清单明确写出的嵌套引用仅逐项 `inspect_path`，不递归扩大迁移范围：存在则保留为同一论文的文件路径，缺失则加入 `missing` 并阻止生成计划，不可核实则记入 `issues`。
- **提交复核同步**：[library.py](../../src/paper_library/library.py) 的迁移前复核将非递归归档集合与计划中的**直属 PDF 集合**比较，不再把明确引用的嵌套文件误当“多出来的归档”。所有来源仍逐一核指纹/摘要，因此预览后嵌套文件消失会在写入前失败，不会提交缺路径记录。
- **修复后实测**：混合清单预览 `papers=2`、`files=2`、`missing=[]`、`unlisted=[]`、`issues=[]`，提交后 A 与嵌套 B 都进入同一目录，原 README 和 PDF 字节保留，`check` 无问题；嵌套 B 缺失时预览返回 `plan=null` 且 `missing` 列出 B；预览时存在、提交前删除 B 时 `apply` 失败且无目录/页面/`pending` 半成品，恢复 B 后可重新预览并成功提交。未列出的**直属** PDF 仍由原 `unlisted` 检查拦截；仅含嵌套链接的 README 仍按普通说明原地登记，不扩大迁移范围。
- 相关回归：`MixedLegacyReadmeTest` 的 3 个方法。

### 10.3 命令与文档边界

- **没有新增或改名命令、参数、返回字段**。`apply`/`recover` 对“原地新增源路径消失”的 stderr 从底层 `FileNotFoundError` 文件系统文本变为明确的“原地导入源文件已不存在，请重新预览 `<旧路径>`”；CLI 均为退出码 2，并安全作废无副作用计划、保留库外诊断。权限拒绝仍是退出码 2 且保留 `pending`，不产生作废诊断。
- `migrate` 对“直属 + 明确嵌套”的旧清单现在可生成并提交有效计划；未新增嵌套迁移扫描范围，未明确写进清单的嵌套 PDF 不会被自动纳入。
- [README.md](../../README.md) 只更新人工安装/排错段：源 PDF 内容变化、改名、移动或删除都可触发安全作废；嵌套链接在含直属旧结构时一并核实，全部嵌套则按普通目录。 [templates/library-readme.md](../../templates/library-readme.md) 同步恢复说明。
- Codex 维护的 `skills/paper-library/SKILL.md`、四份指南及 `tests/test_skill_contract.py` 修改前后哈希一致；其当前恢复/混合清单说明已与上述行为对齐，本轮未修改。README Agent 段前 22 行哈希也保持一致。无需 Codex 为 CLI 参数做改动。

### 10.4 最终回归与阶段结论

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
python -m unittest discover -s tests -v
```

**最终结果：100 项全部通过，最终复跑 7.905 秒。** R2 的 93 项与历史用例全部保留；新增 [test_review_r3.py](../../tests/test_review_r3.py) 7 项，其中新库/已有库通过子测试分别覆盖三类 pending 路径场景。Windows 目录联接测试继续实际通过，无跳过。

```powershell
# 若 Playwright 不在默认搜索路径，请将 NODE_PATH 指向本机的 node_modules。
python tests/acceptance_installed.py --browser
```

```json
{"installed_version": "0.2.0", "empty_init": "ok", "protected_page": "ok", "manual_flow": "ok", "agent_flow": "ok", "legacy_flow": "ok", "ordinary_readme": "ok", "missing_catalog_page": "ok", "browser": "passed on disposable copy"}
```

本轮改动文件：程序 [library.py](../../src/paper_library/library.py)、[migration.py](../../src/paper_library/migration.py)；新增回归 [test_review_r3.py](../../tests/test_review_r3.py)；人工说明 [README.md](../../README.md) 第 23 行以后、[templates/library-readme.md](../../templates/library-readme.md)、本报告。未改：Skill 及专项测试、README Agent 段、Schema、页面模板/样式/JavaScript、其他程序模块、版本 `0.2.0`、部署方式与功能范围。

**未通过项与限制**：必测项无失败。真实同步客户端、真实 ACL 和真实浏览器授权弹窗仍未实测；源文件改名/中途中断使用临时库、包装 `atomic_write` 与真实 `Path.rename` 合成验证，权限拒绝用受控 `PermissionError` 验证。安全作废仍只限无副作用的原地登记，临时访问失败不会误作废，有副作用任务保留原恢复策略；旧清单仅核实明确引用的嵌套路径，不扩大扫描或迁移范围。功能保持冻结，程序及回归已就绪，可进入小样本实际使用；本轮没有对任何真实论文库执行变更。
