"""就地修正的生产落盘链验收（质检第二轮 4 个阻断项）。

与 test_t2v_remap.py 的区别：这里**不直接调 t2v_remap.plan/apply**，而是
构造一个真实的 ReviewMixin 宿主，把动作交给生产 `ReviewMixin._review_action`，
让它真的写 `_r2v_review_sections.json` / `_r2v_review_section_runs.json`、
真的跑 persist / edit_history / 事务回滚。只有这样才能验到：

  1. 有人标原稿 → 标注备用槽；无机标 → 质检备用槽（预览与应用锁同一槽）。
  2. 另一槽的正文与颜色片段一个字节都不动。
  3. same / keep_manual / keep_filled 保留原有颜色片段，update / fill 用默认黑。
  4. 工作稿磁盘写入失败时，任务正文 / 列映射 / 历史 / 素材 / 两份稿 / 颜色全回滚。

纯内存版测不到第 1、2、4 条：它既不落盘，也没有「两份工作稿」这个概念。
"""
import copy
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from intake import identity
from intake.parser import parse_table_text, TV2_SECTIONS
from intake.review_ui import ReviewMixin, section_storage_key
from intake.rich_text import plain_runs, validate_runs

SAMPLE = 'tests/samples/t2v_real_paste_header.tsv'
TEXT = open(SAMPLE, encoding='utf-8').read()


def parsed(index):
    tasks, _ = parse_table_text(TEXT, '生产落盘链用例')
    return tasks[index]


def cols(task, a='v2_scene', b='v2_subject'):
    f = task['provenance']['fields']
    return {a: f[b]['column_index'], b: f[a]['column_index']}


class Server:
    def __init__(self):
        self.result = None
        self.results = {}

    def finish(self, cid, ok, message=''):
        self.result = (cid, ok, message)
        self.results[cid] = {'ok': bool(ok), 'message': message}


class ProductionRemapTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='r2v-remap-prod-')
        self.batch = os.path.join(self.tmp, 'batch')
        os.makedirs(self.batch)
        self.host = ReviewMixin.__new__(ReviewMixin)
        self.host.tasks = []
        self.host.current_batch_dir = self.batch
        self.host.state = None                    # 无 state：persist 走 pending-tasks.json
        self.host._review_server = Server()
        self.host._publish_review = lambda **kw: None
        self.host._action_log = []
        self.host._review_sections = {}
        self.host._review_sections_root = None
        self.host._review_section_runs = {}
        self.host._review_section_runs_root = None
        # 不能让 persist 写真实用户数据目录
        self._dir_patch = patch('intake.task_library.data_dir',
                                return_value=Path(self.tmp))
        self._dir_patch.start()

    def tearDown(self):
        self._dir_patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------- 构造与调用 ----------
    def add_task(self, index=1, with_target=True):
        """按生产格式建任务：完整 provenance / source_cells / assets / edit_history。"""
        task = dict(parsed(index))
        task['id'] = identity.task_key(task)
        task['edit_history'] = list(task.get('edit_history') or [])
        task['assets'] = [
            {**a, 'ready': a['role'] == 'target_video',
             'fileId': 'file-%d' % i if a['role'] == 'target_video' else '',
             'size': 123456 if a['role'] == 'target_video' else 0}
            for i, a in enumerate(task.get('assets') or [])]
        task['task_status'] = 'active'
        self.host.tasks.append(task)
        return task

    def dispatch(self, action, **data):
        self.host._review_action({'id': 'c1', 'data': {'action': action, **data}})
        cid, ok, message = self.host._review_server.result
        return ok, message

    def save(self, task, sections, runs=None, alternate=False):
        """走生产 save_sections：sections 与 runs 一起提交、一起校验落盘。"""
        payload = {'task': identity.task_key(task), 'sections': sections,
                   'alternate': alternate}
        if runs is not None:
            payload['runs'] = runs
        ok, message = self.dispatch('save_sections', **payload)
        self.assertTrue(ok, message)
        return message

    def remap(self, task, columns, mode, alternate, dry_run=False, **extra):
        ok, message = self.dispatch(
            't2v_remap', task=identity.task_key(task), columns=columns,
            doc_mode=mode, alternate=alternate, dry_run=dry_run, **extra)
        return ok, message

    def read_disk(self, filename):
        path = os.path.join(self.batch, filename)
        if not os.path.isfile(path):
            return None
        return json.loads(Path(path).read_text(encoding='utf-8'))

    def slot(self, task, alternate=False):
        return section_storage_key(identity.task_key(task), alternate)

    # ---------- 1. 槽位锁定：有人标 → 标注备用槽 ----------
    def test_markc_annotate_uses_alternate_slot(self):
        task = self.add_task(1)                       # 有人标原稿
        self.assertTrue(task.get('mark_c_sections'))
        key = self.slot(task, True)
        work = {n: '人工·' + n for n in TV2_SECTIONS}
        work['场景'] = '人工改过的场景'
        self.save(task, work, alternate=True)

        ok, message = self.remap(task, cols(task), 'sections', True, dry_run=True)
        self.assertTrue(ok, message)
        plan = json.loads(message)
        self.assertTrue(plan['slot']['alternate'], '有人标+标注模式必须锁定备用槽')
        self.assertEqual(plan['slot']['mode'], 'sections')
        # 对照以备用槽的人工稿为基准，不是主槽空稿
        scene = next(c for c in plan['changes'] if c['field'] == 'v2_scene')
        self.assertEqual(scene['old'], '人工改过的场景')
        self.assertEqual(scene['action'], 'keep_manual')

    def test_markc_annotate_apply_writes_only_alternate_slot(self):
        task = self.add_task(1)
        main = {n: '主槽·' + n for n in TV2_SECTIONS}
        alt = dict(parsed(1)['t2v_v2_fields'])
        self.save(task, main)
        self.save(task, alt, alternate=True)
        before_main_runs = self.read_disk('_r2v_review_section_runs.json')[self.slot(task)]

        # 只换「总结/自然指令」，让备用槽里只有自然指令被写入
        ok, message = self.remap(task, cols(task, 'v2_summary', 'v2_instruction'),
                                 'sections', True)
        self.assertTrue(ok, message)
        sections = self.read_disk('_r2v_review_sections.json')
        self.assertEqual(sections[self.slot(task)], main, '主槽正文必须一字不动')
        self.assertNotEqual(sections[self.slot(task, True)], alt, '备用槽应按新映射更新')
        runs = self.read_disk('_r2v_review_section_runs.json')
        self.assertEqual(runs[self.slot(task)], before_main_runs, '主槽颜色必须一字不动')

    # ---------- 2. 槽位锁定：无机标 → 质检备用槽 ----------
    def test_machine_quality_uses_alternate_slot(self):
        task = self.add_task(0)                       # 无机标，mark_c=None
        self.assertIsNone(task.get('mark_c_sections'))
        key = self.slot(task, True)
        work = {n: '质检人工·' + n for n in TV2_SECTIONS}
        self.save(task, work, alternate=True)

        ok, message = self.remap(task, cols(task), 'markc', True, dry_run=True)
        self.assertTrue(ok, message)
        plan = json.loads(message)
        self.assertTrue(plan['slot']['alternate'], '无机标+质检模式必须锁定备用槽')
        scene = next(c for c in plan['changes'] if c['field'] == 'v2_scene')
        self.assertEqual(scene['old'], '质检人工·场景',
                         '对照必须读备用槽的人工稿，不能读主槽空稿')
        self.assertEqual(scene['action'], 'keep_manual')

    def test_machine_quality_apply_does_not_touch_main_slot(self):
        task = self.add_task(0)
        main = {n: '主槽·' + n for n in TV2_SECTIONS}
        self.save(task, main)
        self.save(task, {n: '备用·' + n for n in TV2_SECTIONS}, alternate=True)
        ok, message = self.remap(task, cols(task, 'v2_summary', 'v2_instruction'),
                                 'markc', True)
        self.assertTrue(ok, message)
        self.assertEqual(
            self.read_disk('_r2v_review_sections.json')[self.slot(task)], main)

    # ---------- 3. 预览/应用槽位不一致必须拒绝 ----------
    def test_slot_mismatch_is_rejected_without_writing(self):
        task = self.add_task(1)
        ok, message = self.remap(task, cols(task), 'sections', False, dry_run=True)
        self.assertFalse(ok)
        self.assertIn('槽位', message)
        self.assertIsNone(self.read_disk('_r2v_review_sections.json'))
        self.assertEqual(len(task['edit_history']), 0)

    def test_preview_and_apply_must_send_the_same_slot(self):
        task = self.add_task(1)
        draft = {n: '备用·' + n for n in TV2_SECTIONS}
        self.save(task, draft, alternate=True)
        before = copy.deepcopy(self.read_disk('_r2v_review_sections.json'))
        _, dry = self.remap(task, cols(task, 'v2_summary', 'v2_instruction'),
                            'sections', True, dry_run=True)
        # 只读预览：磁盘一字不动，且锁定的槽位与应用时一致
        self.assertEqual(self.read_disk('_r2v_review_sections.json'), before)
        self.assertTrue(json.loads(dry)['slot']['alternate'])
        ok_apply, applied = self.remap(task, cols(task, 'v2_summary', 'v2_instruction'),
                                       'sections', True)
        self.assertTrue(ok_apply, applied)
        self.assertEqual(json.loads(applied)['slot']['alternate'], True)
        self.assertEqual(json.loads(applied)['slot']['mode'], 'sections')

    # ---------- 4. 局部颜色保留 ----------
    def test_same_keep_preserve_runs_and_update_uses_black(self):
        task = self.add_task(1)
        src = parsed(1)['t2v_v2_fields']
        # 五个字段给「彩色片段」，总结写成人工值（会被 keep_manual 保留）
        work = {n: (src.get(n) or '来源·' + n) for n in TV2_SECTIONS}
        work['总结'] = '人工改过的总结'
        coloured = {}
        for n in TV2_SECTIONS:
            value = work[n]
            cut = max(1, len(value) // 2)
            coloured[n] = ([{'text': value[:cut], 'color': 'red'},
                            {'text': value[cut:], 'color': 'blue'}]
                           if value else [])
        self.save(task, work, runs=coloured, alternate=True)
        before = self.read_disk('_r2v_review_section_runs.json')[self.slot(task, True)]

        # 只换总结/自然指令两列：其余字段 same，总结 keep_manual，自然指令 update
        ok, message = self.remap(task, cols(task, 'v2_summary', 'v2_instruction'),
                                 'sections', True)
        self.assertTrue(ok, message)
        plan = json.loads(message)
        actions = {c['field']: c['action'] for c in plan['changes']}
        self.assertEqual(actions['v2_tone'], 'same')
        self.assertEqual(actions['v2_summary'], 'keep_manual')
        after = self.read_disk('_r2v_review_section_runs.json')[self.slot(task, True)]
        for n in ('基调', '场景', '主体', '画面元素', '总结'):
            self.assertEqual(after[n], before[n], '%s 的颜色片段必须原样保留' % n)
        # 被写入的字段：来源没有颜色，明确用默认黑
        instruction_runs = after['自然指令']
        self.assertTrue(instruction_runs)
        self.assertEqual({r['color'] for r in instruction_runs}, {'black'})
        # 正文也必须逐字保留
        sections = self.read_disk('_r2v_review_sections.json')[self.slot(task, True)]
        for n in ('基调', '场景', '主体', '画面元素', '总结'):
            self.assertEqual(sections[n], work[n], '%s 正文必须原样保留' % n)

    def test_save_sections_persists_sections_and_runs_together(self):
        task = self.add_task(1)
        work = {n: '带色·' + n for n in TV2_SECTIONS}
        runs = {n: ([{'text': work[n], 'color': 'red'}] if work[n] else [])
                for n in TV2_SECTIONS}
        self.save(task, work, runs=runs, alternate=True)
        key = self.slot(task, True)
        self.assertEqual(self.read_disk('_r2v_review_sections.json')[key], work)
        self.assertEqual(self.read_disk('_r2v_review_section_runs.json')[key], runs)
        # 重新加载后仍是同一份（不是重新生成的 plain_runs）
        self.host._review_sections_root = None
        self.host._review_section_runs_root = None
        self.host._load_review_sections()
        self.host._load_review_section_runs()
        self.assertEqual(self.host._review_section_runs[key], runs)

    # ---------- 5. 磁盘失败：全成或全不成 ----------
    def test_section_disk_failure_rolls_back_everything(self):
        from intake import task_library
        task = self.add_task(1)
        main = {n: '主槽·' + n for n in TV2_SECTIONS}
        # 备用稿取来源原值：换「总结/自然指令」两列会真的产生 update，
        # 才会走工作稿落盘，磁盘失败注入才命中（人工值会被 keep_manual 全部跳过）。
        alt = {n: (parsed(1)['t2v_v2_fields'].get(n) or '来源·' + n)
               for n in TV2_SECTIONS}
        alt_runs = {n: ([{'text': alt[n], 'color': 'red'}] if alt[n] else [])
                    for n in TV2_SECTIONS}
        self.save(task, main)
        self.save(task, alt, runs=alt_runs, alternate=True)
        snapshot = {
            'task': copy.deepcopy(task),
            'sections': copy.deepcopy(self.read_disk('_r2v_review_sections.json')),
            'runs': copy.deepcopy(self.read_disk('_r2v_review_section_runs.json')),
            'history': len(task['edit_history']),
        }

        real = task_library.atomic_json

        def flaky(path, value):
            if str(path).endswith('_r2v_review_sections.json'):
                raise OSError('模拟工作稿磁盘写入失败')
            return real(path, value)

        with patch('intake.task_library.atomic_json', flaky):
            ok, message = self.remap(task, cols(task, 'v2_summary', 'v2_instruction'),
                                     'sections', True)
        self.assertFalse(ok, '界面必须收到失败，不能报「已修正」')
        self.assertIn('磁盘写入失败', message)
        # 任务一个字节都没变
        for field in ('provenance', 't2v_v1_fields', 't2v_v2_fields', 'assets',
                      'remap_columns', 't2v_work_mode', 'edit_history'):
            self.assertEqual(task.get(field), snapshot['task'].get(field),
                             '任务.%s 必须保持原样' % field)
        self.assertEqual(len(task['edit_history']), snapshot['history'])
        # 两份工作稿与颜色都保持原样
        self.assertEqual(self.read_disk('_r2v_review_sections.json'),
                         snapshot['sections'])
        self.assertEqual(self.read_disk('_r2v_review_section_runs.json'),
                         snapshot['runs'])
        # 没有留下「只写了一部分」的动作成功记录
        self.assertFalse(any(e['ok'] and e['action'] == 't2v_remap'
                             for e in self.host._action_log))

    def test_runs_disk_failure_also_leaves_everything_unchanged(self):
        """失败点在颜色文件（先写的那一步）也不能留下「新色配旧文」。"""
        from intake import task_library
        task = self.add_task(1)
        src = {n: (parsed(1)['t2v_v2_fields'].get(n) or '来源·' + n)
               for n in TV2_SECTIONS}
        runs = {n: ([{'text': src[n], 'color': 'red'}] if src[n] else [])
                for n in TV2_SECTIONS}
        self.save(task, {n: '主槽·' + n for n in TV2_SECTIONS})
        self.save(task, src, runs=runs, alternate=True)
        snapshot = {
            'task': copy.deepcopy(task),
            'sections': copy.deepcopy(self.read_disk('_r2v_review_sections.json')),
            'runs': copy.deepcopy(self.read_disk('_r2v_review_section_runs.json')),
        }
        real = task_library.atomic_json

        def flaky(path, value):
            if str(path).endswith('_r2v_review_section_runs.json'):
                raise OSError('模拟颜色磁盘写入失败')
            return real(path, value)

        with patch('intake.task_library.atomic_json', flaky):
            ok, message = self.remap(task, cols(task, 'v2_summary', 'v2_instruction'),
                                     'sections', True)
        self.assertFalse(ok, message)
        self.assertEqual(task, snapshot['task'])
        self.assertEqual(self.read_disk('_r2v_review_sections.json'),
                         snapshot['sections'])
        self.assertEqual(self.read_disk('_r2v_review_section_runs.json'),
                         snapshot['runs'])

    def test_apply_works_on_a_copy_not_the_live_task(self):
        """成功路径也不该把生产任务当草稿就地改：任务替换发生在全部落盘之后。"""
        task = self.add_task(1)
        self.save(task, {n: '备用·' + n for n in TV2_SECTIONS}, alternate=True)
        ok, message = self.remap(task, cols(task, 'v2_summary', 'v2_instruction'),
                                 'sections', True)
        self.assertTrue(ok, message)
        self.assertEqual(len(task['edit_history']), 0,
                         '原对象不被就地改；新的历史在替换后的任务对象上')
        self.assertEqual(len(self.host.tasks[0]['edit_history']), 1)
        self.assertIsNot(self.host.tasks[0], task)


if __name__ == '__main__':
    unittest.main()
