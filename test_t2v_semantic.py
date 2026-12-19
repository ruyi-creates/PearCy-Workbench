"""T2V 真实作业表语义解析回归（复核意见 §3.5）。

四种组合：有/无表头 × 只有机标/机标+人标；R2V 负例；别名与尾空列；显式确认。
"""
import csv
import io
import unittest
from pathlib import Path

from intake import parser, t2v_semantic

FIXTURE = Path(__file__).parent / 'fixtures' / 't2v-含人标.txt'
HEADER = ['raw_id', '数据ID', '视频地址', '风格特点v1', '内容总结v1', '动态描述v1',
          '静态描述v1', '基调v2', '场景v2', '主体v2', '画面元素v2', '总结v2',
          '自然指令v2', '标注人', '', '标注状态', '返修状态', '质检', '质检状态',
          '质检意见', '', '', '', '']


def _real_row():
    raw = FIXTURE.read_text(encoding='utf-8-sig')
    return list(csv.reader(io.StringIO(raw), delimiter='\t'))[0]


def _machine_only(row):
    out = list(row)
    for i in list(range(7, 13)) + list(range(13, 24)):
        out[i] = ''
    return out


def _tsv(rows):
    buf = io.StringIO(newline='')
    writer = csv.writer(buf, delimiter='\t', lineterminator='\n')
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


class T2VSemanticTests(unittest.TestCase):
    def setUp(self):
        self.row = _real_row()

    def test_header_with_both(self):
        tasks, notes = parser.parse_table_text(_tsv([HEADER, self.row]))
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task['project'], 't2v')
        self.assertEqual(sum(1 for a in task['assets'] if a['role'] == 'target_video'), 1)
        self.assertEqual(task['t2v_work_mode'], 'quality')
        for key, value in task['t2v_v1_fields'].items():
            self.assertEqual(value, self.row[{'风格特点': 3, '内容总结': 4,
                                              '动态描述': 5, '静态描述': 6}[key]])
        self.assertEqual(task['t2v_v2_fields']['自然指令'], self.row[12])
        self.assertEqual(task['t2v_quality_opinion'], self.row[19])
        self.assertNotIn('## 基调', task['machine_annotation'])

    def test_header_machine_only(self):
        tasks, _ = parser.parse_table_text(_tsv([HEADER, _machine_only(self.row)]))
        task = tasks[0]
        self.assertEqual(task['t2v_work_mode'], 'annotate')
        self.assertTrue(all(not v.strip() for v in task['t2v_v2_fields'].values()))
        self.assertEqual(task['t2v_quality_opinion'], '')
        self.assertEqual(len(task['t2v_v1_fields']), 4)

    def test_no_header_need_confirm(self):
        for row in (self.row, _machine_only(self.row)):
            with self.assertRaises(Exception) as ctx:
                parser.parse_table_text(_tsv([row]))
            self.assertIn('无法只用文本数量或列位', str(ctx.exception))
            self.assertNotIn('R2V 三块', str(ctx.exception))

    def test_explicit_confirmation_matches_header(self):
        columns = {'raw_id': 0, 'sample_id': 1, 'target': 2,
                   'v1_style': 3, 'v1_summary': 4, 'v1_dynamic': 5, 'v1_static': 6,
                   'v2_tone': 7, 'v2_scene': 8, 'v2_subject': 9,
                   'v2_element': 10, 'v2_summary': 11, 'v2_instruction': 12,
                   'quality_opinion': 19}
        with_header, _ = parser.parse_table_text(_tsv([HEADER, self.row]))
        confirmed, _ = parser.parse_table_text(_tsv([self.row]), semantic_columns=columns)
        for key in ('t2v_v1_fields', 't2v_v2_fields', 't2v_quality_opinion', 't2v_work_mode'):
            self.assertEqual(with_header[0][key], confirmed[0][key], key)

    def test_alias_and_trailing_columns(self):
        header = list(HEADER)
        header[1] = '样本ID'
        header[2] = '视频链接'
        header[19] = '复核意见'
        row = self.row + ['', '']
        tasks, _ = parser.parse_table_text(_tsv([header, row]))
        self.assertEqual(tasks[0]['t2v_work_mode'], 'quality')
        self.assertEqual(tasks[0]['t2v_quality_opinion'], self.row[19])

    def test_r2v_negative_samples_not_rejected(self):
        base = Path(__file__).parent / 'fixtures'
        for name in ('mu52b07748类似类似运镜145w.txt', 'R2V_用户原始粘贴_73列.txt'):
            path = base / name
            if not path.exists():
                continue
            kind = t2v_semantic.analyze(parser._split_rows_tsv(path.read_text(encoding='utf-8-sig')))
            self.assertEqual(kind['kind'], 'not_t2v', name)

    def test_embedded_labels_are_reliable(self):
        row = ['', 'SL9999', self.row[2], '风格特点v1:测试风格']
        kind = t2v_semantic.analyze([row])
        self.assertEqual(kind['kind'], 'header')
        self.assertEqual(kind['columns']['v1_style'], 3)

    def test_confirm_rejects_duplicate_columns(self):
        with self.assertRaises(ValueError):
            t2v_semantic.confirm_columns(None, {'raw_id': 1, 'sample_id': 1, 'target': 2})


if __name__ == '__main__':
    unittest.main()
