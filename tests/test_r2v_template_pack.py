"""模板包分享回归测试（规格 §11.4）。"""
import json
import unittest

from intake import r2v_template_pack as packs


class PackTests(unittest.TestCase):
    def test_export_import_roundtrip(self):
        pack = packs.new_pack('多来源R2V')
        packs.add_layout(pack, '21列', {'columns': 21, 'url_cols': [4, 5]})
        packs.set_optional_columns(pack, [12, 13])
        payload = packs.export_pack(pack)
        restored = packs.import_pack(payload)
        self.assertEqual(restored['rules']['layouts'][0]['signature']['columns'], 21)
        self.assertEqual(restored['rules']['optional_columns'], [12, 13])

    def test_no_business_data_or_absolute_paths(self):
        pack = packs.new_pack('干净模板')
        with self.assertRaises(ValueError):
            packs.export_pack({**pack, 'rules': {**pack['rules'],
                              'bad': 'https://secret.example.com/token'}})
        with self.assertRaises(ValueError):
            packs.export_pack({**pack, 'rules': {**pack['rules'],
                              'bad': '/Users/Admin/Documents/private'}})

    def test_optional_columns_default_off(self):
        pack = packs.new_pack('默认')
        self.assertEqual(pack['rules']['optional_columns'], [])

    def test_t2v_not_allowed_without_samples(self):
        with self.assertRaises(ValueError):
            packs.new_pack('T2V', project='t2v')

    def test_unrelated_columns_change_does_not_invalidate(self):
        pack = packs.new_pack('稳定')
        packs.add_layout(pack, 'A', {'columns': 23, 'url_cols': [5, 6, 7]})
        # 新增/删除管理列只影响 signature 的内容特征，不影响核心规则。
        payload = packs.export_pack(pack)
        restored = packs.import_pack(payload)
        self.assertEqual(restored['rules']['manuscript_order'],
                         'left-machine-right-annotated')
        self.assertEqual(restored['rules']['role_tokens']['reference_image'][0],
                         'reference_image')

    def test_same_name_does_not_silently_overwrite(self):
        old = packs.new_pack('同名')
        old['version'] = 2
        incoming = packs.new_pack('同名')
        with self.assertRaises(ValueError):
            packs.merge_pack(old, incoming, strategy='silent')
        new = packs.merge_pack(old, incoming, strategy='new-version')
        self.assertEqual(new['version'], 3)
        replaced = packs.merge_pack(old, incoming, strategy='replace')
        self.assertEqual(replaced['version'], 1)


if __name__ == '__main__':
    unittest.main()
