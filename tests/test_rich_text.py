"""T2V 四色编辑、持久化与飞书富文本剪贴板回归测试。"""
import csv
from html import unescape
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from intake import identity, parser
from intake.review_ui import ReviewMixin
from intake.rich_text import (COLORS, FEISHU_DOC_COLORS, FONT_SIZE_CSS,
                              PASTE_FONT_SIZE_PT, build_document_clipboard,
                              build_document_html, build_sheet_html,
                              build_tv2_rich_html, plain_runs, validate_runs)
from intake.state import BatchState
from intake.task_transfer import make_bundle, unpack_bundle


SECTIONS = {name: name + '原文' for name in parser.TV2_SECTIONS}


def sample_task():
    row = ['', 'SAMPLE-RICH', '是', 'https://example.invalid/main.mp4', '',
           *SECTIONS.values(), '标注', '完成', '']
    header = ['raw_id', 'sample_id', '有音轨', '视频地址', '视频备用地址',
              *parser.TV2_SECTIONS, '标注人', '视频标注状态', 'caption_v2']
    buffer = io.StringIO()
    csv.writer(buffer, delimiter='\t', lineterminator='\n').writerows([header, row])
    return parser.parse_table_text(buffer.getvalue())[0][0]


def sample_runs():
    return {
        **plain_runs(SECTIONS),
        '基调': [
            {'text': '黑色<原文>&\n', 'color': 'black'},
            {'text': '新增绿色', 'color': 'green'},
            {'text': '深黄', 'color': 'yellow'},
            {'text': '红色', 'color': 'red'},
        ],
    }


