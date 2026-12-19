"""§4.3 / §4.4：T2V 就地修正与块级回填。

每个用例都用独立任务，避免「上一个用例把列占满」污染映射。
"""
import unittest

from intake import t2v_remap as remap
from intake.parser import parse_table_text

SAMPLE = 'tests/samples/t2v_real_paste_header.tsv'


def load_task(index=1):
    """index=1 取质检那条（v1、v2 都有内容），index=0 取只有机标那条。"""
    text = open(SAMPLE, encoding='utf-8').read()
    tasks, _ = parse_table_text(text, '就地修正用例')
    return tasks[index]


def cell_at(task, index):
    """取保留的原始列值（就地修正只保留允许映射的列）。"""
    return task['source_cells'][str(index)]


def swap_pairs(task, field_a, field_b):
    """把两个字段的列互换——这是真实作业里最常见的选反。"""
    f = task['provenance']['fields']
    return {field_a: f[field_b]['column_index'], field_b: f[field_a]['column_index']}


class ProvenanceTests(unittest.TestCase):
    """§3.4 来源坐标留痕。"""

    def test_every_field_records_column_header_raw_and_rule(self):
        task = load_task()
        fields = task['provenance']['fields']
        for name in ('sample_id', 'target', 'v1_style', 'v2_tone', 'quality_opinion'):
            self.assertIn(name, fields)
            item = fields[name]
            self.assertIsInstance(item['column'], int)
            self.assertEqual(item['column'], item['column_index'] + 1, '列号应为 1 基')
            self.assertTrue(item['header'], '%s 必须记录表头原文' % name)
            self.assertEqual(item['rule'], '表头别名精确命中')

    def test_raw_value_matches_source_cells(self):
        task = load_task()
        item = task['provenance']['fields']['v1_style']
        self.assertEqual(item['raw'], cell_at(task, item['column_index']))

    def test_header_bom_is_stripped(self):
        task = load_task()
        header = task['provenance']['fields']['raw_id']['header']
        self.assertNotIn('\ufeff', header)
        self.assertEqual(header, 'raw_id')

    def test_id_provenance_points_at_the_column_that_supplied_the_value(self):
        task = load_task(0)
        item = task['provenance']['fields']['sample_id']
        self.assertEqual(item['raw'], 'SL0001')
        self.assertEqual(item['header'], '数据ID')

    def test_asset_records_its_source_column(self):
        task = load_task()
        target = [a for a in task['assets'] if a['role'] == 'target_video'][0]
        self.assertEqual(target['source_column'], task['provenance']['fields']['target']['column'])
        self.assertEqual(target['source_header'], '视频地址')

    def test_record_keeps_row_number_and_source(self):
        task = load_task()
        record = task['provenance']['record']
        # row_index/row_number 是粘贴里的物理行（0 基 / 1 基，表头被跳过但也占号）；
        # data_index 是本批第几条任务行。三个都留，排查时不会互相打架。
        self.assertEqual(record['row_index'], 2)
        self.assertEqual(record['row_number'], 3)
        self.assertEqual(record['data_index'], 1)
        self.assertEqual(record['sample_id'], 'SL0002')
        self.assertTrue(record['header_present'])

    def test_confirmed_mapping_is_labelled_as_confirmed(self):
        task = load_task()
        from intake.t2v_remap import _row_from_cells
        text = '\t'.join(_row_from_cells(task))
        tasks, _ = parse_table_text(text, '确认映射',
                                    semantic_columns={'sample_id': 1, 'target': 2,
                                                      'v2_tone': 7})
        self.assertEqual(tasks[0]['provenance']['fields']['v2_tone']['rule'], '用户逐列确认')

    def test_management_columns_are_not_kept(self):
        """就地修正只保留允许映射的列，管理列不能借这个新字段混进任务 JSON。"""
        task = load_task()
        kept = {int(key) for key in task['source_cells']}
        for index, value in enumerate(task['source_cells'].values()):
            self.assertNotIn('操作员', value)
        # 操作员列（第14列）不在任何字段映射里，也不该被保留。
        self.assertNotIn(13, kept)


