"""真实本地 HTTP 层冒烟：防止函数测试通过但静态资源/API 被白名单挡住。"""
import json
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

from intake.review import ReviewServer


class R2VHttpIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.events = queue.Queue()
        with patch('intake.review.data_dir', return_value=Path(self.temp.name)):
            self.server = ReviewServer(self.events)

    def tearDown(self):
        self.server.stop()
        self.temp.cleanup()

    def test_immersive_assets_are_served(self):
        for name, marker in (
                ('immersive_preview.js', b'R2VImmersivePreview'),
                ('immersive_preview.css', b'immersive-preview'),
                ('r2v_mainflow.js', b'R2VFixPanel'),
                ('r2v_perf.js', b'MAX_CONCURRENT'),
                ('timestamp_rules.js', b'R2VTimestampRules')):
            with urlopen(self.server.url + name, timeout=3) as response:
                self.assertEqual(response.status, 200)
                self.assertIn(marker, response.read())

    def test_proofread_assets_are_served(self):
        for name, marker in (
                ('proofread.js', b'R2VProofread'),
                ('rule_highlight.js', b'overlayFor'),
                ('rule_manager.js', b'rule-global-toggle'),
                ('t2v.css', b'pf-serious')):
            with urlopen(self.server.url + name, timeout=3) as response:
                self.assertEqual(response.status, 200)
                self.assertIn(marker, response.read())

    def test_proofread_actions_pass_http_whitelist(self):
        for action in ('proofread_check', 'proofread_preflight', 'proofread_renumber',
                       'proofread_format_preview', 'proofread_rules', 'rule_defaults'):
            request = Request(
                self.server.url + 'action',
                data=json.dumps({'action': action}).encode(),
                headers={'Content-Type': 'application/json', 'Origin': self.server.origin},
                method='POST')
            with urlopen(request, timeout=3) as response:
                self.assertEqual(response.status, 202)
                cid = json.loads(response.read())['id']
            event = self.events.get(timeout=1)
            self.assertEqual(event['data']['action'], action)

    def test_new_actions_pass_http_whitelist(self):
        for action in ('r2v_preview', 'r2v_refill', 'r2v_pack_export', 'r2v_pack_import',
                       'r2v_ingest', 'r2v_pick'):
            request = Request(
                self.server.url + 'action',
                data=json.dumps({'action': action}).encode(),
                headers={'Content-Type': 'application/json', 'Origin': self.server.origin},
                method='POST')
            with urlopen(request, timeout=3) as response:
                self.assertEqual(response.status, 202)
                cid = json.loads(response.read())['id']
            event = self.events.get(timeout=1)
            self.assertEqual(event['id'], cid)
            self.assertEqual(event['data']['action'], action)


if __name__ == '__main__':
    unittest.main()
