# 发布 PearCy

PR 三平台产物进入私有 Releases 草稿，供真机验收。正式版在合并并验证后从统一提交打对应 `v版本号` 标签。仅在 Ubuntu 发布任务确认三平台产物齐全后，从草稿统一切换到 latest。

- Windows x64 · `PearCy-v版本号-Windows-x64.zip`
- Apple Silicon · `PearCy-v版本号-macos-arm64.zip`
- Intel Mac · `PearCy-v版本号-macos-x86_64.zip`

以同一提交生成源码 ZIP、`source-revision.txt`、`SHA256SUMS.txt`、指南和更新日志。版本从 `client_paths.py` 读取。安装前正常退出旧客户端，确认稿件已落盘，保留旧安装备份并保护用户数据目录。

[固定下载入口](https://github.com/ruyi-creates/PearCy-Workbench/releases/latest)
