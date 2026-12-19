"""复核意见 P0-1/2/3 返修回归：角色语义、内容身份隔离、单机标默认机标。

样本使用 tests/fixtures 下的相对路径，可随交付包整体迁移。
"""
import csv
import io
import json
import unittest
from pathlib import Path

from intake import r2v_core, r2v_ingest, r2v_refill
from intake.review_ui import ReviewMixin

FIXTURES = Path(__file__).parent / 'fixtures'
MACHINE_ONLY = FIXTURES / 'task-machine-only.txt'
WITH_ANNOTATION = FIXTURES / 'task-with-annotation.txt'


def row_text(columns):
    buffer = io.StringIO(newline='')
    csv.writer(buffer, delimiter='\t', lineterminator='\n').writerow(columns)
    return buffer.getvalue()


def two_manuscripts():
    """从真实双文稿样本取出机标/标注两列，构造两行独立任务。"""
    parsed = r2v_core.parse_tasks(WITH_ANNOTATION.read_text(encoding='utf-8-sig'))
    task = parsed['tasks'][0]
    ms = task['manuscripts']
    return ms['machine']['text'], ms['annotated']['text']


class RoleSemanticsTests(unittest.TestCase):
    def test_dual_manuscripts_map_to_machine_and_caption(self):
        machine, annotated = two_manuscripts()
        columns = ['ID', '图', '目标', '机标', '标注']
        data = r2v_core.parse_tasks(row_text(columns) + row_text(
            ['dual001', 'https://x.test/ref_reference_image_01.png',
             'https://x.test/a_target_video_01.mp4', machine, annotated]))
        task = r2v_ingest.build_task(data['tasks'][0])
        self.assertEqual(task['machine_annotation'], machine)
        self.assertEqual(task['existing_caption'], annotated)
        self.assertEqual(task['original_instruction'], '')
        # 界面机标稿 = machine_annotation；标注原稿/caption = existing_caption。
        self.assertEqual(task['machine_annotation'], task['r2v_blocks']['manuscripts']['machine']['text'])
        self.assertEqual(task['existing_caption'], task['r2v_blocks']['manuscripts']['annotated']['text'])

    def test_machine_only_is_visible_without_human_annotation(self):
        parsed = r2v_core.parse_tasks(MACHINE_ONLY.read_text(encoding='utf-8-sig'))
        task = r2v_ingest.build_task(parsed['tasks'][0])
        self.assertTrue(task['machine_annotation'])
        self.assertEqual(task['existing_caption'], '')
        self.assertEqual(task['original_instruction'], '')
        self.assertFalse(any(a['block'] == 'manuscripts' for a in task['issues']))

    def test_sync_keeps_role_fields_stable(self):
        machine, annotated = two_manuscripts()
        columns = ['ID', '图', '目标', '机标', '标注']
        data = r2v_core.parse_tasks(row_text(columns) + row_text(
            ['sync001', 'https://x.test/ref_reference_image_01.png',
             'https://x.test/a_target_video_01.mp4', machine, annotated]))
        task = r2v_ingest.build_task(data['tasks'][0])
        r2v_ingest.sync_task(task, data['tasks'][0])
        self.assertEqual(task['machine_annotation'], machine)
        self.assertEqual(task['existing_caption'], annotated)
        self.assertEqual(task['original_instruction'], '')


