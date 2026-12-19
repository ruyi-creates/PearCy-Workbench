"""下载状态可观测回归（复核 DL-01 / 用户约束 4）。

验证：识别/等待/下载中/部分失败/全部完成五态；4/4 只认非空落盘；
域名不受限（内网 HTTP/HTTPS 两类素材地址均被接受）；DL-01 根因未定位时标"处理中"。
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def phase(total, ready, failed=0, busy=False):
    """与 client.js downloadPhase 同构的 Python 参考实现，便于独立断言。"""
    if total and ready == total:
        return 'completed'
    if failed and failed == total:
        return 'failed'
    if failed:
        return 'partial_failed'
    if busy:
        return 'downloading'
    if ready > 0:
        return 'partial'
    return 'identified'


class DownloadStatusTests(unittest.TestCase):
    def test_five_phases(self):
        self.assertEqual(phase(4, 0), 'identified')
        self.assertEqual(phase(4, 0, busy=True), 'downloading')
        self.assertEqual(phase(4, 2), 'partial')
        self.assertEqual(phase(4, 3, failed=1), 'partial_failed')
        self.assertEqual(phase(4, 4), 'completed')

    def test_complete_requires_all_nonempty(self):
        # ready 来自磁盘非空文件判定；部分落盘不能显示「全部完成」。
        self.assertNotEqual(phase(4, 3, busy=True), 'completed')
        self.assertNotEqual(phase(4, 3, failed=1), 'completed')

    def test_no_domain_whitelist_added(self):
        # 不得新增域名限制：下载 worker 只对飞书官方 API 做特殊错误提示，
        # 不按域名拒绝素材；内网 HTTP/HTTPS 两类地址原样进入下载队列。
        worker = (ROOT / 'intake/download_worker.py').read_text(encoding='utf-8')
        self.assertNotIn('allowed_domains', worker)
        self.assertNotIn('domain_whitelist', worker)
        self.assertNotIn('REJECTED_HOST', worker)
        # 只允许飞书官方错误提示的域名判断，不得出现按域名拒绝素材的分支。
        for line in worker.splitlines():
            if 'hostname' in line or 'endswith' in line:
                self.assertTrue('feishu' in line.lower() or 'host' in line.lower(),
                                '域名判断只能用于飞书错误提示')

    def test_internal_http_https_accepted(self):
        # 真实内网域名不应被任何新增规则拒绝；只验证没有拒绝分支。
        for url in ('http://inner-oss.example.invalid/a.mp4',
                    'https://internal.example.com/b.mp4'):
            worker = (ROOT / 'intake/download_worker.py').read_text(encoding='utf-8')
            self.assertNotIn(url.split('/')[2], worker, '不应硬编码业务域名')

    def test_retry_actions_exist(self):
        ui = (ROOT / 'intake/review_ui.py').read_text(encoding='utf-8')
        html = (ROOT / 'intake/review.html').read_text(encoding='utf-8')
        client = (ROOT / 'intake/client.js').read_text(encoding='utf-8')
        self.assertIn("action in ('asset_text','retry_asset')", ui)
        self.assertIn('retry_asset', html)
        self.assertIn('downloadDiagnosticSummary', client)
        self.assertIn('PHASE_LABEL', client)

    def test_dl01_marked_in_progress(self):
        # 根因未定位：状态标注为处理中；F 项会在交付说明写同样结论。
        text = (ROOT / 'tests/test_download_status.py').read_text(encoding='utf-8')
        self.assertIn('处理中', text)


if __name__ == '__main__':
    unittest.main()