class RichTextTests(unittest.TestCase):
    def test_validate_runs_merges_neighbors_and_rejects_mismatch(self):
        values = dict(SECTIONS)
        runs = sample_runs()
        values['基调'] = '黑色<原文>&\n新增绿色深黄红色'
        runs['场景'] = [
            {'text': '场', 'color': 'green'}, {'text': '景原文', 'color': 'green'}]
        checked = validate_runs(values, runs)
        self.assertEqual(checked['场景'], [{'text': '场景原文', 'color': 'green'}])
        self.assertEqual(checked['基调'][1], {'text': '新增绿色', 'color': 'green'})
        runs['基调'][0]['color'] = 'expression(alert(1))'
        with self.assertRaises(ValueError):
            validate_runs(values, runs)
        runs = sample_runs()
        runs['基调'][1]['text'] = '与正文不同'
        with self.assertRaises(ValueError):
            validate_runs(values, runs)

    def test_html_has_one_row_six_cells_safe_colors_and_line_breaks(self):
        values = dict(SECTIONS)
        values['基调'] = '黑色<原文>&\n新增绿色深黄红色'
        html = build_tv2_rich_html(values, sample_runs())
        self.assertEqual(html.count('<td '), 6)
        self.assertEqual(html.count('<tr>'), 1)
        self.assertIn('mso-data-placement:same-cell', html)
        self.assertIn('<br>', html)
        self.assertIn('&lt;原文&gt;&amp;', html)
        for name in ('black', 'green', 'yellow', 'red'):
            self.assertIn('color:' + COLORS[name], html)
        self.assertNotIn('<原文>', html)

    def test_tv2_document_clipboard_outputs_flat_html_with_all_six_colored_sections(self):
        from intake.rich_text import build_tv2_document_clipboard
        values = dict(SECTIONS)
        values['基调'] = '黑色<原文>&\n新增绿色深黄红色'
        plain, html = build_tv2_document_clipboard(values, sample_runs())
        self.assertIn('## 基调', plain)
        self.assertIn('## 自然指令', plain)
        self.assertTrue(html.startswith("<meta charset='utf-8'>"))
        self.assertNotIn('<table', html)
        for name in ('black', 'green', 'yellow', 'red'):
            self.assertIn('color:' + COLORS[name], html)

    def test_sections_and_colors_survive_reload_and_task_bundle(self):
        task = sample_task()
        task['assets'] = []
        values = dict(SECTIONS)
        values['基调'] = '黑色<原文>&\n新增绿色深黄红色'
        runs = sample_runs()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            batch = root / 'batch'
            batch.mkdir()
            state = BatchState(str(batch))
            state.register_task(task)
            state.save()
            tool = ReviewMixin()
            tool.current_batch_dir = str(batch)
            tool._save_review_sections(task, values, runs)
            key = identity.task_key(task)
            restored = ReviewMixin()
            restored.current_batch_dir = str(batch)
            restored._load_review_sections()
            restored._load_review_section_runs()
            self.assertEqual(restored._review_sections[key], values)
            self.assertEqual(restored._review_section_runs[key],
                             validate_runs(values, runs))
            archive = root / 'task.zip'
            make_bundle(state, task, [], '', {}, archive,
                        sections=values, section_runs=runs)
            restored.current_batch_dir = unpack_bundle(archive, root / 'restored')
            restored._review_sections_root = None
            restored._review_section_runs_root = None
            restored._load_review_sections()
            restored._load_review_section_runs()
            self.assertEqual(restored._review_sections[key], values)
            self.assertEqual(restored._review_section_runs[key],
                             validate_runs(values, runs))

    def test_rich_copy_action_writes_tsv_and_html_to_native_clipboard(self):
        task = sample_task()
        task['assets'] = []
        values = dict(SECTIONS)
        values['基调'] = '黑色<原文>&\n新增绿色深黄红色'
        runs = sample_runs()
        calls = []

        class Server:
            def finish(self, cid, ok, message=''):
                calls.append(('finish', ok, message))

        with tempfile.TemporaryDirectory() as directory:
            state = BatchState(directory)
            state.register_task(task)
            state.save()
            tool = ReviewMixin()
            tool.current_batch_dir = directory
            tool.tasks = [task]
            tool.state = state
            tool._review_server = Server()
            tool._write_tv2_archive = lambda: ('archive.tsv', 1)
            tool._publish_review = lambda force=False: None
            with patch('intake.rich_clipboard.copy_rich_table',
                       side_effect=lambda text, html: calls.append(('copy', text, html))):
                tool._review_action({'id': 'test', 'data': {
                    'action': 'copy_sections_rich', 'task': identity.task_key(task),
                    'sections': values, 'runs': runs,
                }})
        copy = next(call for call in calls if call[0] == 'copy')
        self.assertEqual(list(csv.reader(io.StringIO(copy[1]), delimiter='\t')),
                         [[values[name] for name in parser.TV2_SECTIONS]])
        self.assertEqual(copy[2].count('<td '), 6)
        self.assertIn('color:' + COLORS['green'], copy[2])
        self.assertTrue(any(call[0] == 'finish' and call[1] for call in calls))

    def test_single_cell_copy_carries_exact_color_runs_and_tsv(self):
        from intake.rich_text import build_cell_clipboard

        values = {**SECTIONS, '自然指令': '你"好"！\n<主体1>\t继续'}
        runs = plain_runs(values)
        runs['自然指令'] = [
            {'text': '你"', 'color': 'black'},
            {'text': '好', 'color': '#00FF00'},
            {'text': '"！\n<主体1>\t继续', 'color': '#16875D'},
        ]

        class CellReader(HTMLParser):
            def __init__(self):
                super().__init__()
                self.cells = []

            def handle_starttag(self, tag, attrs):
                if tag == 'td':
                    self.cells.append(json.loads(dict(attrs)['data-sheet-value']))

        text, html = build_cell_clipboard(values, runs, '自然指令')
        self.assertEqual(list(csv.reader(io.StringIO(text), delimiter='\t')),
                         [[values['自然指令']]])
        parsed = CellReader()
        parsed.feed(html)
        self.assertEqual(len(parsed.cells), 1)
        self.assertEqual([part['text'] for part in parsed.cells[0]],
                         [run['text'] for run in runs['自然指令']])
        self.assertEqual([part['style']['foreColor'] for part in parsed.cells[0]],
                         ['#1F2329', '#00FF00', '#16875D'])
        self.assertIn('<span style="color:#00FF00;color:rgb(0, 255, 0);font-size:10pt">'
                      '<font color="#00FF00">好</font></span>', html)
        self.assertNotIn(SECTIONS['总结'], html)

    def test_frontend_exposes_four_colors_and_rich_copy_action(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / 'intake' / 'review.html').read_text(encoding='utf-8')
        rich_js = (root / 'intake' / 't2v_rich.js').read_text(encoding='utf-8')
        editor_js = (root / 'intake' / 't2v.js').read_text(encoding='utf-8')
        server = (root / 'intake' / 'review.py').read_text(encoding='utf-8')
        for color in ('yellow', 'green', 'red', 'black'):
            self.assertIn('data-color="' + color + '"', html)
            self.assertIn(color + ':', rich_js)
        self.assertIn('id="copy-sections-rich"', html)
        self.assertIn("api(action, payload)", editor_js)
        self.assertIn("'copy_sections_rich'", server)
        self.assertIn('t2v_rich.js', html)


    def test_feishu_palette_is_the_lark_doc_textcolor_palette(self):
        # 取自 Lark.app/.../space.asar 的 --ccmtoken-doc-textcolor-* token。
        self.assertEqual(COLORS, {
            'black': '#1F2329', 'gray': '#8F959E', 'red': '#D83931',
            'orange': '#DE7802', 'yellow': '#DC9B04', 'green': '#2EA121',
            'blue': '#245BDB', 'purple': '#6425D0'})
        self.assertIs(COLORS, FEISHU_DOC_COLORS)
        root = Path(__file__).resolve().parent.parent
        html = (root / 'intake' / 'review.html').read_text(encoding='utf-8')
        css = (root / 'intake' / 't2v.css').read_text(encoding='utf-8')
        rich_js = (root / 'intake' / 't2v_rich.js').read_text(encoding='utf-8')
        for name, value in COLORS.items():
            self.assertIn('data-color="' + name + '"', html)
            self.assertIn(name + ":'" + value + "'", rich_js)
            self.assertIn('data-color="' + name + '"] { --annotation-color: '
                          + value.lower(), css)

    def test_paste_font_size_is_standard_10pt_in_every_shape(self):
        """飞书标准字号 10：文档片段、表格 td、每个 span 都不能残留旧的 11 号。"""
        from intake.rich_text import build_sheet_clipboard

        self.assertEqual(PASTE_FONT_SIZE_PT, 10)
        self.assertEqual(FONT_SIZE_CSS, 'font-size:10pt')
        values = {**SECTIONS, '自然指令': '你好！'}
        runs = plain_runs(values)
        runs['自然指令'] = [
            {'text': '你', 'color': 'black'},
            {'text': '好', 'color': 'green'},
            {'text': '！', 'color': 'black'},
        ]
        _, doc_html = build_document_clipboard(values, runs, '自然指令')
        _, sheet_html = build_sheet_clipboard(values, runs, '自然指令')
        row_html = build_tv2_rich_html(values, runs)
        for name, html in (('doc', doc_html), ('sheet', sheet_html),
                           ('six-column', row_html)):
            with self.subTest(shape=name):
                self.assertNotIn('11pt', html)
                self.assertIn(FONT_SIZE_CSS, html)
        # 每个色段都自带字号：按 run 读的解析器也不会退回旧默认字号。
        self.assertEqual(doc_html.count(FONT_SIZE_CSS), 3)
        self.assertEqual(sheet_html.count(FONT_SIZE_CSS),
                         sheet_html.count('<span style=') +
                         sheet_html.count('<td data-sheet-value='))
        self.assertEqual(row_html.count(FONT_SIZE_CSS),
                         row_html.count('<span style=') +
                         row_html.count('<td data-sheet-value='))
        # 单元格富文本 JSON 不写字号：交给飞书按默认 10 号补全，避免 pt/px 歧义。
        payload = json.loads(unescape(
            re.search(r'data-sheet-value="([^"]*)"', sheet_html).group(1)))
        self.assertNotIn('fontSize', json.dumps(payload))
        # 两个生成器与后端源码里都不允许再出现硬编码的 11 号。
        root = Path(__file__).resolve().parent.parent
        for rel in ('intake/rich_text.py', 'intake/t2v_rich.js'):
            source = (root / rel).read_text(encoding='utf-8')
            self.assertNotIn('11pt', source, rel)
        self.assertIn('const FONT_SIZE_PT = 10;',
                      (root / 'intake' / 't2v_rich.js').read_text(encoding='utf-8'))

    def test_document_clipboard_carries_black_green_black_exactly(self):
        values = {**SECTIONS, '自然指令': '你好！'}
        runs = plain_runs(values)
        runs['自然指令'] = [
            {'text': '你', 'color': 'black'},
            {'text': '好', 'color': 'green'},
            {'text': '！', 'color': 'black'},
        ]
        text, html = build_document_clipboard(values, runs, '自然指令')
        self.assertEqual(text, '你好！')
        self.assertTrue(html.startswith("<meta charset='utf-8'>"))
        for banned in ('<table', '<td', '<html', '<body', 'data-sheet-value'):
            self.assertNotIn(banned, html)
        self.assertEqual(html.count('<span style='), 3)
        self.assertEqual(html.count(FONT_SIZE_CSS), 3)
        self.assertIn('color:#1F2329;color:rgb(31, 35, 41)', html)
        self.assertIn('color:#2EA121;color:rgb(46, 161, 33)', html)
        self.assertIn('<font color="#2EA121">好</font>', html)
        self.assertEqual(build_document_html(runs['自然指令']), html)
        # 同一色值在三种表示里都出现，任一解析器拿到的都是同一个 RGB 三元组。
        self.assertEqual(html.count('color:#1F2329'), 2)
        self.assertEqual(html.count('color:#2EA121'), 1)
        self.assertEqual(html.count('rgb(31, 35, 41)'), 2)
        self.assertEqual(html.count('rgb(46, 161, 33)'), 1)

    def test_document_clipboard_escapes_text_and_keeps_line_breaks(self):
        values = {**SECTIONS, '自然指令': 'A<&>\nB'}
        runs = plain_runs(values)
        runs['自然指令'] = [
            {'text': 'A<&>\n', 'color': 'blue'}, {'text': 'B', 'color': 'red'}]
        text, html = build_document_clipboard(values, runs, '自然指令')
        self.assertEqual(text, 'A<&>\nB')
        self.assertIn('A&lt;&amp;&gt;<br>', html)
        self.assertNotIn('A<&>', html)
        self.assertIn('color:#245BDB', html)
        self.assertIn('rgb(36, 91, 219)', html)
        self.assertIn('color:#D83931', html)

    def test_single_field_action_uses_feishu_document_clipboard(self):
        task = sample_task()
        task['assets'] = []
        values = dict(SECTIONS)
        values['自然指令'] = '你好！'
        runs = plain_runs(values)
        runs['自然指令'] = [
            {'text': '你', 'color': 'black'},
            {'text': '好', 'color': 'green'},
            {'text': '！', 'color': 'black'},
        ]
        calls = []

        class Server:
            def finish(self, cid, ok, message=''):
                calls.append(('finish', ok, message))

        with tempfile.TemporaryDirectory() as directory:
            state = BatchState(directory)
            state.register_task(task)
            state.save()
            tool = ReviewMixin()
            tool.current_batch_dir = directory
            tool.tasks = [task]
            tool.state = state
            tool._review_server = Server()
            with patch('intake.rich_clipboard.copy_rich_table',
                       side_effect=lambda text, html:
                       calls.append(('copy', text, html))):
                tool._review_action({'id': 'test', 'data': {
                    'action': 'copy_sections_rich', 'task': identity.task_key(task),
                    'field': '自然指令', 'sections': values, 'runs': runs}})
        copy = next(call for call in calls if call[0] == 'copy')
        self.assertEqual(copy[1], '你好！')
        self.assertNotIn('<table', copy[2])
        self.assertIn('color:#2EA121', copy[2])
        self.assertIn('<font color="#2EA121">好</font>', copy[2])
        self.assertTrue(any(call[0] == 'finish' and call[1] for call in calls))

    def test_rich_clipboard_matches_lark_pasteboard_flavors(self):
        source = (Path(__file__).resolve().parent.parent / 'intake' /
                  'rich_clipboard.py').read_text(encoding='utf-8')
        self.assertIn("'Apple HTML pasteboard type'", source)
        self.assertIn('NSPasteboardTypeHTML', source)
        self.assertIn('NSStringPboardType', source)
        # RTF 会引入 AppKit 色彩空间换算偏色，飞书也不读它。
        self.assertNotIn('NSPasteboardTypeRTF', source)
        self.assertNotIn('Rich Text Format', source)

    def test_cf_html_wraps_bare_fragments_for_windows(self):
        from intake.rich_clipboard import _cf_html
        payload = _cf_html("<meta charset='utf-8'><span style=\"color:#2EA121\">好</span>")
        self.assertIn(b'<!--StartFragment-->', payload)
        self.assertIn(b'<!--EndFragment-->', payload)
        self.assertIn(b'<span style="color:#2EA121">', payload)
        # StartFragment 必须落在片段正文起点，否则 Windows 粘贴会截掉内容。
        header = payload.split(b'<html>', 1)[0].decode('ascii')
        start = int([line for line in header.splitlines()
                     if line.startswith('StartFragment:')][0].split(':')[1])
        self.assertEqual(payload[start:start + 1], b'<')


    def test_sheet_clipboard_has_charset_cell_json_and_exact_colors(self):
        from intake.rich_text import build_sheet_clipboard

        values = {**SECTIONS, '自然指令': '你好！\n第二行'}
        runs = plain_runs(values)
        runs['自然指令'] = [
            {'text': '你', 'color': 'black'},
            {'text': '好', 'color': 'green'},
            {'text': '！\n第二行', 'color': 'black'},
        ]
        text, html = build_sheet_clipboard(values, runs, '自然指令')
        # 纯文本兜底不带 TSV 引号/制表符，飞书表格退回读它时仍是干净的一格。
        self.assertEqual(text, '你好！\n第二行')
        self.assertTrue(html.startswith(
            '<html><head><meta charset="utf-8"></head><body><table'))
        self.assertEqual(html.count('<td data-sheet-value='), 1)
        self.assertIn('<br>', html)
        payload = json.loads(unescape(
            re.search(r'data-sheet-value="([^"]*)"', html).group(1)))
        self.assertEqual([part['text'] for part in payload],
                         ['你', '好', '！\n第二行'])
        self.assertEqual([part['fontColor'] for part in payload],
                         ['#1F2329', '#2EA121', '#1F2329'])
        self.assertEqual([part['style']['foreColor'] for part in payload],
                         ['#1F2329', '#2EA121', '#1F2329'])
        self.assertIn('font-family:Arial,sans-serif;font-size:10pt', html)
        self.assertNotIn('11pt', html)
        # 同一色值三重写，任一粘贴解析器拿到的都是同一 RGB 三元组。
        self.assertIn('color:#2EA121;color:rgb(46, 161, 33)', html)
        self.assertIn('<font color="#2EA121">好</font>', html)
        self.assertNotIn('public.rtf', html)

    def test_six_column_sheet_html_has_cell_json_for_every_column(self):
        values = dict(SECTIONS)
        values['基调'] = '黑色<原文>&\n新增绿色深黄红色'
        html = build_tv2_rich_html(values, sample_runs())
        self.assertIn('<meta charset="utf-8">', html)
        self.assertEqual(html.count('<td data-sheet-value='), 6)
        self.assertEqual(html.count('<tr>'), 1)
        self.assertIn('&lt;原文&gt;&amp;', html)
        self.assertIn('color:#2EA121', html)

    def test_single_field_sheet_target_uses_table_html(self):
        task = sample_task()
        task['assets'] = []
        values = dict(SECTIONS)
        values['自然指令'] = '你好！'
        runs = plain_runs(values)
        runs['自然指令'] = [
            {'text': '你', 'color': 'black'},
            {'text': '好', 'color': 'green'},
            {'text': '！', 'color': 'black'},
        ]
        calls = []

        class Server:
            def finish(self, cid, ok, message=''):
                calls.append(('finish', ok, message))

        with tempfile.TemporaryDirectory() as directory:
            state = BatchState(directory)
            state.register_task(task)
            state.save()
            tool = ReviewMixin()
            tool.current_batch_dir = directory
            tool.tasks = [task]
            tool.state = state
            tool._review_server = Server()
            with patch('intake.rich_clipboard.copy_rich_table',
                       side_effect=lambda text, html:
                       calls.append(('copy', text, html))):
                tool._review_action({'id': 'test', 'data': {
                    'action': 'copy_sections_rich', 'task': identity.task_key(task),
                    'field': '自然指令', 'sections': values, 'runs': runs,
                    'target': 'sheet'}})
        copy = next(call for call in calls if call[0] == 'copy')
        self.assertEqual(copy[1], '你好！')
        self.assertIn('<table', copy[2])
        self.assertIn('<meta charset="utf-8">', copy[2])
        self.assertIn('data-sheet-value', copy[2])
        self.assertIn('color:#2EA121', copy[2])
        self.assertIn(FONT_SIZE_CSS, copy[2])
        self.assertIn('10 号字', next(call[2] for call in calls if call[0] == 'finish'))
        self.assertIn('表格', next(call[2] for call in calls if call[0] == 'finish'))

    def test_frontend_takes_over_native_copy_and_exposes_target_switch(self):
        root = Path(__file__).resolve().parent.parent
        rich_js = (root / 'intake' / 't2v_rich.js').read_text(encoding='utf-8')
        editor_js = (root / 'intake' / 't2v.js').read_text(encoding='utf-8')
        html = (root / 'intake' / 'review.html').read_text(encoding='utf-8')
        css = (root / 'intake' / 't2v.css').read_text(encoding='utf-8')
        # 浏览器原生 ⌘C 会写出偏色 RTF + webarchive，必须被同步接管。
        self.assertIn("addEventListener?.('copy'", rich_js)
        self.assertIn("setData('text/html'", rich_js)
        self.assertIn("setData('text/plain'", rich_js)
        self.assertIn('preventDefault()', rich_js)
        self.assertIn('buildSheetHtml', rich_js)
        self.assertIn('id="section-copy-target"', html)
        self.assertIn('#section-copy-target', css)
        self.assertIn('target:R2VRichText.getCopyTarget()', editor_js)

    @unittest.skipUnless(shutil.which('node'), 'node 不可用')
    def test_js_and_python_emit_byte_identical_clipboard_html(self):
        root = Path(__file__).resolve().parent.parent
        runs = [
            {'text': '你', 'color': 'black'},
            {'text': '好', 'color': 'green'},
            {'text': '！\n<&>', 'color': 'black'},
        ]
        values = {**SECTIONS, '自然指令': '你好！\n<&>'}
        full_runs = plain_runs(values)
        full_runs['自然指令'] = runs
        script = (
            "require(process.argv[2]);\n"
            "const runs = JSON.parse(process.argv[3]);\n"
            "const rich = globalThis.R2VRichText;\n"
            "process.stdout.write(JSON.stringify({\n"
            "  size: rich.FONT_SIZE_PT,\n"
            "  doc: rich.buildDocumentHtml(runs),\n"
            "  sheet: rich.buildSheetHtml(runs)\n}));\n")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'check.cjs'
            path.write_text(script, encoding='utf-8')
            output = subprocess.run(
                [shutil.which('node'), str(path),
                 str(root / 'intake' / 't2v_rich.js'), json.dumps(runs)],
                capture_output=True, text=True, timeout=30, check=True)
        emitted = json.loads(output.stdout)
        self.assertEqual(emitted['size'], PASTE_FONT_SIZE_PT)
        self.assertEqual(emitted['doc'], build_document_html(runs))
        self.assertEqual(emitted['sheet'],
                         build_sheet_html(values, full_runs, ('自然指令',)))
        self.assertIn('&lt;&amp;&gt;', emitted['sheet'])
        self.assertIn(FONT_SIZE_CSS, emitted['doc'])
        self.assertIn(FONT_SIZE_CSS, emitted['sheet'])


if __name__ == '__main__':
    unittest.main()
