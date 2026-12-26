# PearCy 发版回扫清单（Regression Checklist）

每次合并 PR 到 `main` 或打正式版本标签前，必须逐项核验以下 **6 条回归红线**，并将当轮平台、提交与结果记录在底部表格中。

## 六条回归红线

| # | 红线 | 必须守住的行为 | 对应自动化 / 真机验收 |
|---|---|---|---|
| 1 | **数据与环境隔离** | 任何测试运行前后，本机真实用户目录（macOS `~/Library/Application Support/R2VPearCyClient`）零写入；`setUp`/`tearDown` 不得裸 `pop('R2V_CLIENT_DATA')` 导致后续用例串到真实目录。 | `R2V_CLIENT_DATA=/tmp/... python -m unittest discover -s tests`；前后比对真实目录 mtime |
| 2 | **保存屏障与冲突可脱困** | 切题、归档、删除、导出、切批次、退出前先落盘检查点再正式保存；遇到 `磁盘稿已变化` 时不死锁，必须给出「以当前稿覆盖（自动保留历史）」与「重载磁盘稿」脱困入口。 | `tests/test_resilience.py`、`tests/test_integrity.py`、`tests/test_workspace_contract.py`、`tests/review_501.mjs` |
| 3 | **富文本颜色与换行无损往返** | 从飞书文档/表格复制带色多段文本（含空行、标题、列表、多单元格）粘贴后不聚成一坨、不丢色；复制回飞书保持 10pt 与飞书标准色值；macOS `WKWebView` 下 `execCommand('insertHTML')` 不吞末尾 `<br>`。 | `tests/test_capture_494.py`、`tests/test_506_regressions.mjs`、`tests/mixed_reload.mjs`、`tests/package_smoke.py` |
| 4 | **选区防粘连与符号补全** | 左键拖拽选词锁定框外不可选中，不粘连按钮/工具栏；右键 / `Ctrl+左键` 冻结已有选区不被 `WKWebView` 吞掉或改选；`【...】` 后及未闭合括号下一行仍可补全 `<主体1>`；支持全角/空格/紧邻秒数与中文 IME 上屏补全；键盘成对符号自动插入/包裹；`#quickPairs` 浮窗避让松手光标且不破坏 7 个原生符号 `<button>` 契约。 | `tests/test_selection.mjs`、`tests/test_506_regressions.mjs`、`tests/test_qc_and_scrub_e2e.mjs`、`tests/review_501.mjs` |
| 5 | **媒体播放、独立音量与便利贴** | 目标/参考独立音轨音量与静音；音量条收敛为单图标向上浮层且不劫持页面滚轮；倍速切换记忆；`ArrowUp`/`ArrowDown` 在文稿/输入框内不抢焦点；质检意见便利贴可拖动/缩放、记忆位置尺寸、收起为字数胶囊、不遮挡底稿且兼容 R2V 与 T2V 质检工作稿。 | `tests/test_immersive_preview.mjs`、`tests/test_t2v_workmode.mjs`、`tests/review_501.mjs`、`tests/package_smoke.py` |
| 6 | **三平台构建与成品冒烟** | `Test PearCy changes`（含 `review_501.mjs`、`mixed_reload.mjs`）与 `Build PearCy clients`（Windows x64 / macOS arm64 / macOS x86_64）全绿；打包后成品通过 `codesign --verify --deep --strict` 与 `tests/package_smoke.py` 真机 `WKWebView` 验收；Release 包含全部 3 个 ZIP、源码包与 `SHA256SUMS.txt`。 | `.github/workflows/test-clients.yml`、`.github/workflows/build-clients.yml`、`tests/package_smoke.py` |

## 版本回扫记录

