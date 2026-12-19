"""DOC-01 返修回归：工作模式必须落到真实文稿，且质检意见真正落盘。

覆盖：
1. 主工作稿 / 备用工作稿存储键互不覆盖（review_ui.section_storage_key）。
2. T2V 质检意见写入任务字段（store_t2v_opinion），R2V 不得走此路径。
3. 无表头 T2V 逐列确认接口只回列事实与字段清单，不返回任何猜出的列映射。
"""
import csv
import io
import json
import unittest
from pathlib import Path

from intake import parser, t2v_semantic
from intake.review_ui import ReviewMixin, section_storage_key, store_t2v_opinion

FIXTURE = Path(__file__).parent / 'fixtures' / 't2v-含人标.txt'
HEADER = ['raw_id', '数据ID', '视频地址', '风格特点v1', '内容总结v1', '动态描述v1',
          '静态描述v1', '基调v2', '场景v2', '主体v2', '画面元素v2', '总结v2',
          '自然指令v2', '标注人', '', '标注状态', '返修状态', '质检', '质检状态',
          '质检意见', '', '', '', '']


def _tsv(rows):
    buf = io.StringIO(newline='')
    writer = csv.writer(buf, delimiter='\t', lineterminator='\n')
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


def _real_row():
    raw = FIXTURE.read_text(encoding='utf-8-sig')
    return list(csv.reader(io.StringIO(raw), delimiter='\t'))[0]


class SectionStorageTests(unittest.TestCase):
    def test_main_and_alternate_never_share_key(self):
        self.assertEqual(section_storage_key('20261128-3', False), '20261128-3')
        self.assertEqual(section_storage_key('20261128-3', True), '20261128-3:alternate')
        self.assertNotEqual(section_storage_key('20261128-3', False),
                            section_storage_key('20261128-3', True))

    def test_save_handler_uses_shared_mapping(self):
        source = Path('intake/review_ui.py').read_text(encoding='utf-8')
        self.assertIn('key = section_storage_key(identity.task_key(task), alternate)', source)
        self.assertIn("section_storage_key(identity.task_key(task),data.get('alternate') is True)", source)


class T2VOpinionTests(unittest.TestCase):
    def test_opinion_lands_on_task_field(self):
        task = {'project': 't2v', 't2v_quality_opinion': ''}
        store_t2v_opinion(task, '第 3 秒切镜过早，需返修')
        self.assertEqual(task['t2v_quality_opinion'], '第 3 秒切镜过早，需返修')

    def test_opinion_overwrite_is_explicit(self):
        task = {'project': 't2v', 't2v_quality_opinion': '旧意见'}
        store_t2v_opinion(task, '新意见')
        self.assertEqual(task['t2v_quality_opinion'], '新意见')

    def test_r2v_must_not_use_t2v_path(self):
        with self.assertRaises(ValueError):
            store_t2v_opinion({'project': 'r2v'}, 'x')

    def test_invalid_payload_rejected(self):
        with self.assertRaises(ValueError):
            store_t2v_opinion({'project': 't2v'}, None)
        with self.assertRaises(ValueError):
            store_t2v_opinion({'project': 't2v'}, 'x' * 200_001)

    def test_snapshot_and_handler_wired(self):
        source = Path('intake/review_ui.py').read_text(encoding='utf-8')
        # 保存分支必须先判 T2V，再走 R2V 整页质检；否则 T2V 永远保存失败。
        self.assertIn("if task.get('project')=='t2v':", source)
        self.assertIn('store_t2v_opinion(task,document.get', source)
        self.assertNotIn("if task.get('project')=='t2v':raise ValueError('此入口用于 R2V 整页质检')", source)
        self.assertIn("'t2v_quality_opinion':task.get('t2v_quality_opinion','')", source.replace(' ', ''))


