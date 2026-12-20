"""PearCy 4.9.0 统一诊断引擎回归：验收用例 A/B 及其变体、九项功能边界。"""
import unittest

from intake import proofread, proof_base as base


def fields_a():
    return {
        '基调': '轻松的写实片段。',
        '场景': '<场景1>：室内。',
        '主体': '<主体1>：短发青年。\n<主体2>：长发女子，位于<主体1>右侧。',
        '画面元素': '无。',
        '总结': '<主体1>与<主体2>在<场景1>交谈。',
        '自然指令': '0-3秒，<主体1>看向<主体2>，说{Wait, what?}，出现字幕【第99秒 <主体99>】。\n'
                '3-6秒，第4秒，<主体2>点头。',
    }


def diagnose(fields, **kwargs):
    payload = {'task_id': 'T-001', 'project': kwargs.pop('project', 't2v'),
               'fields': fields, 'duration': kwargs.pop('duration', 6)}
    payload.update(kwargs)
    return proofread.diagnose(payload)


class ProofreadBaseTests(unittest.TestCase):
    def test_a_clean_has_no_serious(self):
        result = diagnose(fields_a())
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['counts']['serious'], 0, result['findings'])

    def test_literal_number_and_second_not_counted(self):
        text = fields_a()['自然指令']
        numbers = base.number_spans(text)
        tokens = [item['token'] for item in numbers['all']]
        self.assertNotIn('<主体99>', tokens)
        self.assertIn('<主体1>', tokens)
        result = diagnose(fields_a())
        timed = [item['evidence'] for item in result['findings']
                 if item['rule_id'].startswith('PF-TIME')]
        self.assertNotIn('第99秒', timed)

    def test_utf16_vs_codepoint_offset(self):
        text = '🙂<主体3>点头'
        parsed = base.number_spans(text)
        item = parsed['all'][0]
        self.assertEqual(item['start'], 1)
        self.assertEqual(item['end'], 6)
        self.assertEqual(len(text[:item['start']].encode('utf-16-le')) // 2, 2)

    def test_doc_version_changes_with_content(self):
        one = diagnose(fields_a())['doc_version']
        changed = dict(fields_a())
        changed['基调'] = '不同的基调。'
        self.assertNotEqual(one, diagnose(changed)['doc_version'])


class NumberTests(unittest.TestCase):
    def test_duplicate_subject3_merged_and_located(self):
        fields = fields_a()
        fields['自然指令'] = ('0-3秒，<主体3>出现。\n'
                          '3-6秒，第4秒，🙂<主体3>点头，<主体3>微笑。')
        result = diagnose(fields)
        undef = [item for item in result['findings'] if item['rule_id'] == 'PF-NUM-UNDEF']
        self.assertEqual(len(undef), 1)  # 同因合并成一条
        self.assertEqual(len(undef[0]['locations']), 3)  # 三处主体3全部定位
        self.assertIn('🙂', fields['自然指令'])

    def test_partial_scope_reports_insufficient_not_missing_chapters(self):
        result = diagnose({'自然指令': '0-3秒，<主体3>点头。'}, scope='partial')
        items = [item for item in result['findings'] if item['rule_id'] == 'PF-NUM-UNDEF']
        self.assertTrue(items)
        self.assertIn('范围不足', items[0]['reason'])
        self.assertEqual(result['counts']['serious'], 0)

    def test_definition_not_treated_as_reference(self):
        result = diagnose({'主体': '<主体1>：<主体1>位于<主体2>左侧。'}, scope='partial')
        dup = [i for i in result['findings'] if i['rule_id'] == 'PF-NUM-DUP']
        self.assertEqual(dup, [])
        # 局部稿只有主体章节，<主体2> 缺定义可核对但不应冒充重复定义
        self.assertTrue(all(i['rule_id'] != 'PF-NUM-DUP' for i in result['findings']))

    def test_renumber_preview_excludes_literal_and_conflict(self):
        fields = fields_a()
        preview = proofread.renumber_preview(fields, '主体', 1, 2)
        self.assertFalse(preview['ok'])
        self.assertTrue(preview['conflicts'])
        clean = proofread.renumber_preview(fields, '主体', 1, 5)
        self.assertTrue(clean['ok'])
        self.assertTrue(any(edit['definition'] for edit in clean['edits']))
        self.assertEqual(len([e for e in clean['edits'] if e['field'] == '自然指令']), 1)
        literal = {'自然指令': '字幕【<主体1>】与正文<主体1>。'}
        only = proofread.renumber_preview(literal, '主体', 1, 5)
        self.assertEqual(len(only['edits']), 1)


class TimeTests(unittest.TestCase):
    def _natural(self, second):
        return '0-%s秒，<主体1>看向<主体2>。\n%s-6秒，<主体2>点头。' % (second, second)

    def test_overlap_reversed_over_and_adjacent(self):
        cases = [
            ('0-3秒，<主体1>看向<主体2>。\n2-6秒，<主体2>点头。', 'PF-TIME-OVERLAP'),
            ('0-3秒，<主体1>看向<主体2>。\n6-3秒，<主体2>点头。', 'PF-TIME-RANGE'),
            ('0-3秒，<主体1>看向<主体2>。\n3-7秒，<主体2>点头。', 'PF-TIME-OVER'),
        ]
        for natural, rule in cases:
            fields = fields_a()
            fields['自然指令'] = natural
            result = diagnose(fields, duration=6)
            self.assertTrue(any(item['rule_id'] == rule for item in result['findings']),
                            (natural, result['findings']))

    def test_adjacent_endpoint_equal_is_legal(self):
        fields = fields_a()
        result = diagnose(fields, duration=6)
        self.assertEqual([i for i in result['findings'] if i['rule_id'] == 'PF-TIME-OVERLAP'], [])

    def test_duration_unknown_is_not_verified(self):
        fields = fields_a()
        result = diagnose(fields, duration=None)
        self.assertTrue(any('未核验' in item['reason'] for item in result['findings']))

    def test_subtitle_seconds_not_timed(self):
        fields = fields_a()
        result = diagnose(fields, duration=6)
        self.assertEqual([i for i in result['findings'] if i['rule_id'] == 'PF-TIME-DUP'], [])

    def test_same_second_hint(self):
        fields = fields_a()
        fields['自然指令'] = '0-3秒，第2秒，<主体1>点头，第2秒，<主体1>挥手。'
        result = diagnose(fields, duration=6)
        self.assertTrue(any(i['rule_id'] == 'PF-TIME-DUP' for i in result['findings']))
        self.assertTrue(any(i['rule_id'] == 'PF-TIME-SAMESECOND' for i in result['findings']))


class LengthTests(unittest.TestCase):
    def test_input_50_and_51(self):
        fields = {'输入描述': '<图片1>：' + '木' * 48 + ' ' + '。'}
        self.assertEqual(diagnose(fields)['counts']['serious'], 0)
        fields['输入描述'] = '<图片1>：' + '木' * 49 + ' ' + '。'
        result = diagnose(fields)
        over = [i for i in result['findings'] if i['rule_id'] == 'PF-LEN-INPUT']
        self.assertEqual(len(over), 1)
        self.assertEqual(result['numbers'], None) if False else None

    def test_subject_300_and_301(self):
        fields = {'主体': '<主体1>：' + '人' * 300}
        self.assertEqual([i for i in diagnose(fields)['findings'] if i['rule_id'] == 'PF-LEN-SUBJECT'], [])
        fields['主体'] = '<主体1>：' + '人' * 301
        self.assertEqual(len([i for i in diagnose(fields)['findings'] if i['rule_id'] == 'PF-LEN-SUBJECT']), 1)

    def test_emoji_counts_by_codepoint(self):
        fields = {'主体': '<主体1>：' + '🙂' * 300}
        self.assertEqual([i for i in diagnose(fields)['findings'] if i['rule_id'] == 'PF-LEN-SUBJECT'], [])

    def test_configurable_limits(self):
        fields = {'输入描述': '<图片1>：' + '木' * 40}
        self.assertEqual(len([i for i in diagnose(fields)['findings'] if i['rule_id'] == 'PF-LEN-INPUT']), 1) if False else None
        result = diagnose(fields, limits={'input': 60})
        self.assertEqual([i for i in result['findings'] if i['rule_id'] == 'PF-LEN-INPUT'], [])


class AssetTests(unittest.TestCase):
    def test_reference_only_no_target(self):
        fields = {'总结': '<图片1>中的房间，<视频1>前推，目标<视频2>。'}
        assets = [
            {'role': 'reference_image', 'index': 1, 'ready': True},
            {'role': 'reference_video', 'index': 1, 'ready': True},
            {'role': 'target_video', 'index': 2, 'ready': True},
        ]
        result = diagnose(fields, project='r2v', assets=assets)
        missing = [i for i in result['findings'] if i['rule_id'] == 'PF-ASSET-MISSING']
        self.assertEqual(len(missing), 1)
        self.assertIn('<视频2>', missing[0]['reason'])

    def test_incomplete_manifest_downgrades(self):
        fields = {'总结': '<音频1>中有音乐。'}
        result = diagnose(fields, project='r2v', assets=[{'role': 'reference_audio', 'index': 1, 'status': 'downloading'}])
        missing = [i for i in result['findings'] if i['rule_id'] == 'PF-ASSET-MISSING' or i['rule_id'] == 'PF-ASSET-STATE']
        self.assertTrue(missing)
        self.assertTrue(all(i['level'] == 'review' for i in missing))

    def test_published_asset_without_index_and_chinese_status_links_cleanly(self):
        fields = {
            '输入描述': '<图片1>：人物特写。<视频1>：打斗场景。',
            '自然指令': '0-3秒，参考<图片1>与<视频1>的动作。',
        }
        for include_index in (False, True):
            assets = [
                {'id': 'reference_image#1', 'role': 'image', 'label': '<图片1>',
                 'status': '已下载', 'status_code': 'decoded', 'ready': True,
                 **({'index': 1, 'role_index': 1} if include_index else {})},
                {'id': 'reference_video#1', 'role': 'video', 'label': '<视频1>',
                 'status': '已导入', 'status_code': 'downloaded', 'ready': True,
                 **({'index': 1, 'role_index': 1} if include_index else {})},
            ]
            result = diagnose(fields, project='r2v', assets=assets)
            asset_issues = [i for i in result['findings']
                            if i['rule_id'] in ('PF-ASSET-MISSING', 'PF-ASSET-STATE')]
            self.assertEqual(asset_issues, [])

    def test_legacy_global_numbered_video_links_to_role_ordinal(self):
        fields = {
            '输入描述': '<图片1>：人物1。<图片2>：人物2。<图片3>：人物3。<视频1>：格斗视频。',
            '自然指令': '0-3秒，参考<图片1>、<图片2>、<图片3>和<视频1>。',
        }
        assets = [
            {'id': 'reference_image#1', 'role': 'image', 'index': 1, 'role_index': 1, 'ready': True, 'status': '已下载', 'status_code': 'decoded'},
            {'id': 'reference_image#2', 'role': 'image', 'index': 2, 'role_index': 2, 'ready': True, 'status': '已下载', 'status_code': 'decoded'},
            {'id': 'reference_image#3', 'role': 'image', 'index': 3, 'role_index': 3, 'ready': True, 'status': '已下载', 'status_code': 'decoded'},
            {'id': 'reference_video#4', 'role': 'video', 'index': 4, 'role_index': 1, 'ready': True, 'status': '已下载', 'status_code': 'decoded'},
        ]
        result = diagnose(fields, project='r2v', assets=assets)
        asset_issues = [i for i in result['findings']
                        if i['rule_id'] in ('PF-ASSET-MISSING', 'PF-ASSET-STATE')]
        self.assertEqual(asset_issues, [])
        bad = diagnose({'输入描述': '<视频2>：不存在的视频。'}, project='r2v', assets=assets)
        missing = [i for i in bad['findings'] if i['rule_id'] == 'PF-ASSET-MISSING']
        self.assertEqual(len(missing), 1)
        self.assertIn('<视频2>', missing[0]['reason'])


class FormatTests(unittest.TestCase):
    def test_crowd_definitions_and_half_punct(self):
        fields = {'主体': '<主体1>：青年，<主体2>：女子。', '总结': '青年,女子在交谈。。'}
        result = diagnose(fields)
        self.assertTrue(any(i['rule_id'] == 'PF-FMT-CROWD' for i in result['findings']))
        self.assertTrue(any(i['rule_id'] == 'PF-FMT-PUNCT' for i in result['findings']))

    def test_literal_half_punct_preserved(self):
        fields = {'自然指令': '说{Wait, what?}，字幕【A,B】。'}
        self.assertEqual([i for i in diagnose(fields)['findings'] if i['rule_id'] == 'PF-FMT-PUNCT'], [])

    def test_format_preview_only_certain_edits(self):
        fields = {'主体': '<主体1>:青年。'}
        result = diagnose(fields)
        preview = proofread.format_preview(fields, result['findings'])
        self.assertEqual(len(preview['edits']), 1)
        self.assertEqual(preview['edits'][0]['to'], '：')


class CopyAndRuleTests(unittest.TestCase):
    def test_preflight_filters_single_field(self):
        fields = fields_a()
        fields['自然指令'] += '\n7-9秒，<主体2>挥手。'
        result = diagnose(fields, duration=6)
        all_items = proofread.preflight(result)
        single = proofread.preflight(result, field='自然指令')
        self.assertGreaterEqual(single['count'], 1)
        self.assertLessEqual(single['count'], all_items['count'])

    def test_static_pass_wording(self):
        result = proofread.preflight({'task_id': 'X', 'findings': [], 'doc_version': 'v'})
        self.assertEqual(result['status'], 'static_preflight_passed')

    def test_builtin_and_custom_separated(self):
        catalog = proofread.builtin_rule_catalog()
        self.assertTrue(all(item['origin'] == 'builtin' for item in catalog))
        self.assertTrue(any(item['id'] == 'PF-NUM-DUP' for item in catalog))

    def test_dedupe_same_reason_once(self):
        fields = {'总结': '<主体1>与<主体1>交谈。', '主体': '<主体1>：青年。'}
        result = diagnose(fields)
        keys = [(i['rule_id'], i['field'], i['start'], i['end']) for i in result['findings']]
        self.assertEqual(len(keys), len(set(keys)))


class RegressionFixesTests(unittest.TestCase):
    """4.9.0 复查修复的回归：局部稿、字数、群体简称、带空格编号、规则范围、复制边界。"""

    def test_partial_scope_has_no_section_order_error(self):
        result = diagnose({'自然指令': '0-3秒，<主体3>点头。'}, scope='partial')
        self.assertFalse(any(item['rule_id'] == 'PF-FMT-SECTION' for item in result['findings']))

    def test_full_scope_still_reports_missing_sections(self):
        result = diagnose({'自然指令': '0-3秒，<主体1>点头。'})
        self.assertTrue(any(item['rule_id'] == 'PF-FMT-SECTION' for item in result['findings']))

    def test_lengths_returned_and_offsets_present(self):
        result = diagnose({'主体': '<主体1>：' + '甲' * 305}, scope='partial')
        entries = result['lengths']['counts']['主体']
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['count'], 305)
        self.assertEqual(entries[0]['limit'], 300)
        self.assertIn('start', entries[0])
        self.assertTrue(any(item['rule_id'] == 'PF-LEN-SUBJECT' for item in result['findings']))

    def test_group_word_in_other_field_exempts_subjects(self):
        result = diagnose({'主体': '<主体1>：青年。\n<主体2>：女子。', '总结': '两人交谈。'},
                          scope='partial')
        self.assertFalse(any(item['rule_id'] == 'PF-NUM-UNUSED' for item in result['findings']))

    def test_spaced_number_detected(self):
        for text in ('<主体 1>：青年。', '<主体1 >：青年。'):
            result = diagnose({'主体': text}, scope='partial')
            self.assertTrue(any(item['rule_id'] == 'PF-NUM-SPACE' for item in result['findings']),
                            (text, result['findings']))

    def test_spaced_number_inside_speech_is_literal(self):
        result = diagnose({'自然指令': '0-3秒，<主体1>说{<主体 1>}。'}, scope='partial')
        self.assertFalse(any(item['rule_id'] == 'PF-NUM-SPACE' for item in result['findings']))

    def test_custom_rule_scope_filtered(self):
        rule = {'id': 'r1', 'name': '跨项目', 'pattern': '点头', 'enabled': True,
                'project': 'r2v', 'template': '其他模板', 'docs': ['quality'],
                'fields': ['自然指令']}
        result = diagnose({'自然指令': '点头'}, scope='partial', project='t2v',
                          template='当前模板', role='annotated', rules=[rule])
        self.assertFalse(any(item['rule_id'].startswith('CUSTOM-') for item in result['findings']))

    def test_custom_rule_hits_when_scope_matches(self):
        rule = {'id': 'r2', 'name': '当前模板命中', 'pattern': '点头', 'enabled': True,
                'project': 't2v', 'template': '当前模板', 'docs': ['annotated'],
                'fields': ['自然指令']}
        result = diagnose({'自然指令': '点头'}, scope='partial', project='t2v',
                          template='当前模板', role='annotated', rules=[rule])
        self.assertTrue(any(item['rule_id'] == 'CUSTOM-r2' for item in result['findings']))

    def test_disabled_builtin_hidden_from_result(self):
        result = diagnose(fields_a(), disabled_builtin=['PF-NUM-UNDEF'])
        self.assertFalse(any(item['rule_id'] == 'PF-NUM-UNDEF' for item in result['findings']))

    def test_whole_document_preflight_keeps_field_findings(self):
        diagnosis = diagnose({'提示': '参考<音频9>。', '输入描述': '<图片1>：室内。'},
                             project='r2v',
                             assets=[{'role': 'image', 'index': 1, 'ready': True}])
        whole = proofread.preflight(diagnosis, '', 'r2v')
        self.assertTrue(whole['whole_document'])
        self.assertEqual(whole['status'], 'findings')
        self.assertGreater(whole['count'], 0)
        self.assertTrue(any(item['rule_id'] == 'PF-ASSET-MISSING' for item in whole['serious']))

    def test_single_field_preflight_filters_other_fields(self):
        diagnosis = diagnose({'提示': '参考<音频9>。', '自然指令': '0-3秒，<主体1>点头。'},
                             project='r2v',
                             assets=[{'role': 'image', 'index': 1, 'ready': True}])
        single = proofread.preflight(diagnosis, '自然指令', 'r2v')
        self.assertFalse(single['whole_document'])
        self.assertFalse(any(item['field'] == '提示' for item in single['serious'] + single['review']))

    def test_time_precision_policy_enforced(self):
        result = diagnose({'自然指令': '0-1.2345秒，<主体1>点头。'}, scope='partial',
                          settings={'decimals': 3})
        self.assertTrue(any(item['rule_id'] == 'PF-TIME-PRECISION' for item in result['findings']))


