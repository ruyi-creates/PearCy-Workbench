"""新动作端到端冒烟（真实 _review_action 分发 + 样本数据）。"""
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from intake.model import IntakeError
from intake.review_ui import ReviewMixin

SAMPLE = Path(__file__).parent / 'fixtures/mu52b07748类似类似运镜145w.txt'


class ReviewActionTests(unittest.TestCase):
    def setUp(self):
        self.mixin = ReviewMixin.__new__(ReviewMixin)
        self.calls = []

        class Server:
            def finish(self, cid, ok, message):
                self.result = (cid, ok, message)

        self.mixin._review_server = Server()
        self.mixin.tasks = []
        self.mixin.mode_var = type('V', (), {'set': lambda *_: None})()
        self.mixin._publish_review = lambda **kwargs: None
        self.mixin._apply_batch_rows = lambda **kwargs: None
        self.mixin._rebuild_list = lambda **kwargs: None
        self.mixin._set_info = lambda *_: None
        self.mixin._set_status = lambda *_: None
        self.mixin.state = type('State', (), {'register_task': lambda self, t: None})()
        self.mixin._parse_running = False
        self.mixin._parse_queue = []
        self.raw = SAMPLE.read_text(encoding='utf-8-sig') if SAMPLE.exists() else \
            'ID\t图\t目标\t机标\t标注\nabc\thttps://x.test/a_reference_image_01.png\t' \
            'https://x.test/a_target_video_01.mp4\t## 任务类型\n类似\n## 输入描述\n机标正文足够长\t' \
            '## 任务类型\n类似\n## 输入描述\n标注正文足够长\t\n'

    def dispatch(self, action, **data):
        self.mixin._review_action({'id': '1', 'data': {'action': action, **data}})
        return self.mixin._review_server.result

    def test_r2v_preview(self):
        cid, ok, message = self.dispatch('r2v_preview', text=self.raw)
        self.assertTrue(ok, message)
        data = json.loads(message)
        self.assertTrue(data['draft_id'])
        self.assertNotIn('raw_text', message)
        preview = data['previews'][0]
        self.assertEqual(preview['counts']['reference_image'], 1)
        self.assertEqual(len(preview['targets']), 1)
        self.assertTrue(preview['machine'] and preview['annotated'])
        self.assertIn('task_id', preview)

    def test_r2v_refill(self):
        state = {'raw_text': self.raw,
                 'references': {'reference_image': [], 'reference_audio': [], 'reference_video': []},
                 'targets': [], 'manuscripts': {}}
        cid, ok, message = self.dispatch('r2v_refill', text=self.raw, state=state,
                                         blocks=['targets'])
        self.assertTrue(ok, message)
        result = json.loads(message)
        self.assertTrue(result['ok'])
        self.assertIn('targets', result['changed'])
        self.assertEqual(len(result['preview']['targets']), 1)

    def test_r2v_ingest_wires_main_flow(self):
        with patch('intake.task_library.persist', lambda *_: None):
            cid, ok, message = self.dispatch('r2v_ingest', text=self.raw)
        self.assertTrue(ok, message)
        data = json.loads(message)
        self.assertGreaterEqual(data['added'], 1)
        self.assertEqual(len(self.mixin.tasks), 1)
        task = self.mixin.tasks[0]
        self.assertEqual(task['project'], 'r2v')
        self.assertTrue(task['assets'])
        self.assertTrue(task['r2v_task_id'])
        self.assertTrue(task['r2v_raw_text'])
        self.assertFalse(task.get('tv2_meta'))
        self.assertIn('target_video', [a['role'] for a in task['assets']])

    def test_r2v_refill_by_task_id_uses_server_task(self):
        with patch('intake.task_library.persist', lambda *_: None):
            self.dispatch('r2v_ingest', text=self.raw)
            task = self.mixin.tasks[0]
            task['r2v_blocks']['targets'] = []
            task['machine_annotation'] = ''
            cid, ok, message = self.dispatch('r2v_refill', task_id=task['r2v_task_id'],
                                             blocks=['targets', 'manuscripts'])
        self.assertTrue(ok, message)
        result = json.loads(message)
        self.assertTrue(result['ok'])
        self.assertEqual(len(task['r2v_blocks']['targets']), 1)
        self.assertTrue(task['machine_annotation'])

    def test_pack_export_import(self):
        pack = {'format': 'r2v-rule-pack', 'pack_version': 1, 'name': '测试',
                'project': 'r2v', 'version': 1,
                'rules': {'role_tokens': {'reference_image': ['reference_image']},
                          'section_titles': ['任务类型', '输入描述'],
                          'manuscript_order': 'left-machine-right-annotated',
                          'layouts': [], 'optional_columns': []},
                'output_prefs': {}}
        cid, ok, payload = self.dispatch('r2v_pack_export', pack=pack)
        self.assertTrue(ok, payload)
        cid, ok, message = self.dispatch('r2v_pack_import', payload=payload)
        self.assertTrue(ok, message)
        self.assertEqual(json.loads(message)['name'], '测试')


if __name__ == '__main__':
    unittest.main()
