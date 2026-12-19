"""内容识别布局兜底回归（规格 §3.1：目标视频恒 1 条按 t 前缀，其余视频按参考素材）。

用户真实数据 mu19730648 的目标视频在第 3 列（非标准第 7/8 列），固定列布局
全部匹配失败。本测试保证：固定布局失败时按 t/ref 文件名角色兜底识别，仍能建任务。
"""
import unittest

from intake import parser
from intake.model import ROLE_IMAGE, ROLE_TARGET, ROLE_VIDEO


def _load(name):
    from pathlib import Path
    return (Path(__file__).resolve().parent.parent
            / 'tests' / 'samples' / name).read_text(encoding='utf-8')


class ContentLayoutTests(unittest.TestCase):
    def test_user_real_paste_builds_task(self):
        """用户真实粘贴：目标视频在非标准列位也能按内容识别建任务。"""
        tasks, _notes = parser.parse_table_text(
            _load('mu19730648_用户真实粘贴.tsv'), source_name='内容识别回归')
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task['sample_id'], 'mu19730648')
        self.assertEqual(task['project'], 'r2v')
        roles = sorted(a['role'] for a in task['assets'])
        # 目标视频恒 1 条，多余视频全部按参考素材。
        self.assertEqual(roles.count(ROLE_TARGET), 1)
        self.assertEqual(roles.count(ROLE_VIDEO), 1)
        self.assertEqual(roles.count(ROLE_IMAGE), 2)
        self.assertTrue(task['machine_annotation'].strip())

    def test_target_never_multiple(self):
        """t 前缀恒定 1 个目标视频：多余视频按参考处理，不报多条目标。"""
        row = [
            'muX', '任务', 'https://x/muX_target_video_01.mp4', '', '0/0/0',
            'https://x/muX_reference_video_01.mp4\n'
            'https://x/muX_reference_video_02.mp4',
            '## 基调\n紧张。\n## 场景\n竹林。\n## 主体\n甲乙。\n'
            '## 画面元素\n无。\n## 总结\n打斗。\n## 自然指令\n0-15秒镜头切换。',
        ]
        tasks, _notes = parser.parse_table_text('\t'.join(row), source_name='单目标回归')
        self.assertEqual(len(tasks), 1)
        targets = [a for a in tasks[0]['assets'] if a['role'] == ROLE_TARGET]
        videos = [a for a in tasks[0]['assets'] if a['role'] == ROLE_VIDEO]
        self.assertEqual(len(targets), 1)
        self.assertEqual(len(videos), 2)

    def test_detect_content_layout_returns_layout(self):
        """兜底函数在固定布局失败时返回内容识别布局。"""
        rows = parser._split_rows_tsv(
            _load('mu19730648_用户真实粘贴.tsv'))
        self.assertIsNone(parser._layout_matches(parser.LAYOUT_AN, rows))
        self.assertIsNone(parser._layout_matches(parser.LAYOUT_NO_DURATION, rows))
        layout = parser.detect_content_layout(rows)
        self.assertIsNotNone(layout)
        self.assertEqual(layout['key'], 'r2v_content')

    def test_no_target_returns_none(self):
        """无法可靠识别出恰好 1 个目标视频时不猜，返回 None 交回上层报错。"""
        rows = [['muY', '任务', 'https://x/a.png', '', '', '', '']]
        self.assertIsNone(parser.detect_content_layout(rows))


if __name__ == '__main__':
    unittest.main()