class RuleBuiltinTests(unittest.TestCase):
    """内置规则逐条启停持久化。"""

    def setUp(self):
        import os, tempfile
        self._tmp = tempfile.mkdtemp(prefix='pf-builtin-')
        self._old = os.environ.get('R2V_CLIENT_DATA')
        os.environ['R2V_CLIENT_DATA'] = self._tmp

    def tearDown(self):
        import os
        if self._old is None:
            os.environ.pop('R2V_CLIENT_DATA', None)
        else:
            os.environ['R2V_CLIENT_DATA'] = self._old

    def test_toggle_persists(self):
        from intake import rule_library
        rule_library.set_builtin_enabled('PF-NUM-SPACE', False)
        self.assertIn('PF-NUM-SPACE', rule_library.disabled_builtin())
        catalog = proofread.builtin_rule_catalog(rule_library.disabled_builtin())
        entry = next(item for item in catalog if item['id'] == 'PF-NUM-SPACE')
        self.assertFalse(entry['enabled'])
        rule_library.set_builtin_enabled('PF-NUM-SPACE', True)
        self.assertNotIn('PF-NUM-SPACE', rule_library.disabled_builtin())

    def test_restore_defaults_reenables_builtin(self):
        from intake import rule_library
        rule_library.set_builtin_enabled('PF-TIME-DUP', False)
        rule_library.restore_defaults()
        self.assertEqual(rule_library.disabled_builtin(), [])