class RemapBlockIsolationTests(unittest.TestCase):
    """§4.4 改哪块只刷哪块。"""

    def test_swap_two_v2_fields_only_touches_them(self):
        task = load_task()
        f = task['provenance']['fields']
        scene, subject = f['v2_scene']['column_index'], f['v2_subject']['column_index']
        before_v1 = dict(task['t2v_v1_fields'])
        before_opinion = task['t2v_quality_opinion']

        result, wrote = remap.apply(task, {'v2_scene': subject, 'v2_subject': scene},
                                    blocks=['docs_v2'])

        self.assertTrue(wrote)
        self.assertEqual(task['t2v_v2_fields']['场景'], cell_at(task, subject))
        self.assertEqual(task['t2v_v2_fields']['主体'], cell_at(task, scene))
        self.assertEqual(task['t2v_v1_fields'], before_v1, 'v1 块不得被 v2 修正牵连')
        self.assertEqual(task['t2v_quality_opinion'], before_opinion)
        # 对照里会列出整块字段（未变的标 same），真正写入的只能是被交换的那两个。
        written = {c['field'] for c in result['changes'] if c['write']}
        self.assertEqual(written, {'v2_scene', 'v2_subject'})
        for item in result['changes']:
            if item['field'] not in written:
                self.assertEqual(item['action'], 'same')

    def test_target_block_does_not_touch_documents(self):
        task = load_task()
        before = (dict(task['t2v_v1_fields']), dict(task['t2v_v2_fields']),
                  task['t2v_quality_opinion'])
        remap.apply(task, {'target': task['provenance']['fields']['target']['column_index']},
                    blocks=['target'])
        self.assertEqual((task['t2v_v1_fields'], task['t2v_v2_fields'],
                          task['t2v_quality_opinion']), before)

    def test_unselected_block_is_never_written(self):
        task = load_task()
        before_v2 = dict(task['t2v_v2_fields'])
        remap.apply(task, {'v1_style': task['provenance']['fields']['v1_style']['column_index']},
                    blocks=['docs_v1'])
        self.assertEqual(task['t2v_v2_fields'], before_v2)

    def test_provenance_follows_the_new_column(self):
        task = load_task()
        f = task['provenance']['fields']
        scene, subject = f['v2_scene']['column_index'], f['v2_subject']['column_index']
        remap.apply(task, {'v2_scene': subject, 'v2_subject': scene}, blocks=['docs_v2'])
        self.assertEqual(task['provenance']['fields']['v2_scene']['column_index'], subject)
        self.assertEqual(task['provenance']['fields']['v2_scene']['raw'],
                         cell_at(task, subject))
        self.assertTrue(task['provenance'].get('remapped'))