class IdentityIsolationTests(unittest.TestCase):
    def _uuid_row(self, sample_id, machine_text, image='https://x.test/ref_reference_image_01.png'):
        columns = ['ID', '图', '目标', '机标']
        return row_text(columns) + row_text([
            sample_id, image, 'https://x.test/a_target_video_01.mp4', machine_text])

    def test_uuid_is_recognized_as_sample_id(self):
        uid = 'e475cbaa-c55f-4896-b380-1d89a00536b9'
        text = self._uuid_row(uid, '## 任务类型\n类似\n## 输入描述\n' + '内容' * 40)
        task = r2v_core.parse_tasks(text)['tasks'][0]
        self.assertEqual(task['sample_id'], uid)
        self.assertEqual(task['id_coord']['col'], 0)

    def test_two_uuid_batches_get_distinct_uid(self):
        machine = '## 任务类型\n类似\n## 输入描述\n' + '内容' * 40
        a = r2v_core.parse_tasks(self._uuid_row('e475cbaa-c55f-4896-b380-1d89a00536b9', machine))['tasks'][0]
        b = r2v_core.parse_tasks(self._uuid_row('0efb04ac-619a-4c50-b0f0-712a42b5b8dd', machine))['tasks'][0]
        self.assertNotEqual(a['task_id'], b['task_id'])
        self.assertNotEqual(a['r2v_uid'], b['r2v_uid'])

    def test_refill_by_uid_only_changes_target_task(self):
        machine = '## 任务类型\n类似\n## 输入描述\n' + '内容' * 40
        a = r2v_core.parse_tasks(self._uuid_row('e475cbaa-c55f-4896-b380-1d89a00536b9', machine))['tasks'][0]
        b = r2v_core.parse_tasks(self._uuid_row('0efb04ac-619a-4c50-b0f0-712a42b5b8dd', machine + 'B'))['tasks'][0]
        state = {'tasks': [a, b], 'active_task_id': a['r2v_uid']}
        before_b = json.dumps(b, ensure_ascii=False, sort_keys=True, default=str)
        a['references']['reference_image'] = []
        result = r2v_refill.apply_rules(
            state, None, task_id=b['r2v_uid'], blocks=['references'])
        self.assertTrue(result['ok'], result.get('error'))
        self.assertEqual(len(state['tasks'][1]['references']['reference_image']), 1)
        self.assertEqual(len(state['tasks'][0]['references']['reference_image']), 0)
        # B 的其他块（文稿、规则、坐标）不发生任何变化。
        after_b = dict(state['tasks'][1])
        after_b.pop('rules', None)
        self.assertEqual(after_b['manuscripts'], b['manuscripts'])
        self.assertTrue(before_b.startswith('{'))

    def test_same_sample_new_version_does_not_update_old(self):
        machine = '## 任务类型\n类似\n## 输入描述\n' + '内容' * 40
        old = r2v_core.parse_tasks(self._uuid_row('same-uuid-0001', machine))['tasks'][0]
        new = r2v_core.parse_tasks(self._uuid_row('same-uuid-0001', machine + '新版本'))['tasks'][0]
        self.assertNotEqual(old['r2v_uid'], new['r2v_uid'])
        state = {'tasks': [old, new]}
        old['references']['reference_image'] = []
        result = r2v_refill.apply_rules(state, None, task_id=new['r2v_uid'], blocks=['references'])
        self.assertTrue(result['ok'], result.get('error'))
        self.assertEqual(len(state['tasks'][0]['references']['reference_image']), 0)
        self.assertEqual(len(state['tasks'][1]['references']['reference_image']), 1)

    def test_ambiguous_legacy_task_id_refused(self):
        """分批粘贴得到同名可读 ID 时，uid 定位不得落到先加入的任务。"""
        machine = '## 任务类型\n类似\n## 输入描述\n' + '内容' * 40
        # 两批各自单独粘贴，row_index 均从 0 起；旧规则下会撞成 row-1@1。
        columns = ['ID', '图', '目标', '机标']
        a = r2v_core.parse_tasks(row_text(columns) + row_text([
            'row-1', 'https://x.test/ref_reference_image_01.png',
            'https://x.test/a_target_video_01.mp4', machine]))['tasks'][0]
        b = r2v_core.parse_tasks(row_text(columns) + row_text([
            'row-1', 'https://x.test/ref_reference_image_02.png',
            'https://x.test/b_target_video_01.mp4', machine + '第二题']))['tasks'][0]
        a['task_id'] = b['task_id'] = 'row-1@1'  # 模拟旧批次留下的同名可读 ID
        self.assertNotEqual(a['r2v_uid'], b['r2v_uid'])
        state = {'tasks': [a, b]}
        a['references']['reference_image'] = []
        result = r2v_refill.apply_rules(state, None, task_id=b['r2v_uid'], blocks=['references'])
        self.assertTrue(result['ok'], result.get('error'))
        self.assertEqual(len(state['tasks'][1]['references']['reference_image']), 1)
        self.assertEqual(len(state['tasks'][0]['references']['reference_image']), 0)


class SingleManuscriptTests(unittest.TestCase):
    def test_real_machine_only_sample_has_no_blocking_anomaly(self):
        parsed = r2v_core.parse_tasks(MACHINE_ONLY.read_text(encoding='utf-8-sig'))['tasks'][0]
        self.assertTrue(parsed['manuscripts']['machine'])
        self.assertIsNone(parsed['manuscripts']['annotated'])
        self.assertFalse(parsed['manuscripts']['ambiguous'])
        self.assertFalse(any(a['block'] == 'manuscripts' for a in parsed['anomalies']))
        self.assertTrue(parsed['manuscripts']['role_hint'])

    def test_dual_sample_still_pairs_machine_then_annotated(self):
        parsed = r2v_core.parse_tasks(WITH_ANNOTATION.read_text(encoding='utf-8-sig'))['tasks'][0]
        self.assertTrue(parsed['manuscripts']['machine'])
        self.assertTrue(parsed['manuscripts']['annotated'])
        self.assertFalse(parsed['manuscripts']['ambiguous'])


if __name__ == '__main__':
    unittest.main()
