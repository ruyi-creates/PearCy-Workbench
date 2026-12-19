"""块级回填回归测试（规格 §11.3）。"""
import csv
import io
import unittest
from pathlib import Path

from intake import r2v_core, r2v_refill

FALLBACK = Path(__file__).parent / 'fixtures/mu52b07748类似类似运镜145w.txt'


def sample():
    if FALLBACK.exists():
        return FALLBACK.read_text(encoding='utf-8-sig')
    return ('ID\t类型\t数\t图\t视\t目标\t机标\t标注\n'
            'abc\t类似\t1/1/0\thttps://x.test/a_reference_image_01.png\t'
            'https://x.test/a_reference_video_01.mp4\t'
            'https://x.test/a_target_video_01.mp4\t'
            '## 任务类型\n类似\n## 输入描述\n机标正文足够长用于测试\t'
            '## 任务类型\n类似\n## 输入描述\n标注正文足够长用于测试\n')


def state():
    return {
        'raw_text': sample(),
        'references': {'reference_image': [], 'reference_audio': [], 'reference_video': []},
        'targets': [],
        'manuscripts': {'machine': None, 'annotated': None},
        'confirmed': set(),
        'rules': {},
    }


class RefillTests(unittest.TestCase):
    def test_wrong_rule_then_correct_recovers_without_delete(self):
        s = state()
        bad = {'reference_image': ['reference_video']}
        r1 = r2v_refill.apply_rules(s, sample(), tokens=bad, blocks=['references'])
        self.assertTrue(r1['ok'])
        good = r2v_refill.apply_rules(s, sample(), blocks=['references'])
        self.assertTrue(good['ok'])
        self.assertEqual(len(s['references']['reference_image']), 1)

    def test_reference_refill_does_not_touch_targets_or_manuscripts(self):
        s = state()
        r2v_refill.apply_rules(s, sample(), blocks=['references'])
        self.assertEqual(s['targets'], [])
        self.assertIsNone(s['manuscripts']['machine'])
        r2v_refill.apply_rules(s, sample(), blocks=['targets', 'manuscripts'])
        refs_before = [list(s['references'][k]) for k in s['references']]
        r2v_refill.apply_rules(s, sample(), blocks=['references'])
        refs_after = [list(s['references'][k]) for k in s['references']]
        self.assertEqual(refs_before, refs_after)

    def test_only_empty_does_not_overwrite_correct_results(self):
        s = state()
        r2v_refill.apply_rules(s, sample(), blocks=['targets'])
        original = list(s['targets'])
        s['targets'][0]['url'] = 'https://manual.test/edited.mp4'
        r2v_refill.apply_rules(s, sample(), blocks=['targets'], only_empty=True)
        self.assertEqual(s['targets'][0]['url'], 'https://manual.test/edited.mp4')

    def test_confirmed_value_is_protected(self):
        s = state()
        r2v_refill.apply_rules(s, sample(), blocks=['targets'])
        s['targets'][0]['url'] = 'https://manual.test/confirmed.mp4'
        r2v_refill.apply_rules(s, sample(), blocks=['targets'],
                               protected={'targets[0]'})
        self.assertEqual(s['targets'][0]['url'], 'https://manual.test/confirmed.mp4')

    def test_invalid_rule_keeps_last_valid_state(self):
        s = state()
        r2v_refill.apply_rules(s, sample(), blocks=['targets'])
        before = list(s['targets'])
        # 传入会抛错的 tokens（非 dict）触发失败分支
        result = r2v_refill.apply_rules(s, sample(), blocks=['targets'], tokens='bad')
        self.assertFalse(result['ok'])
        self.assertEqual(s['targets'], before)
        self.assertTrue(s['refill_errors'])

    def test_after_preview_reflects_protected_actual_state(self):
        s = state()
        r2v_refill.apply_rules(s, sample(), blocks=['targets'])
        manual = 'https://manual.test/confirmed.mp4'
        s['targets'][0]['url'] = manual
        result = r2v_refill.apply_rules(s, sample(), blocks=['targets'],
                                       protected={'targets[0]'})
        self.assertEqual(result['after']['targets'], [manual])
        self.assertEqual(result['state']['targets'][0]['url'], manual)

    def test_confirmed_state_is_protected_by_default(self):
        s = state()
        r2v_refill.apply_rules(s, sample(), blocks=['targets'])
        s['targets'][0]['url'] = 'https://manual.test/confirmed.mp4'
        s['confirmed'] = {'targets[0]'}
        r2v_refill.apply_rules(s, sample(), blocks=['targets'])
        self.assertEqual(s['targets'][0]['url'], 'https://manual.test/confirmed.mp4')

    def test_fixed_block_anomaly_is_cleared_and_other_block_kept(self):
        s = state()
        s['last_anomalies'] = [
            {'block': 'targets', 'message': '旧目标异常'},
            {'block': 'manuscripts', 'message': '文稿异常'},
        ]
        r2v_refill.apply_rules(s, sample(), blocks=['targets'])
        self.assertEqual([a['block'] for a in s['last_anomalies']], ['manuscripts'])

    def test_new_raw_text_and_last_valid_rule_are_saved(self):
        s = state()
        tokens = {'reference_image': ['reference_image']}
        result = r2v_refill.apply_rules(s, sample(), blocks=['references'], tokens=tokens)
        self.assertEqual(s['raw_text'], sample())
        self.assertEqual(s['last_valid_rules']['role_tokens'], tokens)
        self.assertEqual(result['state']['raw_text'], sample())

    def test_draft_rules_saved_separately(self):
        s = state()
        r2v_refill.save_rule(s, 'reference_image', ['reference_image'])
        self.assertEqual(s['draft_rules']['reference_image'], ['reference_image'])

    def test_state_can_be_serialized_as_draft(self):
        import json
        s = state()
        r2v_refill.apply_rules(s, sample())
        text = json.dumps(s, ensure_ascii=False, default=str)
        self.assertIn('raw_text', text)
        self.assertIn('references', text)


if __name__ == '__main__':
    unittest.main()
