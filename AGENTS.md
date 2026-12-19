# PearCy 维护须知

桌面入口为 `desktop.py`。客户端 HTTP 服务和当前页面在 `intake/review.py`、`intake/review.html`、`intake/client.js`。先核对客户端版本、运行路径、当前分支、PR 和未提交的改动。历史根目录也有旧版同名文件，修改前确认真实入口。

用独立分支开发。保留飞书横向粘贴、R2V 整篇、T2V 六栏、混色稿件、原文件复制和任务隔离。测试必须设独立 `R2V_CLIENT_DATA` 并使用模拟素材。修改数据格式前先建立可恢复备份。禁止上传用户数据、作业素材、凭证、缓存和私人诊断。

[项目状态](docs/PROJECT_STATUS.md) · [产品决策](docs/PRODUCT_DECISIONS.md) · [缺项](docs/KNOWN_ISSUES.md) · [测试](docs/TESTING.md) · [回扫清单](docs/REGRESSION_CHECKLIST.md) · [发布](docs/RELEASE.md)