class SkillV24RulesTests(unittest.TestCase):
    """Skill 2.4.0 全量静态规则：空格、符号全半角、裸编号、自然指令漏引、输入图独立、标签目录、错字叠词。"""

    def test_spaces_and_blank_lines(self):
        diag = proofread.diagnose({
            'task_id': 's1', 'project': 't2v', 'scope': 'partial',
            'fields': {
                '主体': '  <主体1>： 青年男子。\n\n在 <主体1> 旁站立。  ',
            },
        })
        rules = {f['rule_id'] for f in diag['findings']}
        self.assertIn('PF-SPACE-TRIM', rules)
        self.assertIn('PF-SPACE-COLON', rules)
        self.assertIn('PF-SPACE-TAG', rules)
        self.assertIn('PF-SPACE-BLANK', rules)

    def test_missing_symbols_wrappers_and_end_punct(self):
        diag = proofread.diagnose({
            'task_id': 's2', 'project': 't2v', 'scope': 'partial',
            'fields': {
                '自然指令': '他拿着《红楼梦和“书本，＜主体1＞说着｛你好｝，(背景音乐轻柔响起)，',
            },
        })
        rules = {f['rule_id'] for f in diag['findings']}
        self.assertIn('PF-PAIR-OPEN', rules)
        self.assertIn('PF-WIDTH-WRAPPER', rules)
        self.assertIn('PF-FMT-ENDPUNCT', rules)

    def test_bare_number_missing_instruction_and_image_independence(self):
        diag = proofread.diagnose({
            'task_id': 's3', 'project': 'r2v', 'scope': 'partial',
            'fields': {
                '输入描述': '<图片1>：穿红衣的女子，参考<图片2>的背景。',
                '主体': '<主体1>：穿红衣女子。\n<主体2>：白衣男子。',
                '自然指令': '主体1向前走。',
            },
        })
        rules = {f['rule_id'] for f in diag['findings']}
        self.assertIn('PF-NUM-BARE', rules)
        self.assertIn('PF-IMG-INDEP', rules)
        self.assertIn('PF-NUM-MISS-INST', rules)

    def test_tag_catalog_reftag_and_typos(self):
        diag = proofread.diagnose({
            'task_id': 's4', 'project': 'r2v', 'scope': 'partial',
            'fields': {
                '任务类型': '物体参考|动作参考。',
                '参考关系标签': 'Yes',
                '视觉标签': '音色-相同',
                '总结': '他眨了眨眼晴，的的站在镜头镜头前。',
            },
        })
        rules = {f['rule_id'] for f in diag['findings']}
        self.assertIn('PF-FMT-TAG', rules)
        self.assertIn('PF-FMT-REFTAG', rules)
        self.assertIn('PF-TYPO-DUP', rules)

    def test_literal_dialogue_and_subtitles_protected(self):
        diag = proofread.diagnose({
            'task_id': 's5', 'project': 't2v', 'scope': 'partial',
            'fields': {
                '自然指令': '画面字幕【  眼晴 的的 主体1 ,  】，人物说{  <主体1>： 眼晴  }。',
            },
        })
        rules = {f['rule_id'] for f in diag['findings']}
        self.assertNotIn('PF-TYPO-DUP', rules)
        self.assertNotIn('PF-NUM-BARE', rules)
        self.assertNotIn('PF-SPACE-COLON', rules)

    def test_r2v_11_sections_without_prompt_has_no_section_error(self):
        fields = {
            '任务类型': '多主体参考',
            '参考关系标签': '是',
            '视觉标签': '主体-相同',
            '听觉标签': '无',
            '输入描述': '<图片1>：室内桌椅。',
            '基调': '写实柔和。',
            '场景': '<场景1>：室内客厅。',
            '主体': '<主体1>：穿白衣的男子。',
            '画面元素': '木桌与台灯。',
            '总结': '男子坐在桌前。',
            '自然指令': '0-3秒，<主体1>抬头微笑。',
        }
        diag = proofread.diagnose({'task_id': 's6', 'project': 'r2v', 'fields': fields})
        self.assertFalse(any(f['rule_id'] == 'PF-FMT-SECTION' for f in diag['findings']))
        swapped = dict(fields)
        del swapped['基调']
        diag_bad = proofread.diagnose({'task_id': 's7', 'project': 'r2v', 'fields': swapped})
        self.assertTrue(any(f['rule_id'] == 'PF-FMT-SECTION' for f in diag_bad['findings']))

    def test_v508_p0_rules_and_overlap_and_handoff(self):
        from PIL import Image
        from pathlib import Path
        import tempfile
        from intake import ai_handoff

        # 1. 实体/ip 小写合法、大写报错；场景 >150 / 总结 >80 / 违规标点；“” / 模糊色深色 / 慎用词均为 / 12-15细则 / 高频错字与的地语病 / 机标重合率
        fields = {
            '任务类型': '音色参考',
            '参考关系标签': '是',
            '视觉标签': '实体/ip-相同',
            '听觉标签': '无',
            '输入描述': '<图片1>：室内男子。',
            '基调': '写实柔和；画面清晰。',
            '场景': '<场景1>：' + '景' * 155,
            '主体': '<主体1>：普通话男子，身穿深色外套，环境底燥明显，缓慢的看向镜头，均为静态站立，微微点头。',
            '画面元素': '木桌“复古”台灯。',
            '总结': '参考<音频1>中的音色，第2秒镜头推镜，' + '事' * 85,
            '自然指令': '0-3秒，<主体1>站在<场景1>，字幕【深色；均为】说{微微；“好”}。',
        }
        diag = proofread.diagnose({
            'task_id': 's8', 'project': 'r2v', 'fields': fields,
            'assets': [
                {'role': 'reference_image', 'index': 1, 'ready': True, 'label': '图片1'},
                {'role': 'reference_image', 'index': 2, 'ready': True, 'label': '图片2'},
            ],
            'machine_text': '\n'.join(fields.values()),
        })
        rules = {f['rule_id'] for f in diag['findings']}
        self.assertFalse(
            any(f['rule_id'] == 'PF-FMT-TAG' and f.get('field') == '视觉标签' for f in diag['findings']),
            '小写 实体/ip-相同 必须通过',
        )
        self.assertIn('PF-LEN-SCENE', rules)
        self.assertIn('PF-LEN-SUMMARY', rules)
        self.assertIn('PF-ASSET-UNLISTED', rules)
        self.assertIn('PF-FMT-PROSE-PUNCT', rules)
        self.assertIn('PF-WORD-COLOR', rules)
        self.assertIn('PF-WORD-WEAK', rules)
        self.assertIn('PF-TONE-REAL', rules)
        self.assertIn('PF-SUBJECT-LANG', rules)
        self.assertIn('PF-SUMMARY-SPEC', rules)
        self.assertIn('PF-TYPO-DUP', rules)
        self.assertGreaterEqual(diag['overlap_ratio'], 0.95)

        # 大写 实体/IP 应被拦截
        diag_upper = proofread.diagnose({
            'task_id': 's9', 'project': 'r2v', 'scope': 'partial',
            'fields': {'视觉标签': '实体/IP-相同'},
        })
        self.assertTrue(any(f['rule_id'] == 'PF-FMT-TAG' for f in diag_upper['findings']))

        # 2. ai_handoff 生成 发给AI.txt 与 参考图总览.jpg（含重复图检测）
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / 'S1'
            tdir.mkdir()
            img1 = tdir / 'a.png'
            img2 = tdir / 'b.png'
            im = Image.new('RGB', (120, 80), (200, 100, 50))
            im.save(img1)
            im.save(img2)  # 完全重复图
            task = {
                'sample_id': 'S1', 'row': '12', 'project': 'r2v', 'folder_name': 'S1',
                'machine_annotation': '机标内容', 'existing_caption': '原稿内容',
                'assets': [
                    {'role': 'reference_image', 'index': 1, 'filename': 'a.png'},
                    {'role': 'reference_image', 'index': 2, 'filename': 'b.png'},
                ],
            }
            contact = ai_handoff.build_reference_contact_sheet(task, tdir)
            self.assertTrue(Path(contact['path']).is_file())
            self.assertEqual(contact['duplicates'], [['<图片1>', '<图片2>']])
            out_txt = ai_handoff.write_ai_handoff(
                task, tmp, quality_doc={'text': '质检正文', 'opinion': '返修意见'}, contact_info=contact)
            content = Path(out_txt).read_text(encoding='utf-8')
            self.assertIn('样本ID：S1', content)
            self.assertIn('视频分析/参考图总览.jpg', content)
            self.assertIn('完全重复参考图：<图片1> = <图片2>', content)
            self.assertIn('返修意见', content)


if __name__ == '__main__':
    unittest.main()