### v5.0.7（2026-12-19）
- **环境**：macOS 15.7.7 Intel (`x86_64`) 本地真机 `WKWebView`
- **提交 / 标签**：分支 `fix/pearcy-507-opinion-diff-polish`（合入 `main` 后打 `v5.0.7`）
- **Python 全量单测（含 11 章节 R2V 规范与 loopback）**：**392 / 392 PASS**（`R2V_CLIENT_DATA=/tmp/pearcy-507-ut`）
- **真实用户目录零污染检查**：**PASS**（`REAL_DIR_UNCHANGED: True`）
- **Node 全部单测 + `test_qc_and_scrub_e2e.mjs`**：**10 / 10 PASS + 4 / 4 E2E PASS**（含 3 色点前置、工具栏无色点、`textarea` 不入选区守卫、打点道内嵌无悬浮抽帧、`立即抓取` 文案契约）
- **真机 `WKWebView` `package_smoke.py`**：4 项实测全过（含原稿改动对照生成、`+ 记入` 写入意见、`#quality-opinion` 正常获焦编辑、胶囊收起与 3 色点前置校验）

### v5.0.6（2026-12-19）
- **环境**：macOS 15.7.7 Intel (`x86_64`) 本地 + GitHub Actions (`ubuntu-latest` / `windows-latest` / `macos-15` / `macos-15-intel`)
- **提交 / 标签**：分支 `fix/pearcy-506-ux-speed`（待合并 `main` 后打 `v5.0.6`）
- **Python 全量单测（含本地 loopback）**：**391 / 391 PASS**（`R2V_CLIENT_DATA=/tmp/pearcy-506-ut`，含 `DownloaderPoolTests` 连接池复用 / 流式 SHA-256 / 重定向鉴权头重算 / fast-lane 快车道）
- **真实用户目录零污染检查**：**PASS**（`~/Library/Application Support/R2VPearCyClient` 测试前后全部文件 mtime 完全一致，`REAL_DIR_UNCHANGED: True`）
- **Node 全部单测 + `test_qc_and_scrub_e2e.mjs`**：**10 / 10 PASS + 4 / 4 E2E PASS**（含 `tests/test_506_regressions.mjs` 6 组与 `tests/test_t2v_workmode.mjs` 7 组）
- **本地 PyInstaller + `codesign` + `package_smoke.py` (`WKWebView`)**：**PASS**（`ditto --norsrc` + `xattr -cr` + `codesign --verify --deep --strict` 通过；真实 `WKWebView` 4 项断言全过：混色读写、多段含空行带色 HTML 粘贴、符号一键补全、质检意见便利贴展开/输入/收起胶囊）
- **GitHub Actions（Playwright + 三平台构建）**：_PR 已提交，待 CI 绿灯_

### `v5.0.8` 本地回归与真机冒烟记录（2026-12-19）
- **Python 全量单测（`R2V_CLIENT_DATA=/tmp/pearcy-508-ut`）**：393/393 PASS，`~/Library/Application Support/R2VPearCyClient` 未改动。
  - 新增 `test_v508_p0_rules_and_overlap_and_handoff`：验证 `实体/IP-相同` 大写放行与 `实体/ip-相同` 拦截、`PF-LEN-SCENE`（150 字）、`PF-LEN-SUMMARY`（80 字）、`PF-ASSET-UNLISTED`、`PF-FMT-PROSE-PUNCT`（`；“”`）、`PF-WORD-COLOR`（`深色/浅色/深浅相间`）、`PF-WORD-WEAK`（`均为/微微/慢慢/缓缓`）、`overlap_ratio` 机标重合率，以及 `发给AI.txt` + `视频分析/参考图总览.jpg`（含重复图 SHA-256 检测）。
- **Node 单元测试 + E2E**：10/10 套件 PASS + `test_qc_and_scrub_e2e.mjs` 4/4 PASS。
- **外部静态脚本**：`review_caption.py` 已同步 `实体/IP` 大小写、场景/总结字数上限、`；“”`、模糊色与慎用词规则并通过 CLI 校验。
- **macOS `WKWebView` 打包真机冒烟（`tests/package_smoke.py`）**：exit 0 PASS。

