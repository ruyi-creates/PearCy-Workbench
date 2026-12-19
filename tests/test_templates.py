"""无表头项目模板与显式映射导入回归（I01/I02/I03/I05/I07/I09）。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from intake import parser
from intake import project_templates as templates
from intake.parser import parse_with_template, split_paste_rows

SAMPLE = Path(__file__).parent / 'fixtures/R2V_用户原始粘贴_73列.txt'
# 该样例按说明：1 样本ID / 5 参考链接 / 8 目标 / 26 机标 / 27 成稿（1 基）
MAPPING = {'sample_id': 0, 'image': [4], 'target': 7, 'annotation': 25, 'caption': 26}


class TemplateTests(unittest.TestCase):
    def setUp(self):
        self._prev_client_data = os.environ.get('R2V_CLIENT_DATA')
        self.tmp = tempfile.TemporaryDirectory()
        os.environ['R2V_CLIENT_DATA'] = self.tmp.name

    def tearDown(self):
        if self._prev_client_data is None:
            os.environ.pop('R2V_CLIENT_DATA', None)
        else:
            os.environ['R2V_CLIENT_DATA'] = self._prev_client_data
        self.tmp.cleanup()

    def sample_text(self):
        return SAMPLE.read_text(encoding='utf-8')

    def test_caption_column_can_be_empty_or_filled_in_same_template(self):
        rows = split_paste_rows(self.sample_text())
        record = templates.save_template('标注质检共用', 'r2v', MAPPING, rows)
        original = rows[0][26]
        rows[0][26] = ''
        self.assertTrue(templates.assert_compatible(record, rows))
        layout = templates.layout_from_mapping(record['mapping'], 'r2v')
        import csv
        import io
        buffer = io.StringIO()
        csv.writer(buffer, delimiter='\t').writerows(rows)
        tasks, _ = parse_with_template(buffer.getvalue(), layout)
        self.assertEqual(tasks[0]['existing_caption'], '')
        self.assertTrue(tasks[0]['machine_annotation'].strip())
        rows[0][26] = original
        self.assertTrue(templates.assert_compatible(record, rows))

    def test_73_column_sample_imports_one_task(self):
        text = self.sample_text()
        rows = split_paste_rows(text)
        self.assertEqual(len(rows), 1, '73 列样例应是一条任务')
        self.assertEqual(len(rows[0]), 73)
        record = templates.save_template('R2V 标准 73 列', 'r2v', MAPPING, rows)
        layout = templates.layout_from_mapping(record['mapping'], 'r2v')
        tasks, notes = parse_with_template(text, layout, '样例')
        self.assertEqual(len(tasks), 1)
        task = tasks[0]
        self.assertEqual(task['sample_id'], rows[0][0].strip())
        target = [a for a in task['assets'] if a['role'] == 'target_video']
        self.assertEqual(len(target), 1)
        self.assertEqual(len([a for a in task['assets'] if a['role'] == 'reference_image']), 9,
                         '参考链接来自第 5 格，共 9 条')
        self.assertTrue(task['machine_annotation'].strip())
        self.assertTrue(task['existing_caption'].strip())

    def test_signature_match_and_reuse(self):
        rows = split_paste_rows(self.sample_text())
        record = templates.save_template('R2V 标准 73 列', 'r2v', MAPPING, rows)
        found, reason = templates.match(rows)
        self.assertIsNotNone(found)
        self.assertEqual(found['id'], record['id'])
        self.assertIn('一致', reason)

    def test_empty_column_does_not_shift(self):
        rows = split_paste_rows(self.sample_text())
        # 第 6、7 列本来就是空；解析后参考仍应 9 条、目标仍 1 条
        record = templates.save_template('R2V 标准 73 列', 'r2v', MAPPING, rows)
        layout = templates.layout_from_mapping(record['mapping'], 'r2v')
        task = parse_with_template(self.sample_text(), layout)[0][0]
        self.assertEqual([a['role'] for a in task['assets']].count('target_video'), 1)

    def test_reordered_columns_require_confirmation(self):
        rows = split_paste_rows(self.sample_text())
        record = templates.save_template('R2V 标准 73 列', 'r2v', MAPPING, rows)
        # 模拟列重排：把末列插到最前，签名应不再匹配
        reordered = [[r[-1]] + r[:-1] for r in rows]
        found, reason = templates.match(reordered)
        self.assertIsNone(found)
        self.assertTrue(reason)

    def test_missing_required_field_rejected(self):
        rows = split_paste_rows(self.sample_text())
        with self.assertRaises(ValueError):
            templates.save_template('坏映射', 'r2v', {'sample_id': 0}, rows)

    def test_duplicate_column_mapping_rejected(self):
        rows = split_paste_rows(self.sample_text())
        with self.assertRaises(ValueError):
            templates.save_template('重复列', 'r2v', {'sample_id': 0, 'target': 0}, rows)

    def test_column_preview_has_content_and_links(self):
        rows = split_paste_rows(self.sample_text())
        preview = templates.preview(rows)
        self.assertEqual(len(preview), 73)
        self.assertGreaterEqual(preview[4]['links'], 9, '第 5 列应显示 9 条链接')
        self.assertTrue(preview[25]['long'])

    def test_export_import_round_trip(self):
        rows = split_paste_rows(self.sample_text())
        record = templates.save_template('R2V 标准 73 列', 'r2v', MAPPING, rows)
        payload = templates.export_template(record['id'])
        templates.delete(record['id'])
        back = templates.import_template(payload)
        self.assertEqual(back['mapping'], record['mapping'])
        self.assertEqual(back['signature'], record['signature'])

    def test_signature_gate_blocks_changed_columns(self):
        rows = split_paste_rows(self.sample_text())
        record = templates.save_template('R2V 标准 73 列', 'r2v', MAPPING, rows)
        self.assertTrue(templates.assert_compatible(record, rows))
        changed = [[r[-1]] + r[:-1] for r in rows]
        with self.assertRaises(ValueError):
            templates.assert_compatible(record, changed)

    def test_t2v_template_imports_as_t2v_with_six_sections(self):
        sample = 'XH_T2V_TEMPLATE_001'
        caption = '\n'.join('## ' + name + '\n' + name + ' 示例'
                            for name in parser.TV2_SECTIONS)
        row = [sample, '片名', '视频', '在线', '风格',
               'https://example.invalid/main.mp4', caption]
        text = '\t'.join(row)
        rows = split_paste_rows(text)
        mapping = {'sample_id': 0, 'target': 5, 'annotation': 6}
        record = templates.save_template('T2V 无表头 7 列', 't2v', mapping, rows)
        self.assertEqual(record['project'], 't2v')
        layout = templates.layout_from_mapping(record['mapping'], 't2v')
        task, = parse_with_template(text, layout)[0]
        self.assertEqual(task['project'], 't2v')
        self.assertEqual(task['machine_annotation'], caption)
        self.assertEqual(task['tv2_sections']['基调'], '基调 示例')
        self.assertEqual(task['tv2_sections']['自然指令'], '自然指令 示例')
        self.assertEqual([a['role'] for a in task['assets']], ['target_video'])
        self.assertEqual(task['assets'][0]['url'], 'https://example.invalid/main.mp4')

    def test_longer_caption_still_imports_with_same_columns(self):
        """v4.7.2：正文变长属于内容变化，不能被当成列结构变化拦下。"""
        rows = split_paste_rows(self.sample_text())
        record = templates.save_template('R2V 标准 73 列', 'r2v', MAPPING, rows)
        longer = [list(r) for r in rows]
        longer[0][26] = longer[0][26] + '（补充说明）' * 6
        self.assertGreater(len(longer[0][26]), len(rows[0][26]))
        self.assertTrue(templates.assert_compatible(record, longer))
        found, reason = templates.match(longer)
        self.assertIsNotNone(found, '正文变长不应丢掉自动匹配：' + reason)
        self.assertEqual(found['id'], record['id'])

    def test_column_shifted_out_of_role_is_rejected(self):
        """列被打乱后模板里的目标列不再有链接，导入前必须拦下。"""
        rows = split_paste_rows(self.sample_text())
        record = templates.save_template('R2V 标准 73 列', 'r2v', MAPPING, rows)
        shifted = [[r[-1]] + r[:-1] for r in rows]
        with self.assertRaises(ValueError) as ctx:
            templates.assert_compatible(record, shifted)
        self.assertIn('链接', str(ctx.exception))

    def test_extra_column_message_uses_real_numbers(self):
        rows = split_paste_rows(self.sample_text())
        record = templates.save_template('R2V 标准 73 列', 'r2v', MAPPING, rows)
        wider = [list(r) + ['新增列'] for r in rows]
        with self.assertRaises(ValueError) as ctx:
            templates.assert_compatible(record, wider)
        message = str(ctx.exception)
        self.assertIn('74', message)
        self.assertIn('73', message)

    def test_corrupt_template_store_is_not_overwritten(self):
        rows = split_paste_rows(self.sample_text())
        store = Path(os.environ['R2V_CLIENT_DATA']) / templates.STORE
        store.write_text('{broken', encoding='utf-8')
        with self.assertRaises(ValueError):
            templates.save_template('R2V 标准 73 列', 'r2v', MAPPING, rows)
        self.assertEqual(store.read_text(encoding='utf-8'), '{broken', '损坏的模板库不能被覆盖')
        self.assertTrue(list(store.parent.glob('project_templates.json.broken-*')), '应另存损坏副本')


# 6 列稀疏参考场景：0 样本ID / 1 参考图片 / 2 参考音频 / 3 参考视频 / 4 目标视频 / 5 成稿
SPARSE_MAPPING = {'sample_id': 0, 'image': [1], 'audio': [2], 'video': [3],
                  'target': 4, 'caption': 5}
TARGET = 'https://example.invalid/S1_target_01.mp4'
IMG = 'https://example.invalid/S1_image_01.jpg'
AUD = 'https://example.invalid/S1_audio_01.mp3'
REFV = 'https://example.invalid/S1_video_01.mp4'


def sparse_row(sample='S1', image='', audio='', video='', target=TARGET):
    return [sample, image, audio, video, target, '本题成稿内容']


class SparseReferenceTests(unittest.TestCase):
    """v4.7.3：参考图片/音频/视频列允许整列或整行为空，不换项目、不重做模板。"""

    def setUp(self):
        self._prev_client_data = os.environ.get('R2V_CLIENT_DATA')
        self.tmp = tempfile.TemporaryDirectory()
        os.environ['R2V_CLIENT_DATA'] = self.tmp.name

    def tearDown(self):
        if self._prev_client_data is None:
            os.environ.pop('R2V_CLIENT_DATA', None)
        else:
            os.environ['R2V_CLIENT_DATA'] = self._prev_client_data
        self.tmp.cleanup()

    def _template(self, rows):
        return templates.save_template('六列稀疏参考', 'r2v', SPARSE_MAPPING, rows)

    def _import(self, record, rows):
        layout = templates.layout_from_mapping(record['mapping'], 'r2v')
        text = '\n'.join('\t'.join(r) for r in rows)
        return parse_with_template(text, layout, '稀疏参考')[0]

    @staticmethod
    def _roles(task):
        out = {}
        for asset in task['assets']:
            out[asset['role']] = out.get(asset['role'], 0) + 1
        return out

    def test_only_images_still_imports(self):
        rows = [sparse_row(image=IMG)]
        record = self._template(rows)
        self.assertTrue(templates.assert_compatible(record, rows))
        task = self._import(record, rows)[0]
        counts = self._roles(task)
        self.assertEqual(counts.get('reference_image'), 1)
        self.assertEqual(counts.get('target_video'), 1)
        self.assertNotIn('reference_audio', counts)
        self.assertNotIn('reference_video', counts)

    def test_only_reference_video_still_imports(self):
        rows = [sparse_row(video=REFV)]
        record = self._template(rows)
        self.assertTrue(templates.assert_compatible(record, rows))
        counts = self._roles(self._import(record, rows)[0])
        self.assertEqual(counts.get('reference_video'), 1)
        self.assertEqual(counts.get('target_video'), 1)
        self.assertNotIn('reference_image', counts)

    def test_only_audio_still_imports(self):
        rows = [sparse_row(audio=AUD)]
        record = self._template(rows)
        self.assertTrue(templates.assert_compatible(record, rows))
        counts = self._roles(self._import(record, rows)[0])
        self.assertEqual(counts.get('reference_audio'), 1)
        self.assertNotIn('reference_image', counts)

    def test_mixed_roles_per_row(self):
        rows = [sparse_row('S1', image=IMG),
                sparse_row('S2', video=REFV),
                sparse_row('S3', image=IMG, audio=AUD)]
        record = self._template(rows)
        self.assertTrue(templates.assert_compatible(record, rows))
        tasks = self._import(record, rows)
        self.assertEqual(len(tasks), 3)
        first, second, third = [self._roles(t) for t in tasks]
        self.assertEqual((first.get('reference_image'), first.get('reference_video')), (1, None))
        self.assertEqual((second.get('reference_video'), second.get('reference_image')), (1, None))
        self.assertEqual((third.get('reference_image'), third.get('reference_audio')), (1, 1))

    def test_all_reference_columns_empty_is_allowed(self):
        rows = [sparse_row()]
        record = self._template(rows)
        self.assertTrue(templates.assert_compatible(record, rows))
        counts = self._roles(self._import(record, rows)[0])
        self.assertEqual(counts, {'target_video': 1})

    def test_missing_target_link_is_rejected(self):
        rows = [sparse_row(image=IMG)]
        record = self._template(rows)
        broken = [sparse_row(image=IMG, target='')]
        with self.assertRaises(ValueError) as ctx:
            templates.assert_compatible(record, broken)
        self.assertIn('链接', str(ctx.exception))

    def test_column_count_change_is_rejected(self):
        rows = [sparse_row(image=IMG)]
        record = self._template(rows)
        wider = [r + ['多出来的一列'] for r in rows]
        with self.assertRaises(ValueError) as ctx:
            templates.assert_compatible(record, wider)
        self.assertIn('7', str(ctx.exception))
        self.assertIn('6', str(ctx.exception))

    def test_reference_columns_emptied_keep_auto_match(self):
        """上次有参考视频、这次该列全空，仍要自动命中原模板。"""
        original = [sparse_row(image=IMG, video=REFV)]
        record = self._template(original)
        later = [sparse_row(image=IMG)]
        self.assertNotEqual(templates.signature(later), record['signature'])
        found, reason = templates.match(later)
        self.assertIsNotNone(found, '参考列变空不应丢掉自动匹配：' + reason)
        self.assertEqual(found['id'], record['id'])

    def test_two_templates_same_width_is_ambiguous(self):
        with_video = [sparse_row(image=IMG, video=REFV)]
        first = self._template(with_video)
        second = templates.save_template('六列稀疏参考 B', 'r2v', SPARSE_MAPPING, with_video)
        found, reason = templates.match([sparse_row(image=IMG)])
        self.assertIsNone(found, '多个同列数候选必须让用户确认')
        self.assertIn('2', reason)
        self.assertNotEqual(first['id'], second['id'])


# v4.7.5：同一模板 / 同一次粘贴中混入全部参考类型，空列位置各不相同。
MIXED_MAPPING = {'sample_id': 0, 'image': [1], 'audio': [2], 'video': [3],
                 'target': 4, 'annotation': 5, 'caption': 6, 'count': 7}
MIXED_COLS = ['S1', 'https://ex.invalid/i.jpg', 'https://ex.invalid/a.mp3',
              'https://ex.invalid/v.mp4', 'https://ex.invalid/t.mp4', '机标', '成稿', '1/1/1']


def mixed_row(i='1', image='', audio='', video='', count='1/0/0'):
    cells = list(MIXED_COLS)
    cells[0] = 'S' + i
    cells[1] = image or ''
    cells[2] = audio or ''
    cells[3] = video or ''
    cells[4] = 'https://ex.invalid/t' + i + '.mp4'
    cells[5] = '机标' + i
    cells[6] = '成稿' + i
    cells[7] = count
    return cells


class MixedReferenceMatrixTests(unittest.TestCase):
    """图片/视频/音频/混合/无参考同批；首中末空列不引起错位。"""

    def setUp(self):
        self._prev_client_data = os.environ.get('R2V_CLIENT_DATA')
        self.tmp = tempfile.TemporaryDirectory()
        os.environ['R2V_CLIENT_DATA'] = self.tmp.name

    def tearDown(self):
        if self._prev_client_data is None:
            os.environ.pop('R2V_CLIENT_DATA', None)
        else:
            os.environ['R2V_CLIENT_DATA'] = self._prev_client_data
        self.tmp.cleanup()

    def _import(self, rows):
        text = '\n'.join('\t'.join(r) for r in rows)
        record = templates.save_template('同批混合参考', 'r2v', MIXED_MAPPING, rows)
        layout = templates.layout_from_mapping(record['mapping'], 'r2v')
        self.assertEqual(layout['count'], 7, '素材数量列必须进入模板布局')
        tasks, notes = parse_with_template(text, layout, '混合参考')
        return tasks, notes

    @staticmethod
    def _roles(task):
        out = {}
        for asset in task['assets']:
            out[asset['role']] = out.get(asset['role'], 0) + 1
        return out

    def test_all_six_reference_combinations_in_one_paste(self):
        rows = [
            mixed_row('1', image='https://ex.invalid/i1.jpg'),
            mixed_row('2', audio='https://ex.invalid/a2.mp3'),
            mixed_row('3', video='https://ex.invalid/v3.mp4'),
            mixed_row('4', image='https://ex.invalid/i4.jpg', video='https://ex.invalid/v4.mp4'),
            mixed_row('5', image='https://ex.invalid/i5.jpg', audio='https://ex.invalid/a5.mp3'),
            mixed_row('6', image='https://ex.invalid/i6.jpg', audio='https://ex.invalid/a6.mp3',
                      video='https://ex.invalid/v6.mp4'),
        ]
        tasks, notes = self._import(rows)
        self.assertEqual(len(tasks), 6)
        expected = [
            {'target_video': 1, 'reference_image': 1},
            {'target_video': 1, 'reference_audio': 1},
            {'target_video': 1, 'reference_video': 1},
            {'target_video': 1, 'reference_image': 1, 'reference_video': 1},
            {'target_video': 1, 'reference_image': 1, 'reference_audio': 1},
            {'target_video': 1, 'reference_image': 1, 'reference_audio': 1, 'reference_video': 1},
        ]
        for task, want in zip(tasks, expected):
            self.assertEqual(self._roles(task), want, task['sample_id'])
            self.assertEqual(task['existing_caption'], '成稿' + task['sample_id'][1:])
        self.assertTrue(any(i.get('code') == 'COUNT_MISMATCH'
                            for t in tasks for i in t['issues']),
                        '声明数量与实际不符时必须给出具体差异，不能静默')

    def test_empty_front_middle_and_end_columns_do_not_shift(self):
        rows = [
            mixed_row('1', count=''),
            mixed_row('2', image='https://ex.invalid/i2.jpg', count=''),
            mixed_row('3', audio='https://ex.invalid/a3.mp3', count=''),
            mixed_row('4', video='https://ex.invalid/v4.mp4', count=''),
        ]
        tasks, notes = self._import(rows)
        self.assertEqual(len(tasks), 4)
        self.assertEqual([t['sample_id'] for t in tasks], ['S1', 'S2', 'S3', 'S4'])
        self.assertEqual(self._roles(tasks[0]), {'target_video': 1})
        self.assertEqual(self._roles(tasks[1]), {'target_video': 1, 'reference_image': 1})
        self.assertEqual(self._roles(tasks[2]), {'target_video': 1, 'reference_audio': 1})
        self.assertEqual(self._roles(tasks[3]), {'target_video': 1, 'reference_video': 1})
        self.assertFalse(any(i.get('code') == 'COUNT_MISMATCH'
                             for t in tasks for i in t['issues']),
                         '数量列为空应按缺省处理，不是错误')

    def test_multi_link_cell_is_multiple_assets_not_multiple_tasks(self):
        cell = 'https://ex.invalid/i1.jpg\nhttps://ex.invalid/i2.jpg'
        rows = [mixed_row('1', image=cell)]
        tasks, _ = self._import(rows)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(self._roles(tasks[0]), {'target_video': 1, 'reference_image': 2})

    def test_preview_keeps_later_rows_for_column_majority(self):
        rows = [mixed_row('1'), mixed_row('2', image='https://ex.invalid/i2.jpg'),
                mixed_row('3', image='https://ex.invalid/i3.jpg')]
        cols = templates.preview(split_paste_rows('\n'.join('\t'.join(r) for r in rows)))
        self.assertIn('https://ex.invalid/i2.jpg', '\n'.join(cols[1]['samples']),
                      '首行为空时整列内容仍须参与角色判断')

    def test_no_reference_task_is_still_classified(self):
        from intake import task_category
        task = {'assets': [{'role': 'target'}]}
        self.assertEqual(task_category.classify_task('10', task['assets']), 'base')
        self.assertEqual(task_category.classify_task('15', task['assets']), 'gold')
        self.assertEqual(task_category.classify_task('10', [{'role': 'reference_video'}]), 'scan')
        self.assertEqual(task_category.classify_task('10', [{'role': 'reference_audio'}]), 'ear')


if __name__ == '__main__':
    unittest.main()