class RemapProtectionTests(unittest.TestCase):
    """§4.3 人工修改默认不被覆盖。

    v4.7.12 起，人工改动住在「工作稿」（六栏核对稿）里，`t2v_v2_fields` 是原稿镜像。
    因此这里的断言都落在 `result['sections']`——那才是用户看得见、会复制出去的内容。
    """

    def work(self, task, **overrides):
        base = {name: (task['t2v_v2_fields'] or {}).get(name, '')
                for name in remap.V2_NAMES}
        base.update(overrides)
        return base

    def test_manual_value_is_kept_by_default(self):
        """把「总结」与「自然指令」互换：总结被人工改过，必须保留人工值。"""
        task = load_task()
        work = self.work(task, **{'总结': '我手工写的总结'})
        result, _ = remap.apply(task, swap_pairs(task, 'v2_summary', 'v2_instruction'),
                                sections=work)
        item = next(c for c in result['changes'] if c['field'] == 'v2_summary')
        self.assertEqual(item['action'], 'keep_manual')
        self.assertEqual(result['sections']['总结'], '我手工写的总结')

    def test_source_mirror_follows_new_mapping_even_when_manual_kept(self):
        """原稿镜像必须如实反映新列，人工值只留在工作稿里，两者不能互相冒充。"""
        task = load_task()
        work = self.work(task, **{'总结': '我手工写的总结'})
        # 交换后「总结」的值来自原来的「自然指令」列，列号要在应用前取。
        instruction_col = task['provenance']['fields']['v2_instruction']['column_index']
        remap.apply(task, swap_pairs(task, 'v2_summary', 'v2_instruction'), sections=work)
        self.assertEqual(task['t2v_v2_fields']['总结'], cell_at(task, instruction_col))

    def test_unedited_field_in_same_block_follows_new_mapping(self):
        """同一块里没被人工动过的字段必须跟着走，否则「修正」等于没生效。"""
        task = load_task()
        old_summary = task['t2v_v2_fields']['总结']
        work = self.work(task, **{'总结': '我手工写的总结'})
        result, _ = remap.apply(task, swap_pairs(task, 'v2_summary', 'v2_instruction'),
                                sections=work)
        self.assertEqual(result['sections']['自然指令'], old_summary)

    def test_overwrite_requires_explicit_flag(self):
        task = load_task()
        work = self.work(task, **{'总结': '我手工写的总结'})
        instruction_col = task['provenance']['fields']['v2_instruction']['column_index']
        result, _ = remap.apply(task, swap_pairs(task, 'v2_summary', 'v2_instruction'),
                                sections=work, overwrite_manual=True)
        self.assertNotEqual(result['sections']['总结'], '我手工写的总结')
        self.assertEqual(result['sections']['总结'], cell_at(task, instruction_col))

    def test_only_empty_keeps_existing_value(self):
        task = load_task()
        work = self.work(task, **{'基调': '已填的不动'})
        result, _ = remap.apply(task, swap_pairs(task, 'v2_tone', 'v2_element'),
                                sections=work, only_empty=True)
        tone = next(c for c in result['changes'] if c['field'] == 'v2_tone')
        self.assertEqual(tone['action'], 'keep_filled')
        self.assertEqual(result['sections']['基调'], '已填的不动')

    def test_only_empty_fills_blank_field(self):
        task = load_task()
        work = self.work(task, **{'总结': ''})
        target = task['source_cells'][str(task['provenance']['fields']
                                          ['v2_instruction']['column_index'])]
        result, _ = remap.apply(task, swap_pairs(task, 'v2_summary', 'v2_instruction'),
                                sections=work, only_empty=True)
        summary = next(c for c in result['changes'] if c['field'] == 'v2_summary')
        self.assertEqual(summary['action'], 'update')
        self.assertEqual(result['sections']['总结'], target)

    def test_untouched_field_follows_new_mapping(self):
        """两个字段都没人工改动时，交换必须双向生效（否则只是单向挪动）。"""
        task = load_task()
        old_instruction = task['t2v_v2_fields']['自然指令']
        result, _ = remap.apply(task, swap_pairs(task, 'v2_summary', 'v2_instruction'),
                                sections=self.work(task))
        written = {c['field'] for c in result['changes'] if c['write']}
        self.assertEqual(written, {'v2_summary', 'v2_instruction'})
        self.assertEqual(result['sections']['总结'], old_instruction)

    def test_without_draft_the_returned_sections_equal_the_new_source(self):
        """调用方没有工作稿时（脚本/命令行），返回的稿子就是新映射的产出。"""
        task = load_task()
        result, _ = remap.apply(task, swap_pairs(task, 'v2_summary', 'v2_instruction'))
        self.assertEqual(result['sections'], task['t2v_v2_fields'])


class RemapInvalidMappingTests(unittest.TestCase):
    """§4.3 新规则无效时保留上一份有效结果。"""

    def test_duplicate_column_is_rejected_without_mutation(self):
        task = load_task()
        before = dict(task['t2v_v2_fields'])
        subject = task['provenance']['fields']['v2_subject']['column_index']
        with self.assertRaises(ValueError) as ctx:
            remap.apply(task, {'v2_scene': subject}, blocks=['docs_v2'])
        self.assertIn('重复', str(ctx.exception))
        self.assertEqual(task['t2v_v2_fields'], before)

    def test_removing_target_column_is_rejected(self):
        task = load_task()
        before = [a['url'] for a in task['assets']]
        with self.assertRaises(ValueError):
            remap.apply(task, {'target': None}, blocks=['target'])
        self.assertEqual([a['url'] for a in task['assets']], before)

    def test_unknown_field_is_rejected(self):
        task = load_task()
        with self.assertRaises(ValueError):
            remap.apply(task, {'不存在的字段': 3}, blocks=['docs_v2'])

    def test_missing_source_cells_says_so(self):
        task = load_task()
        task.pop('source_cells')
        with self.assertRaises(ValueError) as ctx:
            remap.plan(task, {}, blocks=['docs_v1'])
        self.assertIn('原始行', str(ctx.exception))

    def test_management_column_without_kept_value_says_so(self):
        """指向没保留的管理列（第14列操作员）必须明确拒绝，不能静默给空值。"""
        task = load_task()
        with self.assertRaises(ValueError) as ctx:
            remap.plan(task, {'v2_element': 13}, blocks=['docs_v2'])
        self.assertIn('未保留原值', str(ctx.exception))

    def test_column_beyond_row_width_is_treated_as_empty(self):
        """超出原行宽度的是飞书裁掉的尾部空列，按空处理而不是报错。"""
        task = load_task(0)          # 7 列行，v2 各列在表头里存在但本行没有
        result = remap.plan(task, {}, blocks=['docs_v2'])
        self.assertEqual(result['work_mode'], 'annotate')

    def test_unknown_block_is_rejected(self):
        with self.assertRaises(ValueError):
            remap.normalise_blocks(['nope'])


