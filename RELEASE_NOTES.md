# Paper Library v0.2.0-beta.1

本次预览面向在 Windows 上已有 PDF 文件夹、希望保留原目录结构的用户。Python 包版本为 `0.2.0b1`，网页界面为中文，采用 [MIT 许可证](LICENSE)。

欢迎按[试用指南](docs/BETA_TESTING.md)在演示库副本上测试并提交反馈。本次同步公开[项目发起人、Codex 和 DeepSeek 的协作开发记录](docs/development/README.md)，包括两版架构、开发计划、开发报告和三轮评审。

## 从哪里开始

- **试用或让 Agent 安装**　解压完整源码 ZIP，先打开 `examples\demo\index.html`。按 [README](README.md) 建立自己的论文库。
- **只安装命令行和网页生成器**　在 wheel 所在目录运行 `python -m pip install .\paper_library_local-0.2.0b1-py3-none-any.whl`。需要 Python 3.11 以上（含 3.11），安装依赖时可能需要联网。示例、测试和 Agent 指南在源码 ZIP 内。
- **已有库**　先备份并等待同步完成。用 `papers --root "<论文文件夹>" check` 检查目录和文件引用。该命令不对比网页，请另行核对网页修订号与标注。确认没有冲突后，用 `papers --root "<论文文件夹>" build` 更新旧网页。

## 建议试用

1. 在示例库中组合筛选「视频理解」和「已读」，应剩下《流式视频的关键帧选择》。打开笔记和 PDF。
2. 在自己的测试文件夹里运行 `papers init` 并指定目录。在 Chrome 或 Edge 中启用标注，修改一篇的阅读状态，关闭并重新打开页面，核对状态。
3. 新增一个不同内容的 PDF，按 [增量登记步骤](README.md) 预览并提交。检查原路径、标注和笔记仍然保留。

## 已知限制

- 网页写入依赖浏览器文件夹授权。无法授权时可只读浏览，使用命令行更新。
- 同步交给现有同步客户端。一次只允许一个写入者。遇到冲突或遗漏，按[恢复说明](docs/guide.zh-CN.md)处理。
- 原地登记按内容识别副本。仅联机文件需先在本机可用。查看 `issues` 和 `incomplete` 以确认是否存在未登记内容。
- 报告问题时，请附系统、Python 和浏览器版本、复现步骤及脱敏错误信息。请勿附带私人 PDF、真实目录文件或生成网页。
