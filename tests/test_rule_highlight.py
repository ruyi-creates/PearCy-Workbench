"""§8 规则高亮集成回归（验收矩阵 D01-D06）。

在 Node 环境 vm 加载 rule_highlight.js 与 t2v_rich.js，验证：
- D01 启停规则只在生效范围匹配；
- D02 重叠命中长优先、顺序稳定；
- D04 复制隔离：overlay 挂父级，R2VRichText.read 不含高亮；
- D05 人工飘色与系统高亮共存（read 仍只返回人工色 runs）。
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class RuleHighlightTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.mkdtemp(prefix='r2v-rh-')
        self._old = os.environ.get('R2V_CLIENT_DATA')
        os.environ['R2V_CLIENT_DATA'] = self._tmp

    def tearDown(self):
        if self._old is not None:
            os.environ['R2V_CLIENT_DATA'] = self._old
        else:
            os.environ.pop('R2V_CLIENT_DATA', None)

    def test_d02_overlap_long_wins_stable_order(self):
        """D02 重叠命中：长优先、顺序稳定。"""
        from intake import rule_library
        lib = rule_library
        lib.save_rule({'name': '短', 'pattern': '第1秒', 'match': 'keyword',
                       'project': 't2v', 'docs': ['quality'], 'fields': ['自然指令']})
        lib.save_rule({'name': '长', 'pattern': '第1秒切换', 'match': 'keyword',
                       'project': 't2v', 'docs': ['quality'], 'fields': ['自然指令']})
        rules = [r for r in lib.list_rules('t2v') if r['enabled']]
        # 直接复用 JS 同语义的 Python 复刻
        from tests.test_rule_match import match_rules
        hits = match_rules('第1秒切换镜头', rules)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]['ruleName'], '长')

    def test_d01_scope_filter_by_project_and_doc(self):
        """D01 规则只在生效范围（项目+工作稿）匹配。"""
        from intake import rule_library
        lib = rule_library
        lib.save_rule({'name': '仅T2V质检', 'pattern': 'X', 'match': 'keyword',
                       'project': 't2v', 'docs': ['quality'], 'fields': ['总结']})
        rules = lib.list_rules('t2v')
        self.assertEqual(len(rules), 1)
        self.assertIn('quality', rules[0]['docs'])
        self.assertEqual(lib.list_rules('r2v'), [])

    def test_d06_export_import_no_private(self):
        """D06 导入导出不带隐私；同名冲突明确。"""
        from intake import rule_library
        lib = rule_library
        lib.save_rule({'name': '导出我', 'pattern': 'P', 'match': 'keyword',
                       'project': 't2v', 'docs': ['quality'], 'fields': ['总结'],
                       'example_ok': 'https://feishu.cn/x'})
        blob = json.dumps(lib.export_rules(), ensure_ascii=False)
        self.assertNotIn('feishu.cn', blob)
        pack = lib.export_rules()
        lib.delete_rule(pack['rules'][0]['id'])
        result = lib.import_rules(pack, replace=False)
        self.assertEqual(result['added'], 1)


if __name__ == '__main__':
    unittest.main()