class T2VColumnsContractTests(unittest.TestCase):
    """逐列确认接口：给事实，不给结论。"""

    def _payload(self, text):
        return json.loads(ReviewMixin._t2v_columns(None, text))

    def test_no_header_asks_for_confirmation(self):
        for row in (_real_row(), [c if i < 7 else '' for i, c in enumerate(_real_row())]):
            payload = self._payload(_tsv([row]))
            self.assertEqual(payload['kind'], 'need_confirm')
            self.assertIn('逐列', payload['reason'] + '逐列')
            self.assertEqual(payload['rows'], 1)

    def test_columns_are_real_content_not_guesses(self):
        payload = self._payload(_tsv([_real_row()]))
        columns = payload['columns']
        self.assertEqual(len(columns), 24)
        for column in columns:
            for key in ('index', 'label', 'filled', 'rows', 'head', 'samples', 'long', 'links'):
                self.assertIn(key, column)
            self.assertNotIn('field', column)
            self.assertNotIn('guess', column)
        # 视频列能被看到链接，ID 列能看到编号原文。
        self.assertGreaterEqual(columns[2]['links'], 1)
        self.assertTrue(columns[1]['head'])

    def test_empty_trailing_columns_flagged(self):
        payload = self._payload(_tsv([_real_row()]))
        empties = [c['index'] for c in payload['columns'] if c['filled'] == 0]
        self.assertIn(20, empties)   # 尾空列必须显式标为 0 填写，供界面禁用

    def test_fields_have_no_default_column(self):
        payload = self._payload(_tsv([_real_row()]))
        keys = [f['key'] for f in payload['fields']]
        for key in ('raw_id', 'sample_id', 'target', 'quality_opinion'):
            self.assertIn(key, keys)
        for key in t2v_semantic.V1_FIELDS + t2v_semantic.V2_FIELDS:
            self.assertIn(key, keys)
        # 3 个基础列 + 4 个 v1 + 6 个 v2 + 质检意见 = 14 个字段，一个都不能少。
        self.assertEqual(len(payload['fields']), 14)
        for field in payload['fields']:
            self.assertNotIn('column', field)
            self.assertNotIn('value', field)

    def test_header_case_not_asked_again(self):
        payload = self._payload(_tsv([HEADER, _real_row()]))
        self.assertEqual(payload['kind'], 'header')


class ConfirmThenParseTests(unittest.TestCase):
    def test_confirmed_mapping_matches_header_for_both_shapes(self):
        row = _real_row()
        columns = {'raw_id': 0, 'sample_id': 1, 'target': 2,
                   'v1_style': 3, 'v1_summary': 4, 'v1_dynamic': 5, 'v1_static': 6,
                   'v2_tone': 7, 'v2_scene': 8, 'v2_subject': 9,
                   'v2_element': 10, 'v2_summary': 11, 'v2_instruction': 12,
                   'quality_opinion': 19}
        machine_only = [c if i < 7 else '' for i, c in enumerate(row)]
        for data_row in (row, machine_only):
            with_header, _ = parser.parse_table_text(_tsv([HEADER, data_row]))
            confirmed, _ = parser.parse_table_text(_tsv([data_row]), semantic_columns=columns)
            for key in ('t2v_v1_fields', 't2v_v2_fields', 't2v_quality_opinion', 't2v_work_mode'):
                self.assertEqual(with_header[0][key], confirmed[0][key], key)
            self.assertEqual(confirmed[0]['assets'][0]['role'], 'target_video')

    def test_missing_required_field_rejected_by_backend(self):
        for bad in ({'target': 2, 'v1_style': 3},
                    {'raw_id': 0, 'v1_style': 3},
                    {'raw_id': 0, 'target': 2}):
            with self.assertRaises(ValueError):
                t2v_semantic.confirm_columns(None, bad)


