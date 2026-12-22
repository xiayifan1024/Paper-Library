# Paper Library 1.5 首轮代码评审

> [协作开发档案](README.md) · 历史文档，保留当时的设计、问题和结论。安装与操作请以[当前说明](../../README.md)为准。

2026-12-21 · Python 包 0.2.0 · 依据 [实施决定](DEVELOPMENT_PLAN.md) 与 [开发报告](DEVELOPMENT_REPORT.md)

**暂缓发布。** 常规安装、增量导入、批量标注和网页编辑已经跑通。本轮建议优先修复下面四个问题，保持现有架构和界面。所有复现使用独立临时库和独立 PAPERS_HOME。

**后续分工**　Skill、README 的 Agent 安装段和 Skill 专项测试由 Codex 维护。DeepSeek 负责程序修复、程序回归和人工安装说明。若 CLI 接口有变化，请在修复结果中列出命令、参数与行为差异，留给 Codex 同步指南。本轮第 2 项的指南已修正，暂不要求新增白名单接口。第 1、3、4 项仍需 CLI 侧修复。

## P1 · 发布前修复

### 1. 缺少目录文件时会覆盖含标注的旧网页

位置：[library.py](../../src/paper_library/library.py) 的 initialize_at、plan_import、save_plan，[render.py](../../src/paper_library/render.py) 的 ensure_page_replaceable，[test_inplace.py](../../tests/test_inplace.py) 第 124 行。

在临时库登记 A，设为已读并填入项目链接。将 library.json 暂存至库外，保留 index.html，模拟换机时只同步到部分文件。再次执行带路径的 init 后，修订回到 1，A 得到新 ID，状态变为 unknown，链接消失，旧 ID 在网页里也找不到了。现有测试甚至要求此时覆盖网页。

**最小修复**：初次写目录时若发现已有本工具生成的网页且缺少 library.json，停止并提示先等同步完成或恢复目录文件。该保护同时覆盖预览和提交，保留已持有有效目录时的正常 build。无需开发网页反向恢复器。

**回归**：在只有旧页时，init、plan-import、旧清单迁移均不得覆盖或重建。预览后才出现旧页也应阻止提交。恢复原目录后，重建应保留原 ID、状态和链接。

### 2. 用户限定的导入范围与实际写入不一致

位置：[安装指南](../../skills/paper-library/references/installation.md) 和[整理指南](../../skills/paper-library/references/organization.md)（首轮评审后已更新），[importer.py](../../src/paper_library/importer.py) 第 243–260 行，[library.py](../../src/paper_library/library.py) 第 120 行。

已有库同时放入 B 和 C。选择文件只列 C，预览仍返回两个 add，提交后两者均入库。当前 --choices 只覆盖字段，符合其自身定义。指南却让 Agent 用此命令只处理指定文件。另一处指南允许预览后运行 init，实测该路径会重新生成计划，未沿用确认的标签，并把预览之后新增的文件一起提交。

**最小修复**：指引 Agent 只 apply 用户核对过的那份计划。范围不符时禁止提交，明确告知当前操作覆盖全部新增文件。若需支持限定范围，可增加独立的可选相对路径白名单，保留 --choices 原有语义。人工直接 init 仅用于明确接管整个目录。

**回归**：用户只要 C 时，B 不得入库。预览 A 后新放入 B，提交原计划只能登记 A，且 ID、标签、分类与预览一致。

### 3. 普通 README 含 PDF 链接即可卡死首次安装

位置：[migration.py](../../src/paper_library/migration.py) 第 119–126 行，[library.py](../../src/paper_library/library.py) 第 117–120、138–140 行。

空目录只放 A.pdf，README.md 中写一行 `- [Paper](A.pdf)`。init 和 plan-import 均要求 migrate，migrate 却报 `$.collections 不能为空`。普通目录没有旧迁移器所需的编号分类。另测 GBK 编码 README，初始化直接报 UTF-8 解码错误。

**最小修复**：只有识别到旧分类映射与清单结构时才自动走迁移。普通说明文件应保持原字节，无法判定时说明原因并给出明确的保留 README 原地登记入口。真正的旧清单有缺失项时仍需复核。

**回归**：普通根目录链接、普通嵌套链接、非 UTF-8 说明、合法旧清单、缺失文件的旧清单分别测试，前几种均无需改名或删除用户 README。

### 4. 扫描未完成，安装仍显示成功

位置：[inventory.py](../../src/paper_library/inventory.py) 的 walk_files，[importer.py](../../src/paper_library/importer.py) 的 run，[library.py](../../src/paper_library/library.py) 的 initialize_at。

临时库有 good.pdf 和 secret/a.pdf。模拟列举 secret 时抛出 PermissionError，scan 正确报告问题，但 init 返回修订 1 和一条 add，未告知用户还有一个目录未扫描。对已登记文件的 check 也无法发现从未入库的遗漏。

**最小修复**：把影响完整性的扫描错误传给 plan-import、init 和提交结果，至少列出未扫描路径、原因及重试办法。可保留成功的部分，明确提示未完成。正常跳过的缓存不应被当作读取失败。

**回归**：拒绝访问时结果包含受影响目录，恢复访问后增量导入只增加遗漏论文。

## P2 · 同轮可顺手修复

| 位置 | 复现与结果 | 建议 |
| --- | --- | --- |
| [importer.py](../../src/paper_library/importer.py) 第 47–83 行 | 选择文件定义名为 index.html 的分类，提交会建立同名目录，随后失败，pending 保留，recover 重复失败 | 预览时按大小写不敏感规则排除 index.html、library.json、README.md 等保留名，在创建任何目录前复查 |
| [importer.py](../../src/paper_library/importer.py) 第 143–157 行 | 新库含 10_Math/ABC.pdf 和根目录 Other.pdf，两篇都被分入数学，与 README 第 68 行和安装指南不符 | 对无直接映射、无显式选择的文件使用未分类，不猜测唯一或最小编号分类。已有 01 编号时使用可用编号 |
| [library.py](../../src/paper_library/library.py) 第 293–308 行 | 预览后更换 PDF 内容，保持字节数和原修改时间，apply 仍成功，随后 check --deep all 报 mismatch | 原地新增项提交前复核计划中的摘要，文件变动时要求重新预览。仅校验本次新增项，避免读取占位文件 |
| [importer.py](../../src/paper_library/importer.py) 第 182–196 行 | 100 个已登记文件加 10 个大小均不匹配的新文件，导入器仍调用 fingerprint 1,020 次，其中 1,000 次针对旧文件 | 复用盘点结果按大小分组，只对同大小候选重新核对。无需引入持久缓存 |

## 验证记录

- 当前目录没有 Git 元数据。评审基于工作区源码和合成数据复现，未修改业务代码、测试或真实论文库。
- `python -m unittest discover -s tests` 共 61 项，60 通过，1 跳过。当前环境拒绝创建 Windows 目录联接，未独立验证该用例。
- `python tests/acceptance_installed.py --browser` 在短临时路径下通过。覆盖已安装的 0.2.0、空库、无关网页保护、人工流程、模拟 Agent 命令流程、旧清单和 Chrome 编辑。测试复用系统 Python 依赖和本机 Playwright，目录选择器为模拟实现。
- 未在真实 OneDrive 同步、真实文件授权弹窗或真实只读 ACL 下复验。上述目录缺失与权限异常通过临时移出目录文件、模拟读取失败复现。

复审时请优先给出四项 P1 的失败复现与修复后结果，再附现有套件结果。无需新增开发计划、阶段审批或后台服务。