class RemapPreviewTests(unittest.TestCase):
    """§4.3 先看少量对照再应用。"""

    def test_plan_does_not_mutate(self):
        task = load_task()
        before = dict(task['t2v_v2_fields'])
        remap.plan(task, swap_pairs(task, 'v2_summary', 'v2_instruction'), blocks=['docs_v2'])
        self.assertEqual(task['t2v_v2_fields'], before)

    def test_plan_reports_old_and_new_column(self):
        task = load_task()
        result = remap.plan(task, swap_pairs(task, 'v2_summary', 'v2_instruction'),
                            blocks=['docs_v2'])
        item = next(c for c in result['changes'] if c['field'] == 'v2_summary')
        self.assertEqual(item['new_column'],
                         task['provenance']['fields']['v2_instruction']['column'])
        self.assertNotEqual(item['old_column'], item['new_column'])
        self.assertTrue(item['old'] != item['new'])

    def test_work_mode_is_recomputed_and_reported(self):
        """换映射后工作模式要按新内容重算，并同时给出旧值供对照。"""
        quality = load_task(1)
        result = remap.plan(quality, {}, blocks=['docs_v1'])
        self.assertEqual(result['work_mode'], 'quality')
        self.assertEqual(result['old_mode'], 'quality')

        annotate = load_task(0)
        result2 = remap.plan(annotate, {}, blocks=['docs_v1'])
        self.assertEqual(result2['work_mode'], 'annotate')


if __name__ == '__main__':
    unittest.main()


class TruncatedTargetRegressionTests(unittest.TestCase):
    """§15.1 A11：视频地址列真截断 / 为空必须继续拒绝。

    这两条是为了防止后续「放宽列数下限」时把必需列校验一起松掉。
    """

    HEADER = ['raw_id', '数据ID', '视频地址', '风格特点v1', '内容总结v1',
              '动态描述v1', '静态描述v1', '基调v2', '场景v2', '主体v2',
              '画面元素v2', '总结v2', '自然指令v2', '质检意见']

    def _tsv(self, rows):
        return '\n'.join('\t'.join(row) for row in rows)

    def test_target_column_truncated_is_rejected(self):
        from intake.parser import IntakeError
        text = self._tsv([self.HEADER, ['DEMO_1', 'SL_1']])   # 只到第2列
        with self.assertRaises(IntakeError) as ctx:
            parse_table_text(text, '截断')
        self.assertIn('视频地址', str(ctx.exception))

    def test_empty_target_cell_is_rejected(self):
        from intake.parser import IntakeError
        row = ['DEMO_2', 'SL_2', ''] + ['x'] * 11
        text = self._tsv([self.HEADER, row])
        with self.assertRaises(IntakeError) as ctx:
            parse_table_text(text, '空地址')
        self.assertIn('空', str(ctx.exception))

    def test_short_row_with_valid_target_still_builds(self):
        """7 列的标注行是合法的（尾部空列被裁），不得与「截断」混为一谈。"""
        row = ['DEMO_3', 'SL_3', 'http://media.example.invalid/a.mp4',
               '风格', '总结', '动态', '静态']
        text = self._tsv([self.HEADER, row])
        tasks, _ = parse_table_text(text, '短行')
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]['t2v_work_mode'], 'annotate')


