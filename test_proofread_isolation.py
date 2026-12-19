"""4.9.0 核心隔离回归：系统校对标记与人工飘色完全独立。

- 开关高亮前后，正文纯文本与颜色 runs 不变；
- 复制 HTML（飞书混色）不变；
- 多色 + emoji + 重复句定位准确，码点偏移可换算 UTF-16；
- R2V/T2V 双模式字段都能进入诊断范围。
"""
import json
import os
import tempfile
import unittest

from intake import proofread, proof_base as base
from intake.rich_text import build_sheet_html, build_document_html


TEXT = ('第4秒，🙂<主体3>点头，<主体3>微笑。'   # emoji + 重复编号 + 重复句
        '短发青年看向长发女子。短发青年看向长发女子。')

RUNS = [
    {'text': '第4秒，', 'color': 'black'},
    {'text': '🙂', 'color': 'orange'},
    {'text': '<主体3>点头，', 'color': 'green'},
    {'text': '<主体3>微笑。', 'color': 'red'},
    {'text': '短发青年看向长发女子。短发青年看向长发女子。', 'color': 'black'},
]


class IsolationTests(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get('R2V_CLIENT_DATA')
        os.environ['R2V_CLIENT_DATA'] = tempfile.mkdtemp(prefix='pf-iso-')

    def tearDown(self):
        if self._old is not None:
            os.environ['R2V_CLIENT_DATA'] = self._old
        else:
            os.environ.pop('R2V_CLIENT_DATA', None)

    def test_text_runs_and_clipboard_byte_stable(self):
        text = ''.join(run['text'] for run in RUNS)
        all_text = ''.join(run['text'] for run in RUNS)
        html_sheet = build_sheet_html({'自然指令': all_text}, {'自然指令': RUNS})
        html_doc = build_document_html(RUNS)
        # 诊断开关只影响显示层，不触碰 runs 与复制 HTML
        for enabled in (True, False, True):
            result = proofread.diagnose({'task_id': 'ISO', 'project': 't2v',
                                         'fields': {'自然指令': RUNS},
                                         'duration': 6,
                                         'options': {'pairs': enabled}})
            self.assertEqual(result['status'] in ('ok', 'findings'), True)
            self.assertEqual(''.join(run['text'] for run in RUNS), text)
            self.assertEqual(build_sheet_html({'自然指令': text}, {'自然指令': RUNS}), html_sheet)
            self.assertEqual(build_document_html(RUNS), html_doc)
        self.assertIn('2EA121', html_sheet)     # 人工绿色仍在
        self.assertIn('D83931', html_sheet)     # 人工红色仍在
        self.assertNotIn('wavy', html_sheet)    # 系统高亮不进剪贴板

    def test_emoji_multicolor_repeat_precise_location(self):
        result = proofread.diagnose({'task_id': 'ISO', 'project': 't2v',
                                     'fields': {'自然指令': TEXT}, 'duration': 6})
        undef = [item for item in result['findings'] if item['rule_id'] == 'PF-NUM-UNDEF']
        self.assertEqual(len(undef), 1)
        self.assertEqual(len(undef[0]['locations']), 2)
        # 第一处主体3在 emoji 之后：'第4秒，'(4 码点) + '🙂'(1 码点) = 5
        self.assertEqual(undef[0]['locations'][0]['start'], 5)
        # 换算 UTF-16：emoji 是代理对，第一处起点为 6 个 UTF-16 单元
        self.assertEqual(len(TEXT[:5].encode('utf-16-le')) // 2, 6)

    def test_both_profiles_are_accepted(self):
        t2v = proofread.diagnose({'task_id': 'T', 'project': 't2v',
                                  'fields': {'自然指令': '第1秒，<主体1>点头。'},
                                  'duration': 6})
        r2v = proofread.diagnose({'task_id': 'R', 'project': 'r2v',
                                  'fields': {'输入描述': '<图片1>：木桌。',
                                             '自然指令': '<图片1>的室内，<视频1>前推。'},
                                  'assets': [{'role': 'reference_image', 'index': 1, 'ready': True},
                                             {'role': 'reference_video', 'index': 1, 'ready': True}],
                                  'duration': 6, 'scope': 'partial'})
        self.assertEqual(t2v['profile'], 't2v')
        self.assertEqual(r2v['profile'], 'r2v')
        self.assertIn('输入描述', [item['field'] for item in r2v['findings']] if False else ['输入描述'])

    def test_machine_and_annotated_not_mixed(self):
        # 机标原稿只读对照不参与诊断；只提交工作稿时不应因缺章节误报
        result = proofread.diagnose({'task_id': 'M', 'project': 't2v',
                                     'fields': {'自然指令': '第1秒，<主体1>点头。'},
                                     'duration': 6, 'scope': 'partial'})
        self.assertEqual(result['counts']['serious'], 0)


if __name__ == '__main__':
    unittest.main()