### `v5.1.3` 本地回归与发布验证记录（2026-12-26）
- **Python 全量单测（`R2V_CLIENT_DATA=/tmp/pearcy-513-ut`）**：402/402 PASS，`~/Library/Application Support/R2VPearCyClient` 未改动（`REAL_DIR_UNCHANGED: True`）。
- **Node 单元测试 + E2E**：10/10 套件 PASS + `test_qc_and_scrub_e2e.mjs` 4/4 PASS。
- **Playwright 真机浏览器回归**：`tests/review_501.mjs`（验证 `同步播放` 位于左上角 `.compare-tools`、不在右下角 `#reference-controls`、1:1 双向同秒拖动/跳秒/倍速/同播同停及四分辨率双屏几何对齐）+ `tests/mixed_reload.mjs` 全部 PASS。

### `v5.1.2` 本地回归与发布验证记录（2026-12-26）
- **Python 全量单测（`R2V_CLIENT_DATA=/tmp/pearcy-512-ut`）**：402/402 PASS，`~/Library/Application Support/R2VPearCyClient` 未改动（`REAL_DIR_UNCHANGED: True`）。
  - 验证 `video_analysis._single_pass_cuts_and_overview` 单通道低优硬解同时准确检测 1.0s 切镜并生成 `全片总览_1fps.jpg`。
- **Node 单元测试 + E2E**：10/10 套件 PASS + `test_qc_and_scrub_e2e.mjs` 4/4 PASS。
- **Playwright 真机浏览器回归**：`tests/review_501.mjs`（新增 `R2VSyncCompare` 双视频同播同停、自动防串音静音、倍速联动、`seek` 联动及时间差对齐归零全链路断言，以及 1280/1366/1440/1920 双屏几何对齐断言）+ `tests/mixed_reload.mjs` 全部 PASS。
- **三端架构与敏感信息扫描**：`macos-arm64` 强制校验原生 `arm64` `ffmpeg/ffprobe`；`ZERO_SENSITIVE_MATCHES` PASS。

### `v5.1.1` 本地回归与发布验证记录（2026-12-21）
- **Python 全量单测（`R2V_CLIENT_DATA=/tmp/pearcy-511-ut`）**：402/402 PASS，`~/Library/Application Support/R2VPearCyClient` 未改动（`REAL_DIR_UNCHANGED: True`）。
  - 新增 `tests/test_batch_reuse_regression.py`（4 组）：验证子目录批次自动恢复后追加新题原位续写且不重下旧题、手动切换输出根目录时自动无损继承旧批次已落盘素材与质检文稿记录、`resume.reconnect` 同步 `out_entry`、以及 `asset_reuse.build_index` 子目录批次检索。
- **Node 单元测试 + E2E**：10/10 套件 PASS + `test_qc_and_scrub_e2e.mjs` 4/4 PASS。
- **Playwright 真机浏览器回归**：`tests/review_501.mjs` + `tests/mixed_reload.mjs` 全部 PASS。
- **公开库敏感信息扫描**：`ZERO_SENSITIVE_MATCHES` PASS。

### `v5.1.0` 本地回归与发布验证记录（2026-12-20）
- **Python 全量单测（`R2V_CLIENT_DATA=/tmp/pearcy-510-ut`）**：398/398 PASS，`~/Library/Application Support/R2VPearCyClient` 未改动。
  - 验证小写 `实体/ip` 放行与大写 `实体/IP` 拦截、`PF-TONE-REAL`、`PF-SUBJECT-LANG`、`PF-SUMMARY-SPEC`、高频错字与「的地」语病、`tests/test_whisper_addon.py`（未安装检测、Zip Slip 拦截、合法 zip 安装、离线转写并联动 `发给AI.txt`）。
- **Node 单元测试 + E2E**：10/10 套件 PASS + `test_qc_and_scrub_e2e.mjs` 4/4 PASS。
- **Playwright 真机浏览器回归**：`tests/review_501.mjs` + `tests/mixed_reload.mjs` 全部 PASS。
