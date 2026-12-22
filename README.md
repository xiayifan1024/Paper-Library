# Paper Library

[English](README.en.md) · [使用指南](docs/guide.zh-CN.md) · [版本说明](RELEASE_NOTES.md) · [MIT 许可证](LICENSE)

**公开 Beta · v0.2.0-beta.1**　[参与试用与反馈](docs/BETA_TESTING.md) · [项目发起人、Codex 和 DeepSeek 的协作开发记录](docs/development/README.md)

把已有的 PDF 文件夹变成一个能离线搜索、看笔记、标阅读进度的网页。建库时 PDF 保留在原路径，不必改名或重新分类。无需常驻服务、云盘账号或 AI 服务。

**先试用，免安装。** 下载并完整解压源码 ZIP，双击 `examples\demo\index.html`，选择「先只读浏览」。搜索「缓存」，点开标题看笔记，或点击「中文 PDF」打开示例文件。演示库包含 6 份原创练习和 3 篇笔记。

![论文库列表，左侧可按分类、标签和阅读状态筛选，右侧可打开 PDF 和笔记](docs/images/library.png)

## 让 Agent 帮你安装

把项目和个人论文放在不同文件夹里。将下面两处路径换成实际位置，发给能访问本地文件的 Agent。

> 请按 `D:\Tools\Paper-Library\skills\paper-library\SKILL.md` 帮我把 `D:\Papers` 原地建成论文库。先预览范围和整理方案，确认后再写入，联网前先问我。

- **怎么整理**　可以沿用已有分类，先放入「未分类」，或让 Agent 推荐几个主题。
- **哪些读过**　可按文件夹或单篇指定已读、未读和例外。没说过的历史论文保留「状态未知」，有笔记也不推断为已读。
- **是否补链接**　可跳过，之后再核实论文原文页和官方项目仓库。

已有偏好可以直接告诉 Agent。后续整理新增论文、批量标注或扩展功能也使用[同一份操作指南](skills/paper-library/SKILL.md)。

## 自己安装：最短路径

在 Windows 上准备 Python 3.11 或更高版本。用 PowerShell 打开解压后含 `pyproject.toml` 的项目目录，把 `D:\Papers` 换成已有的论文文件夹。首次安装依赖可能需要联网。

```powershell
python -m pip install .
papers init "D:\Papers"
```

双击论文文件夹里生成的 `index.html`。`library.json` 保存论文记录和标注。首次建库会递归登记符合条件的 PDF，空文件夹也能使用。若输出含 `incomplete` 或 `issues`，请先检查[遗漏和恢复方法](docs/guide.zh-CN.md)。

若找不到 `papers`，可以在项目目录用 `python papers.py init "D:\Papers"`，后续命令同样替换。`init` 不会更改默认库。需要设置默认库时运行 `papers config "D:\Papers"`。

## 浏览和标注

浏览默认只读。要修改阅读状态、原文或项目网址，用桌面版 Chrome 或 Edge 打开网页，点「启用标注」，选择**包含这个网页的论文文件夹**。浏览器会申请整个文件夹的读写权限。网页只更新 `library.json` 和 `index.html`。

<details>
<summary>查看首次授权界面</summary>

![首次打开可选择授权当前论文库或先只读浏览](docs/images/setup.png)

</details>

## 新增论文

将 PDF 放入论文文件夹后，先预览登记范围。

```powershell
papers --root "D:\Papers" scan --recursive
papers --root "D:\Papers" plan-import
```

`plan-import` 会列出**所有符合条件的未登记 PDF**。[分类选择文件](examples/import-choices.example.json)只能调整元数据。核对全部条目后，替换下面的计划路径并执行。

```powershell
papers --root "D:\Papers" apply "<预览输出的计划路径>"
papers --root "D:\Papers" check
```

批量更新可用 `plan-status` 和 `plan-links`。详见[状态、链接、旧库迁移和故障恢复](docs/guide.zh-CN.md)。

**保护个人数据。** 自己生成的网页可能包含笔记全文，请勿提交到公开仓库。一次只在一个窗口或一台设备写入，换设备前等同步完成。发现只剩网页、目录冲突或网页修订更新时，先保留双方并核对备份。
