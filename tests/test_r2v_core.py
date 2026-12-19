"""R2V 三块核心数据解析回归测试（规格 §11.2）。

样本直接使用工作目录 samples/ 中的原始 TXT，不手工整理；
保持原始换行、引号与制表符。
"""
import csv
import io
import unittest
from pathlib import Path

from intake import r2v_core
from intake.model import ROLE_IMAGE, ROLE_VIDEO, ROLE_TARGET

SAMPLES = Path(__file__).resolve().parents[1] / 'samples'
# 样本随交付包放在 tests/fixtures，不依赖任何机器绝对路径。
FALLBACK = Path(__file__).resolve().parent / 'fixtures'


def sample_text(name):
    path = SAMPLES / name
    if not path.exists():
        path = FALLBACK / name
    if not path.exists():
        raise unittest.SkipTest('样本文件不存在：%s' % name)
    return path.read_text(encoding='utf-8-sig')


class R2VCoreTests(unittest.TestCase):
    def test_three_samples_are_one_logical_row(self):
        for name in ('mu52b07748类似类似运镜145w.txt',
                     'cm13ec113d延长向前延长http.txt',
                     'b44b8fb1-5518-47d2-9.txt'):
            rows = r2v_core._logical_rows(sample_text(name))
            self.assertEqual(len(rows), 1, '%s 应解析为一条逻辑记录' % name)

    def test_mu52b07748_core_blocks(self):
        parsed = r2v_core.parse_core(sample_text('mu52b07748类似类似运镜145w.txt'))
        self.assertEqual(len(parsed['references'][ROLE_IMAGE]), 1)
        self.assertEqual(len(parsed['references'][ROLE_VIDEO]), 1)
        self.assertNotIn(ROLE_TARGET, parsed['references'])  # target 是独立字段
        self.assertEqual(len(parsed['targets']), 1)
        self.assertIn('target_video', parsed['targets'][0]['url'])
        self.assertTrue(parsed['manuscripts']['machine']['text'].startswith('## task_type'))
        self.assertTrue(parsed['manuscripts']['annotated']['text'].startswith('## 任务类型'))
        self.assertLess(parsed['manuscripts']['machine']['coord']['col'],
                        parsed['manuscripts']['annotated']['coord']['col'])

    def test_b44b8fb1_wide_table_distinguishes_paths(self):
        parsed = r2v_core.parse_core(sample_text('b44b8fb1-5518-47d2-9.txt'))
        self.assertEqual(parsed['refs_summary'][ROLE_IMAGE], 1)
        self.assertEqual(parsed['refs_summary'][ROLE_VIDEO], 0)
        self.assertEqual(len(parsed['targets']), 1)
        self.assertIn('/targets/', parsed['targets'][0]['url'])
        self.assertIn('/references/', parsed['references'][ROLE_IMAGE][0]['url'])
        self.assertTrue(parsed['manuscripts']['machine'])
        self.assertTrue(parsed['manuscripts']['annotated'])

    def test_cm13ec113d_no_image_column(self):
        parsed = r2v_core.parse_core(sample_text('cm13ec113d延长向前延长http.txt'))
        self.assertEqual(parsed['refs_summary'][ROLE_IMAGE], 0)
        self.assertEqual(parsed['refs_summary'][ROLE_VIDEO], 1)
        self.assertEqual(len(parsed['targets']), 1)
        self.assertTrue(parsed['manuscripts']['machine'])
        self.assertTrue(parsed['manuscripts']['annotated'])

    def test_multi_url_cell_and_empty_columns(self):
        # 真实飞书 TSV 中，含换行的单元格由引号包裹；用 csv.writer 生成合法夹具，
        # 而不是手写未引号包裹的裸换行（那会被 csv.reader 拆成多条物理行）。
        image_cell = ('https://x.test/a_reference_image_01.png\n'
                      'https://x.test/a_reference_image_02.png')
        machine = '## 任务类型\n类似\n## 输入描述\n一段机标正文内容足够长但保持完整'
        annotated = '## 任务类型\n类似\n## 输入描述\n一段标注正文内容足够长但保持完整'
        buffer = io.StringIO(newline='')
        csv.writer(buffer, delimiter='\t', lineterminator='\n').writerows([
            ['ID', '类型', '', '图链接', '视链接', '目标链接', '机标', '标注', '', ''],
            ['abc123', '类似', '', image_cell,
             'https://x.test/a_reference_video_01.mp4',
             'https://x.test/a_target_video_01.mp4',
             machine, annotated, '', ''],
        ])
        parsed = r2v_core.parse_core(buffer.getvalue())
        self.assertEqual(len(parsed['references'][ROLE_IMAGE]), 2)
        self.assertEqual(len(parsed['targets']), 1)
        self.assertEqual(len(parsed['rows']), 1)  # 引号内换行不产生额外逻辑行
        self.assertEqual(parsed['rows'][0][2], '')  # 空列保留位置
        self.assertEqual(len(parsed['rows'][0]), 10)

    def test_optional_columns_do_not_change_core(self):
        base = sample_text('mu52b07748类似类似运镜145w.txt')
        core = r2v_core.preview_core(r2v_core.parse_core(base))
        # 追加/移动 AI 感、姓名、打分列不应改变三块核心结果。
        rows = r2v_core._logical_rows(base)
        row = rows[0] + ['AI感', '张三（11.27）', '2']
        buffer = io.StringIO(newline='')
        csv.writer(buffer, delimiter='\t', lineterminator='\n').writerow(row)
        mutated = buffer.getvalue()
        after = r2v_core.preview_core(r2v_core.parse_core(mutated))
        self.assertEqual(core['counts'], after['counts'])
        self.assertEqual(core['targets'], after['targets'])
        self.assertEqual(core['machine'], after['machine'])
        self.assertEqual(core['annotated'], after['annotated'])

    def test_single_manuscript_defaults_to_machine_not_blocking(self):
        manuscript = ('## 任务类型\n类似运镜与场景参考\n\n## 输入描述\n'
                      '只有一篇文稿，正文内容足够长且包含多个已知章节标题用于验证判定')
        buffer = io.StringIO(newline='')
        csv.writer(buffer, delimiter='\t', lineterminator='\n').writerows([
            ['ID', '图', '目标', '文稿'],
            ['abc', '', 'https://x.test/a_target_video_01.mp4', manuscript],
        ])
        parsed = r2v_core.parse_core(buffer.getvalue())
        # 只有机标是标注任务的正常起点：默认机标、标注留空、不阻塞。
        self.assertIsNotNone(parsed['manuscripts']['machine'])
        self.assertIsNone(parsed['manuscripts']['annotated'])
        self.assertEqual(len(parsed['manuscripts']['candidates']), 1)
        self.assertFalse(parsed['manuscripts']['ambiguous'])
        self.assertFalse(any(a['block'] == 'manuscripts' for a in parsed['anomalies']))
        self.assertIn('机标', parsed['manuscripts']['role_hint'])
        self.assertEqual(parsed['manuscripts']['machine']['text'], manuscript)

    def test_duplicate_urls_are_not_silently_removed(self):
        text = ('https://x.test/a_reference_image_01.png\n'
                'https://x.test/a_reference_image_01.png\t'
                'https://x.test/a_target_video_01.mp4\n')
        parsed = r2v_core.parse_core(text)
        self.assertEqual(len(parsed['references'][ROLE_IMAGE]), 2)

    def test_plain_header_is_retained_and_data_row_coordinate_is_stable(self):
        buffer = io.StringIO(newline='')
        csv.writer(buffer, delimiter='\t', lineterminator='\n').writerows([
            ['ID', '图片链接', '目标链接'],
            ['abc', 'https://x.test/a_reference_image_01.png',
             'https://x.test/a_target_video_01.mp4'],
        ])
        parsed = r2v_core.parse_core(buffer.getvalue())
        self.assertEqual(parsed['headers'][0][1], '图片链接')
        image = parsed['references'][ROLE_IMAGE][0]
        self.assertEqual(image['coord']['row'], 1)
        self.assertEqual(image['coord']['header'], '图片链接')

    def test_reference_path_uses_extension_without_guessing_video(self):
        parsed = r2v_core.parse_core(
            'https://x.test/references/abc.jpg\t'
            'https://x.test/references/unknown.bin\t'
            'https://x.test/targets/abc.mp4')
        self.assertEqual(len(parsed['references'][ROLE_IMAGE]), 1)
        self.assertEqual(len(parsed['references'][ROLE_VIDEO]), 0)
        self.assertEqual(len(parsed['targets']), 1)

    def test_invalid_token_rules_are_rejected(self):
        with self.assertRaises(Exception):
            r2v_core.parse_core('https://x.test/a_target_video_01.mp4', tokens='bad')
        with self.assertRaises(Exception):
            r2v_core.parse_core('https://x.test/a_target_video_01.mp4',
                                tokens={ROLE_IMAGE: ['ok', '']})

    def test_coordinates_are_preserved(self):
        parsed = r2v_core.parse_core(sample_text('mu52b07748类似类似运镜145w.txt'))
        url = parsed['targets'][0]
        self.assertEqual(url['coord']['row'], 0)
        self.assertIsInstance(url['coord']['col'], int)
        self.assertIn('rule', url['coord'])
        self.assertIn('cell', url['coord'])
        m = parsed['manuscripts']['machine']
        self.assertIn('col', m['coord'])
        self.assertIn('header', m['coord'])


if __name__ == '__main__':
    unittest.main()
