#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [[ -n "$(git status --porcelain)" ]]; then
  echo '请先检查改动并提交需要发布的文件。' >&2
  exit 1
fi

branch="$(git branch --show-current)"
if [[ "$branch" != main && "$branch" != master ]]; then
  echo '请从 main 或 master 发布正式双端构建。' >&2
  exit 1
fi

python3 -m unittest tests.test_workspace_contract tests.test_r2v_http_integration tests.test_proofread tests.test_stability_493 tests.test_capture_494
node tests/test_qc_whitespace.cjs
git push origin "$branch"
echo '请到 GitHub Actions 检查本次提交，双端成功后下载成对产物。'