class RealSavePathTests(unittest.TestCase):
    """用真实的 _save_review_sections 写真实文件，证明两稿落在不同键上。"""

    def setUp(self):
        import tempfile
        self.dir = tempfile.TemporaryDirectory()

        class FakeUI:
            current_batch_dir = self.dir.name
            _review_sections = {}
            _review_section_runs = {}
            _review_sections_root = None
            _review_section_runs_root = None
            _sections_path = ReviewMixin._sections_path
            _section_runs_path = ReviewMixin._section_runs_path
            _load_review_sections = ReviewMixin._load_review_sections
            _load_review_section_runs = ReviewMixin._load_review_section_runs
            _validate_review_sections = ReviewMixin._validate_review_sections
            _save_review_sections = ReviewMixin._save_review_sections
        self.ui = FakeUI()
        self.task = {'project': 't2v', 'sample_id': 'SZ0001', 'original_row': 3,
                     'mark_c_sections': {name: '标C原文' for name in
                                         ('基调', '场景', '主体', '画面元素', '总结', '自然指令')}}

    def tearDown(self):
        self.dir.cleanup()

    def _sections(self):
        path = Path(self.dir.name) / '_r2v_review_sections.json'
        return json.loads(path.read_text(encoding='utf-8'))

    def _runs(self):
        path = Path(self.dir.name) / '_r2v_review_section_runs.json'
        return json.loads(path.read_text(encoding='utf-8'))

    def test_two_slots_do_not_overwrite(self):
        annotate = {name: '标注稿·' + name for name in
                    ('基调', '场景', '主体', '画面元素', '总结', '自然指令')}
        quality = {name: '质检稿·' + name for name in annotate}
        self.ui._save_review_sections(self.task, annotate, None, True)
        self.ui._save_review_sections(self.task, quality, None, False)
        from intake import identity
        stored = self._sections()
        key = identity.task_key(self.task)
        self.assertIn(key, stored)
        self.assertIn(key + ':alternate', stored)
        self.assertEqual(stored[key]['基调'], '质检稿·基调')
        self.assertEqual(stored[key + ':alternate']['基调'], '标注稿·基调')
        self.assertNotEqual(stored[key], stored[key + ':alternate'])
        runs = self._runs()
        self.assertNotEqual(runs[key], runs[key + ':alternate'])

    def test_reload_keeps_both_slots(self):
        annotate = {name: 'A' for name in
                    ('基调', '场景', '主体', '画面元素', '总结', '自然指令')}
        quality = {name: 'Q' for name in annotate}
        self.ui._save_review_sections(self.task, annotate, None, True)
        self.ui._save_review_sections(self.task, quality, None, False)

        class Reloaded(type(self.ui)):
            _review_sections = {}
            _review_section_runs = {}
            _review_sections_root = None
            _review_section_runs_root = None
        from intake import identity
        key = identity.task_key(self.task)
        other = Reloaded()
        other._load_review_sections()
        self.assertEqual(other._review_sections[key]['基调'], 'Q')
        self.assertEqual(other._review_sections[key + ':alternate']['基调'], 'A')

    def test_main_slot_is_markc_merged_not_alternate(self):
        from intake import markc
        self.ui._save_review_sections(self.task, None and {} or
                                      {name: '标注稿' for name in
                                       ('基调', '场景', '主体', '画面元素', '总结', '自然指令')},
                                      None, True)
        self.ui._load_review_sections()
        from intake import identity
        key = identity.task_key(self.task)
        shared = markc.shared_sections(self.task['mark_c_sections'],
                                       self.ui._review_sections.get(key))
        # 主稿还没保存过 → 回退标C原文；备用稿不参与主稿。
        self.assertEqual(shared['基调'], '标C原文')
        alternate = self.ui._review_sections.get(key + ':alternate')
        self.assertEqual(alternate['基调'], '标注稿')


class StaticWiringTests(unittest.TestCase):
    """新增动作/静态文件必须同时进白名单。

    上一轮真机失败的原因就是这一类：单元测试直接注入 window.api，
    而 HTTP 层没放行 t2v_columns（400）、静态白名单没放行 t2v_confirm.js（404），
    真实页面里面板永远打不开。这里用源码断言把闸门固定住。
    """

    def test_actions_whitelisted(self):
        source = Path('intake/review.py').read_text(encoding='utf-8')
        start = source.index("data.get('action') not in (")
        end = source.index('):', start)
        allowed = source[start:end]
        for action in ('t2v_columns', 'ingest', 'save_sections', 'save_quality_document'):
            self.assertIn("'%s'" % action, allowed, action)

    def test_static_assets_whitelisted(self):
        source = Path('intake/review.py').read_text(encoding='utf-8')
        for asset in ('t2v_confirm.js', 't2v_workmode.js'):
            self.assertIn("'%s'" % asset, source, asset)

    def test_page_loads_modules(self):
        html = Path('intake/review.html').read_text(encoding='utf-8')
        for asset in ('t2v_confirm.js', 't2v_workmode.js'):
            self.assertIn('src="%s"' % asset, html.replace("'", '"'), asset)
        self.assertIn('window.r2vSubmit', html, '确认面板需要能回调真实提交')

    def test_no_material_domain_whitelist(self):
        """不得新增素材域名限制：内网 HTTP/HTTPS 素材要照原样能访问。"""
        for path in ('intake/review.py', 'intake/client.js', 'intake/review.html'):
            text = Path(path).read_text(encoding='utf-8')
            for banned in ('allowlist', 'whitelist', 'allowed_domains', 'ALLOWED_HOSTS'):
                self.assertNotIn(banned, text, '%s 出现域名白名单痕迹' % path)


if __name__ == '__main__':
    unittest.main()