class RemapBlockDerivationTests(unittest.TestCase):
    """v4.7.12：块由实际变化的列推导，不再默认处理全部块（质检 R8）。"""

    def test_no_change_derives_no_block_and_is_noop(self):
        task = load_task()
        result, wrote = remap.apply(task, {})
        self.assertEqual(result['blocks'], [])
        self.assertTrue(result['noop'])
        self.assertFalse(wrote)

    def test_v2_change_derives_only_docs_v2(self):
        task = load_task()
        result = remap.plan(task, swap_pairs(task, 'v2_scene', 'v2_subject'))
        self.assertEqual(result['blocks'], ['docs_v2'])
        self.assertTrue(result['derived'])

    def test_v1_change_derives_only_docs_v1(self):
        task = load_task()
        result = remap.plan(task, swap_pairs(task, 'v1_style', 'v1_summary'))
        self.assertEqual(result['blocks'], ['docs_v1'])

    def test_explicit_blocks_are_honoured(self):
        task = load_task()
        result = remap.plan(task, {}, blocks=['docs_v1'])
        self.assertEqual(result['blocks'], ['docs_v1'])
        self.assertFalse(result['derived'])


class RemapNoopTests(unittest.TestCase):
    """验收 2：没有任何有效变化时，不写任务、不换素材、不新增历史。"""

    def test_identical_mapping_leaves_task_untouched(self):
        import copy
        task = load_task()
        before = copy.deepcopy(task)
        _, wrote = remap.apply(task, {}, sections={name: task['t2v_v2_fields'][name]
                                                   for name in remap.V2_NAMES})
        self.assertFalse(wrote)
        self.assertEqual(task, before)

    def test_no_history_entry_when_nothing_changes(self):
        task = load_task()
        history = len(task.setdefault('edit_history', []))
        remap.apply(task, {})
        self.assertEqual(len(task['edit_history']), history)


class RemapTargetTests(unittest.TestCase):
    """验收 3：目标 URL 未变显示不变；未变不换素材、不动下载状态。"""

    def _with_extra_url(self, task, index, url):
        """就地修正只能映射「已保留原值」的列，测试里补一列地址。"""
        task['source_cells'][str(index)] = url
        return index

    def test_unchanged_target_is_reported_as_same(self):
        task = load_task()
        result, _ = remap.apply(task, swap_pairs(task, 'v2_scene', 'v2_subject'))
        target = next(c for c in result['changes'] if c['field'] == 'target')
        self.assertEqual(target['action'], 'same')
        self.assertFalse(target['write'])
        self.assertFalse(result['target_changed'])

    def test_unchanged_target_does_not_replace_assets(self):
        task = load_task()
        assets_before = task['assets']
        ids_before = [id(a) for a in task['assets']]
        remap.apply(task, swap_pairs(task, 'v2_scene', 'v2_subject'))
        self.assertIs(task['assets'], assets_before, '素材列表不得被替换')
        self.assertEqual([id(a) for a in task['assets']], ids_before)

    def test_column_change_with_same_url_keeps_assets(self):
        task = load_task()
        current = task['assets'][0]['url']
        index = self._with_extra_url(task, 13, current)
        assets_before = task['assets']
        result, _ = remap.apply(task, {'target': index})
        target = next(c for c in result['changes'] if c['field'] == 'target')
        self.assertEqual(target['action'], 'same', 'URL 相同就是「不变」，不看列号')
        self.assertIs(task['assets'], assets_before)
        self.assertFalse(result['target_changed'])

    def test_url_change_replaces_only_target_asset(self):
        task = load_task()
        new_url = 'http://media.example.invalid/b/backup.mp4'
        index = self._with_extra_url(task, 13, new_url)
        others = [a for a in task['assets'] if a.get('role') != 'target_video']
        result, wrote = remap.apply(task, {'target': index})
        self.assertTrue(wrote)
        self.assertTrue(result['target_changed'])
        targets = [a for a in task['assets'] if a.get('role') == 'target_video']
        self.assertEqual([a['url'] for a in targets], [new_url])
        self.assertEqual([a for a in task['assets'] if a.get('role') != 'target_video'], others)
        self.assertEqual(len(task['edit_history']), 1)


