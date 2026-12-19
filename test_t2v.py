"""Regression tests for dual layouts, fallback downloads and six-column drafts."""
import csv
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from intake import export, identity, parser
from intake.download import BatchDownloader, TransferError
from intake.model import ST_DOWNLOADED
from intake.review_ui import ReviewMixin
from intake.state import BatchState
from intake.task_transfer import make_bundle, unpack_bundle


def parse(*rows, **options):
    buffer = io.StringIO()
    csv.writer(buffer, delimiter='\t', lineterminator='\n').writerows(rows)
    return parser.parse_table_text(buffer.getvalue(), **options)[0]


class T2VTests(unittest.TestCase):
    caption = '\n'.join('## '+name+'v2：\n'+name+' 示例' for name in parser.TV2_SECTIONS)
    sample = 'XH_Rij6LRSGZoQ_381_1427_XH_Rij6LRSGZoQ_cut_000014_tn_000013'
    primary = 'https://example.invalid/main.mp4'
    backup = 'https://example.invalid/backup.mp4'

    def screenshot_rows(self):
        header = ['raw_id', 'sample_id', '有音轨', '视频地址', '视频备用地址',
                  *parser.TV2_SECTIONS, '标注人', '视频标注状态', 'caption_v2']
        row = ['', self.sample, '是', self.primary, self.backup,
               *['人工产出 '+name for name in parser.TV2_SECTIONS], '标注', '完成', self.caption]
        return header, row

    def test_screenshot_table_uses_b_d_e_and_f_to_k(self):
        header, row = self.screenshot_rows()
        task, = parse(header, row)
        self.assertEqual(task['sample_id'], self.sample)
        self.assertEqual(task['tv2_meta']['output_start'], 'F')
        self.assertEqual(task['machine_annotation'], self.caption)
        self.assertEqual(task['tv2_sections']['自然指令'], '自然指令 示例')
        self.assertNotIn('人工产出', task['raw_paste'])
        asset, = task['assets']
        self.assertEqual((asset['role'], asset['url'], asset['fallback_url']),
                         ('target_video', self.primary, self.backup))
        headless, = parse(row)
        self.assertFalse(headless['machine_annotation'])
        row[3] = ''
        self.assertEqual(parse(header, row)[0]['assets'][0]['url'], self.backup)
        with self.assertRaises(parser.IntakeError):
            parse(header, row, layout='tv2')

    def test_legacy_layout_and_duplicate_chapters(self):
        row = [self.sample, '视频教程', '视频', '在线播出', '风格', self.primary, self.caption]
        self.assertEqual(parse(row)[0]['tv2_meta']['output_start'], 'H')
        row[-1] = ''
        self.assertEqual(parse(row)[0]['machine_annotation'], '')
        row[5] = self.primary + '\n' + self.backup
        self.assertEqual(parse(row)[0]['assets'], [])
        row[5] = 'https://example.invalid/\nmain.mp4'
        self.assertEqual(parse(row)[0]['assets'][0]['url'], self.primary)
        split = parser.split_tv2_sections('## 基调\n第一段\n## 基调v2\n第二段')
        self.assertEqual(split['duplicates'], ['基调'])
        self.assertEqual(split['sections']['基调'], '第一段\n\n第二段')

    def test_r2v_rows_with_t2v_words_keep_all_tasks(self):
        for key in ('an', 'no_duration', 'gen_wide'):
            with self.subTest(layout=key):
                layout = parser.LAYOUTS[key]
                sample = 'GEN-075' if key == 'gen_wide' else 'R2V-101'
                row = [''] * (layout['annotation'] + 1)
                for name, value in {
                    'sample_id': sample, 'task_type': '参考视频', 'source_pool': '视频专项',
                    'count': '1/0/0', 'image': 'https://example.invalid/caption_v2/image.png',
                    'target': self.primary, 'instruction': '原始指令',
                    'annotation': '## 任务类型\n参考\n## 输入描述\n示例\n## 自然指令\n描述',
                }.items():
                    row[layout[name]] = value
                task, = parse(row)
                self.assertEqual(task['project'], 'r2v')
                self.assertEqual(len(task['assets']), 2)
                if key == 'an':
                    rescan, = parse(row+['已有稿'], layout='an', mode='rescan', caption_col=14)
                    self.assertEqual(rescan['existing_caption'], '已有稿')

    def test_six_column_draft_and_portable_bundle_round_trip(self):
        task, = parse(*self.screenshot_rows())
        task['assets'] = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            batch = root / 'batch'
            batch.mkdir()
            state = BatchState(str(batch))
            state.register_task(task)
            state.save()
            tool = ReviewMixin()
            tool.current_batch_dir = str(batch)
            saved = tool._save_review_sections(task, {'基调':'人工稿', '自然指令':'甲说"话"\t动作\n\n下一段'})
            text = export.build_tv2_row_tsv(saved)
            self.assertEqual(list(csv.reader(io.StringIO(text), delimiter='\t')),
                             [[saved[name] for name in parser.TV2_SECTIONS]])
            archive = root / 'task.zip'
            make_bundle(state, task, [], '', {}, archive, sections=saved)
            tool.current_batch_dir = unpack_bundle(archive, root / 'restored')
            tool._load_review_sections()
            self.assertEqual(tool._review_sections[identity.task_key(task)], saved)
            self.assertIn('F–K', export.build_send_text(task, state)[0])

    def test_backup_fills_same_target_slot_after_primary_failure(self):
        task, = parse(*self.screenshot_rows())
        asset, = task['assets']
        with tempfile.TemporaryDirectory() as directory:
            state = BatchState(directory)
            state.register_task(task)
            downloader = BatchDownloader([task], directory, state)
            attempts = []

            def fetch(_task, item, part, _deadline):
                attempts.append(item['url'])
                if item['url'] == self.primary:
                    raise TransferError('主地址不可用', permanent=True)
                Path(part).write_bytes(b'fixture video')
                return {'bytes':13, 'content_type':'video/mp4'}

            with patch.object(downloader, '_fetch_isolated', side_effect=fetch), patch(
                'intake.download.validate.validate_file',
                return_value={'status':ST_DOWNLOADED, 'detail':{}, 'notes':[]},
            ):
                result = downloader._process(task, asset, str(Path(directory)/'video.mp4'))
            self.assertEqual(result['status'], ST_DOWNLOADED)
            self.assertEqual(attempts, [self.primary, self.backup])
            self.assertEqual(state.get_asset_record(task, asset)['downloaded_url'], self.backup)
            self.assertEqual(len(state.asset_records[identity.task_key(task)]), 1)

    def test_v459_removes_ai_entry_and_uses_narrow_reading_column(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / 'intake' / 'review.html').read_text(encoding='utf-8')
        js = (root / 'intake' / 't2v.js').read_text(encoding='utf-8')
        css = (root / 'intake' / 't2v.css').read_text(encoding='utf-8')
        for text in (html, js, css):
            self.assertNotIn('generate-ai', text)
            self.assertNotIn('ai-state', text)
        self.assertNotIn('generateAIDraft', js)
        self.assertIn('--t2v-reading-width: 680px', css)
        self.assertIn('max-width: var(--t2v-reading-width)', css)
        self.assertIn('.t2v-task #sections-doc { align-items: center; }', css)
        self.assertIn('@media (max-width: 899px)', css)

    def test_mac_requirements_include_pywebview_security_backend(self):
        root = Path(__file__).resolve().parent.parent
        requirements = (root / 'requirements-mac.txt').read_text(encoding='utf-8')
        self.assertIn('pyobjc-framework-Security>=11.0', requirements)
        self.assertIn('pywebview==6.2.1', requirements)


