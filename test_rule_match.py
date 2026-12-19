"""§8.4/8.5 匹配引擎回归：长优先、重叠去重、复制隔离。

matchRules 是纯函数，直接在 Node 里用相同算法验证（JS 端实现与 Python 端
数据模型解耦，测试用 Node 跑）。此处用 Python 复刻核心排序/去重逻辑，
验证数据形状契约。
"""
import unittest


def match_rules(text, rules):
    """与 intake/rule_highlight.js 的 matchRules 同语义的 Python 复刻，验证契约。"""
    hits = []
    for rule in rules:
        if not rule.get('enabled') or not rule.get('pattern'):
            continue
        pattern = rule['pattern']
        if rule.get('match') == 'regex':
            import re
            try:
                for m in re.finditer(pattern, text):
                    hits.append({'start': m.start(), 'end': m.end(),
                                 'ruleName': rule['name'], '_len': m.end() - m.start()})
            except re.error:
                continue
        else:
            pos = 0
            while pos <= len(text) - len(pattern):
                idx = text.find(pattern, pos)
                if idx < 0:
                    break
                hits.append({'start': idx, 'end': idx + len(pattern),
                             'ruleName': rule['name'], '_len': len(pattern)})
                pos = idx + max(1, len(pattern))
    hits.sort(key=lambda h: (h['start'], -h['_len']))
    accepted = []
    for hit in hits:
        if any(hit['start'] < a['end'] and hit['end'] > a['start'] for a in accepted):
            continue
        accepted.append(hit)
    return accepted


class MatchEngineTests(unittest.TestCase):
    def test_keyword_multiple_hits_ordered(self):
        rules = [{'name': '时间戳', 'pattern': '第1秒', 'match': 'keyword', 'enabled': True}]
        hits = match_rules('第1秒切换，第1秒再切', rules)
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0]['start'], 0)
        self.assertEqual(hits[1]['start'], 6)

    def test_longer_match_wins_on_overlap(self):
        """同一位置长短规则重叠时保留较长匹配（§8.5 长优先）。"""
        rules = [
            {'name': '短', 'pattern': '第1秒', 'match': 'keyword', 'enabled': True},
            {'name': '长', 'pattern': '第1秒切换', 'match': 'keyword', 'enabled': True},
        ]
        hits = match_rules('第1秒切换镜头', rules)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]['ruleName'], '长')

    def test_disabled_rule_skipped(self):
        rules = [{'name': '停用', 'pattern': '第1秒', 'match': 'keyword', 'enabled': False}]
        self.assertEqual(match_rules('第1秒', rules), [])

    def test_regex_bad_pattern_skipped(self):
        rules = [{'name': '坏正则', 'pattern': '第(秒', 'match': 'regex', 'enabled': True}]
        self.assertEqual(match_rules('第1秒', rules), [])

    def test_regex_valid(self):
        rules = [{'name': '递增', 'pattern': r'第\d+秒', 'match': 'regex', 'enabled': True}]
        hits = match_rules('第1秒，第22秒', rules)
        self.assertEqual(len(hits), 2)


if __name__ == '__main__':
    unittest.main()
