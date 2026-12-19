"""§8 规则库数据模型与导入导出回归（规格 §8.2/8.3/8.6）。

用 R2V_CLIENT_DATA 指向临时目录，保证不污染真实用户数据。
"""
import json
import os
import tempfile
import unittest
from pathlib import Path


class RuleLibraryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix='r2v-rule-test-')
        self._old = os.environ.get('R2V_CLIENT_DATA')
        os.environ['R2V_CLIENT_DATA'] = self._tmp

    def tearDown(self):
        if self._old is not None:
            os.environ['R2V_CLIENT_DATA'] = self._old
        else:
            os.environ.pop('R2V_CLIENT_DATA', None)

    def _lib(self):
        from intake import rule_library
        return rule_library

    def _rule(self, **overrides):
        record = {
            'name': '时间戳必须递增', 'pattern': r'第\d+秒', 'match': 'regex',
            'level': 'warn', 'ink': 'red', 'highlight': 'yellow',
            'project': 't2v', 'docs': ['quality'], 'fields': ['自然指令'],
            'example_ok': '第1秒…第2秒', 'example_bad': '第2秒…第1秒',
        }
        record.update(overrides)
        return record

    def test_save_and_list(self):
        lib = self._lib()
        rule = lib.save_rule(self._rule())
        self.assertTrue(rule['id'])
        self.assertTrue(rule['enabled'])
        self.assertEqual(len(lib.list_rules('t2v')), 1)
        self.assertEqual(lib.list_rules('r2v'), [])

    def test_requires_name_and_pattern(self):
        lib = self._lib()
        with self.assertRaises(ValueError):
            lib.save_rule({'name': '', 'pattern': 'x'})
        with self.assertRaises(ValueError):
            lib.save_rule({'name': '无匹配', 'pattern': ''})

    def test_regex_invalid_rejected(self):
        lib = self._lib()
        with self.assertRaises(ValueError):
            lib.save_rule(self._rule(match='regex', pattern='第(秒'))

    def test_unknown_field_rejected(self):
        lib = self._lib()
        with self.assertRaises(ValueError):
            lib.save_rule(self._rule(fields=['不存在的字段']))

    def test_update_and_delete(self):
        lib = self._lib()
        rule = lib.save_rule(self._rule())
        lib.save_rule(self._rule(name='改名'), rule_id=rule['id'])
        rules = lib.list_rules('t2v')
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]['name'], '改名')
        lib.delete_rule(rule['id'])
        self.assertEqual(lib.list_rules('t2v'), [])
        with self.assertRaises(ValueError):
            lib.delete_rule(rule['id'])

    def test_toggle_and_batch(self):
        lib = self._lib()
        a = lib.save_rule(self._rule(name='A'))
        b = lib.save_rule(self._rule(name='B'))
        lib.set_enabled(a['id'], False)
        self.assertFalse(lib.list_rules('t2v')[0]['enabled'])
        hit = lib.toggle_batch([a['id'], b['id'], 'ghost'], True)
        self.assertEqual(hit, 2)
        self.assertTrue(all(r['enabled'] for r in lib.list_rules('t2v')))

    def test_export_has_no_private_data(self):
        """导出包不含业务 URL、本机绝对路径、人员信息（规格 §8.6/§13.5）。"""
        lib = self._lib()
        lib.save_rule(self._rule(
            name='规则', pattern='x', example_ok='参见 https://feishu.cn/x 和 张三',
            example_bad='/Users/someone/secret'))
        blob = json.dumps(lib.export_rules(), ensure_ascii=False)
        self.assertNotIn('feishu.cn', blob)
        self.assertNotIn('/Users/', blob)
        self.assertNotIn('张三', blob)

    def test_import_replace_vs_version(self):
        lib = self._lib()
        rule = lib.save_rule(self._rule(name='原始'))
        pack = lib.export_rules()
        # 不替换：同名（同 id）新建版本
        lib.delete_rule(rule['id'])
        result = lib.import_rules(pack, replace=False)
        self.assertEqual(result['added'], 1)
        # 替换：覆盖同名
        result = lib.import_rules(pack, replace=True)
        self.assertEqual(result['replaced'], 1)
        self.assertEqual(len(lib.list_rules('t2v')), 1)

    def test_import_bad_format_rejected(self):
        lib = self._lib()
        with self.assertRaises(ValueError):
            lib.import_rules({'format': 'wrong'}, replace=False)


if __name__ == '__main__':
    unittest.main()