class RemapProvenanceIsolationTests(unittest.TestCase):
    """验收 4：只更新所选块的字段和来源坐标，未选块完全不动（质检问题 4）。"""

    V1 = ('v1_style', 'v1_summary', 'v1_dynamic', 'v1_static')

    def test_v2_only_remap_leaves_v1_provenance_identical(self):
        import copy
        task = load_task()
        before = copy.deepcopy(task['provenance']['fields'])
        remap.apply(task, swap_pairs(task, 'v2_scene', 'v2_subject'))
        for field in self.V1:
            self.assertEqual(task['provenance']['fields'][field], before[field],
                             'v1 的 %s 来源坐标不得被 v2 修正牵连' % field)

    def test_v2_only_remap_keeps_v1_fields(self):
        task = load_task()
        before = dict(task['t2v_v1_fields'])
        remap.apply(task, swap_pairs(task, 'v2_scene', 'v2_subject'))
        self.assertEqual(task['t2v_v1_fields'], before)

    def test_selected_block_provenance_follows_new_column(self):
        task = load_task()
        scene, subject = (task['provenance']['fields']['v2_scene']['column_index'],
                          task['provenance']['fields']['v2_subject']['column_index'])
        remap.apply(task, {'v2_scene': subject, 'v2_subject': scene})
        self.assertEqual(task['provenance']['fields']['v2_scene']['column_index'], subject)
        self.assertEqual(task['provenance']['fields']['v2_scene']['raw'],
                         task['source_cells'][str(subject)])

    def test_v1_only_remap_keeps_v2_untouched(self):
        task = load_task()
        before = dict(task['t2v_v2_fields'])
        result, _ = remap.apply(task, swap_pairs(task, 'v1_style', 'v1_summary'))
        self.assertEqual(task['t2v_v2_fields'], before)
        self.assertIsNone(result['sections'], '没选文稿块就不该产出工作稿')


class RemapIdentityTests(unittest.TestCase):
    """验收 7：ID 控件本批隐藏，后端也必须拒绝改 ID 列（质检问题 5）。"""

    def test_changing_sample_id_column_is_rejected(self):
        task = load_task()
        current = task['provenance']['fields']['sample_id']['column_index']
        with self.assertRaises(ValueError) as ctx:
            remap.plan(task, {'sample_id': 0 if current else 1})
        self.assertIn('不支持', str(ctx.exception))
        self.assertIn('数据ID', str(ctx.exception))

    def test_changing_raw_id_column_is_rejected(self):
        task = load_task()
        with self.assertRaises(ValueError) as ctx:
            remap.plan(task, {'raw_id': 1})
        self.assertIn('不支持', str(ctx.exception))

    def test_rejection_happens_before_any_mutation(self):
        import copy
        task = load_task()
        before = copy.deepcopy(task)
        with self.assertRaises(ValueError):
            remap.apply(task, {'sample_id': 0})
        self.assertEqual(task, before)


class RemapWorkDraftTests(unittest.TestCase):
    """问题 1：修正的落点是工作稿，不是后台字段。"""

    def test_sections_are_returned_for_review(self):
        task = load_task()
        work = {name: (task['t2v_v2_fields'] or {}).get(name, '')
                for name in remap.V2_NAMES}
        result, _ = remap.apply(task, swap_pairs(task, 'v2_scene', 'v2_subject'),
                                sections=work)
        self.assertEqual(result['sections']['场景'], work['主体'])
        self.assertEqual(result['sections']['主体'], work['场景'])

    def test_draft_only_changes_inside_the_selected_block(self):
        task = load_task()
        work = {name: '我的' + name for name in remap.V2_NAMES}
        result, _ = remap.apply(task, swap_pairs(task, 'v1_style', 'v1_summary'),
                                sections=work)
        self.assertIsNone(result['sections'])

    def test_blank_draft_on_untouched_column_is_labelled_fill(self):
        """列没变、稿子是空的：动作是「补空」，不是「将写入」。

        质检问题 3 的同型风险：对照把「列没变但顺手填入空白稿」也算成
        「将写入」，用户无法判断到底是换列还是补空，容易误判为全量重写。
        """
        task = load_task()
        work = {name: '' for name in remap.V2_NAMES}
        result, _ = remap.apply(task, swap_pairs(task, 'v2_scene', 'v2_subject'),
                                sections=work)
        tone = next(c for c in result['changes'] if c['field'] == 'v2_tone')
        self.assertEqual(tone['old_column'], tone['new_column'], '基调的列没有变')
        self.assertEqual(tone['action'], 'fill')
        self.assertTrue(result['sections']['基调'], '空白稿要补上来源值')
        scene = next(c for c in result['changes'] if c['field'] == 'v2_scene')
        self.assertEqual(scene['action'], 'update', '列变了才是「将写入」')
