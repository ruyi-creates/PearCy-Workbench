# 测试 PearCy

使用独立数据目录和合成素材。Python 需包含 Tk，测试依赖 Pillow。

```sh
R2V_CLIENT_DATA=/tmp/pearcy-test-data python -m unittest discover -s tests
node --test tests/test_immersive_preview.mjs tests/test_mainflow.mjs tests/test_multiline_range.mjs tests/test_proofread_ui.mjs tests/test_qc_whitespace.cjs tests/test_selection.mjs tests/test_t2v_confirm.mjs tests/test_t2v_workmode.mjs tests/test_timestamp_rules.mjs tests/test_506_regressions.mjs
node tests/test_qc_and_scrub_e2e.mjs
timeout 90 node tests/review_501.mjs
timeout 90 node tests/mixed_reload.mjs
python tests/package_smoke.py
```

每次发版前必须对照 [回扫清单](REGRESSION_CHECKLIST.md) 完成 6 条回归红线核验并记录结果。

浏览器验收可运行 `harness_media.py`，将返回的本机 URL 交给 `tests/acceptance_media.mjs` 或 `tests/acceptance_preview.mjs`。可用合成 3840×1608 视频覆盖原画切换和代理。确认切画质前后时间、暂停、倍速、音量、静音，检查 1280×720、1366×768、1440×900、1920×1080 的控件可达性。真实客户端另测系统解码、输入法、颜色剪贴板、文件剪贴板、正常退出和重启。

每轮验收记录具体平台、提交、素材、系统缩放和失败项。