class RealPasteRegressionTests(unittest.TestCase):
    """真机粘贴样本回归：标注组与质检组同批粘贴时必须都能导入。

    样本来自真实作业表（脱敏后内容，列名与列序保持原样）。标注组「有机标无人标」
    的 v2 六栏与质检意见整列为空，飞书导出时尾部空列被裁掉，只剩 7 列；若最小列数
    仍按最右列位（质检意见，第 20 列）计算，整批会被判「列数不足」而一条都进不来。
    """

    sample = Path(__file__).resolve().parent / 'samples' / 't2v_real_paste_header.tsv'

    def test_short_annotate_row_does_not_block_batch(self):
        text = self.sample.read_text(encoding='utf-8')
        tasks, notes = parser.parse_table_text(text, '真机样本')
        self.assertEqual([t['sample_id'] for t in tasks], ['SL0001', 'SL0002'])
        first, second = tasks
        meta = first['tv2_meta']
        self.assertEqual(meta['work_mode'], 'annotate')
        self.assertEqual(meta['v1_fields']['风格特点'], '影视摄影,表演夸张,氛围诙谐幽默。')
        self.assertTrue(all(not value for value in meta['v2_fields'].values()))
        self.assertEqual(second['tv2_meta']['work_mode'], 'quality')
        self.assertTrue(second['tv2_meta']['v2_fields']['基调'].startswith('体育赛事类型'))
        self.assertIn('1错别字', second['tv2_meta']['quality_opinion'])
        self.assertEqual(len(first['assets']), 1)
        # 语义表的机标在 v1 四栏，不在 annotation 列位，不能提示「未识别机标列」。
        self.assertNotIn('未识别机标列', ' '.join(notes))
        self.assertIn('识别为表头，已跳过', ' '.join(notes))

    def test_min_cols_follows_required_columns_not_rightmost(self):
        from intake import t2v_semantic
        layout = t2v_semantic.build_layout(
            {'sample_id': 1, 'target': 2, 'quality_opinion': 19}, [])
        self.assertEqual(layout['min_cols'], 3)

    # ── 返修项 1：可选 ID 位于末尾且为空时，不得抬高最小列数 ──────────────

    @staticmethod
    def _tsv(rows):
        out = io.StringIO()
        writer = csv.writer(out, delimiter='\t', lineterminator='\n',
                            quoting=csv.QUOTE_MINIMAL)
        for row in rows:
            writer.writerow(row)
        return out.getvalue()

    @staticmethod
    def _header(raw_first=True):
        """raw_id 在前、数据ID 在后的标准 14 列表头。"""
        return ['raw_id', '数据ID', '视频地址', '风格特点v1', '内容总结v1',
                '动态描述v1', '静态描述v1', '基调v2', '场景v2', '主体v2',
                '画面元素v2', '总结v2', '自然指令v2', '质检意见']

    @staticmethod
    def _row(sample_id, raw_id, url):
        return [raw_id, sample_id, url, '影视摄影', '一句话总结', '0-3秒,全景平视',
                '画面光线明亮', '基调', '场景', '主体', '元素', '总结', '指令', '']

    def test_optional_id_at_tail_trimmed_still_imports(self):
        """sample_id 有值、raw_id 在末尾且该行为空被裁掉：不得报列数不足。"""
        header = ['数据ID', '视频地址', '风格特点v1', '内容总结v1', '动态描述v1',
                  '静态描述v1', '基调v2', '场景v2', '主体v2', '画面元素v2',
                  '总结v2', '自然指令v2', '质检意见', 'raw_id']
        url = 'http://media.example.invalid/ttv/videos/demo_0001.mp4'
        row = ['SL0001', url, '影视摄影', '一句话总结', '0-3秒,全景平视',
               '画面光线明亮', '基调', '场景', '主体', '元素', '总结', '指令']  # 12 列
        tasks, _notes = parser.parse_table_text(self._tsv([header, row]), '尾空')
        self.assertEqual([t['sample_id'] for t in tasks], ['SL0001'])
        self.assertEqual(len(tasks[0]['assets']), 1)

    def test_two_ids_in_either_order_give_same_result(self):
        """两个 ID 前后换序，结果必须一致。"""
        url = 'http://media.example.invalid/ttv/videos/demo_0002.mp4'
        forward = ['raw_id', '数据ID'] + ['视频地址', '风格特点v1', '内容总结v1',
                   '动态描述v1', '静态描述v1', '基调v2', '场景v2', '主体v2',
                   '画面元素v2', '总结v2', '自然指令v2', '质检意见']
        row_forward = ['DEMO_0002', 'SL0002', url, '影视摄影', '总结', '动态',
                       '静态', '基调', '场景', '主体', '元素', '总结v2', '指令', '']
        reversed_header = ['数据ID'] + forward[2:] + ['raw_id']
        row_reversed = ['SL0002', url, '影视摄影', '总结', '动态', '静态', '基调',
                        '场景', '主体', '元素', '总结v2', '指令', '', 'DEMO_0002']
        a, _ = parser.parse_table_text(self._tsv([forward, row_forward]), 'A')
        b, _ = parser.parse_table_text(self._tsv([reversed_header, row_reversed]), 'B')
        self.assertEqual(a[0]['sample_id'], b[0]['sample_id'])
        self.assertEqual(a[0]['tv2_meta']['v1_fields'], b[0]['tv2_meta']['v1_fields'])
        self.assertEqual(a[0]['tv2_meta']['work_mode'], b[0]['tv2_meta']['work_mode'])

    def test_row_id_falls_back_to_raw_id_when_sample_id_empty(self):
        """数据ID 列为空、原始ID 有值：按二选一规则仍可导入。"""
        url = 'http://media.example.invalid/ttv/videos/demo_0003.mp4'
        header = self._header(True)
        row = self._row('', 'DEMO_0003', url)
        tasks, _ = parser.parse_table_text(self._tsv([header, row]), '回退')
        self.assertEqual([t['sample_id'] for t in tasks], ['DEMO_0003'])

    def test_both_ids_empty_still_errors(self):
        """两个 ID 都为空必须明确报错，不能静默跳过。"""
        url = 'http://media.example.invalid/ttv/videos/demo_0004.mp4'
        header = self._header(True)
        row = self._row('', '', url)
        with self.assertRaises(parser.IntakeError) as ctx:
            parser.parse_table_text(self._tsv([header, row]), '双空')
        self.assertIn('缺少样本 ID', str(ctx.exception))

    def test_empty_video_cell_still_errors(self):
        """视频地址单元格为空必须报错：放宽列数不许放宽必需列。"""
        header = self._header(True)
        row = self._row('SL0005', 'DEMO_0005', '')
        with self.assertRaises(parser.IntakeError) as ctx:
            parser.parse_table_text(self._tsv([header, row]), '空地址')
        self.assertIn('视频地址为空', str(ctx.exception))

    def test_min_cols_ignores_optional_id_columns(self):
        """min_cols 只跟视频地址走；任一 ID 列在末尾都不抬高下限。"""
        from intake import t2v_semantic
        layout = t2v_semantic.build_layout(
            {'sample_id': 1, 'raw_id': 13, 'target': 2, 'quality_opinion': 12}, [])
        self.assertEqual(layout['min_cols'], 3)
        self.assertEqual(layout['id_columns'], [1, 13])
        layout_rev = t2v_semantic.build_layout(
            {'raw_id': 0, 'sample_id': 13, 'target': 2}, [])
        self.assertEqual(layout_rev['min_cols'], 3)
        self.assertEqual(layout_rev['id_columns'], [13, 0])


if __name__ == '__main__':
    unittest.main()
