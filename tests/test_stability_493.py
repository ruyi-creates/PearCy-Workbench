import unittest

from intake import identity, parser, r2v_core, r2v_ingest
from intake.model import ROLE_AUDIO, ROLE_IMAGE, ROLE_TARGET, ROLE_VIDEO


class StabilityTests(unittest.TestCase):
    def test_unnumbered_assets_are_numbered_per_role(self):
        parsed = {
            'references': {
                ROLE_IMAGE: [{'url': 'https://example.test/image.png'}],
                ROLE_AUDIO: [{'url': 'https://example.test/audio.wav'}],
                ROLE_VIDEO: [{'url': 'https://example.test/video.mp4'}],
            },
            'targets': [{'url': 'https://example.test/target.mp4'}],
        }
        assets = r2v_ingest._assets(parsed)
        self.assertEqual({a['role']: a['index'] for a in assets},
                         dict.fromkeys((ROLE_IMAGE, ROLE_AUDIO, ROLE_VIDEO, ROLE_TARGET), 1))
        old = [{**assets[1], 'index': 4}]
        self.assertEqual(r2v_ingest._assets(parsed, old)[1]['index'], 4)

    def test_empty_task_is_rejected_before_merge(self):
        task = {'sample_id': 'sample', 'task_uid': 'test-empty', 'assets': []}
        with self.assertRaisesRegex(parser.IntakeError, '未识别到素材或文稿'):
            parser.merge_into([], [task])
        tasks, _ = parser.merge_into([], [{**task, 'existing_caption': '保留成稿'}])
        self.assertEqual(len(tasks), 1)

    def test_explicit_row_and_count_reach_core_import(self):
        parsed = r2v_core.parse_tasks(
            '原表行号\t样本ID\t素材数量\t目标视频\n'
            '429\tsample\t9/0/0\thttps://example.test/sample_target_video_01.mp4')
        task, = r2v_ingest.build_tasks(parsed)
        self.assertEqual(task['original_row'], 429)
        self.assertIn('图片声明9，实际0', next(
            issue['message'] for issue in task['issues'] if issue['code'] == 'COUNT_MISMATCH'))
        self.assertEqual(identity.issue_message(task, '第1行 素材异常'), '第429行 · 素材异常')
        self.assertEqual(identity.issue_message({}, '第1行 素材异常'), '行号待绑定 · 素材异常')
