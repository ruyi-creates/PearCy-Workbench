"""P1 容错回归：坏记录隔离、保存不清空坏题、固定目录恢复日志、保存屏障。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from intake import r2v_quality, recovery
from intake.review_ui import ReviewMixin


class BadRecordIsolation(unittest.TestCase):
    def doc(self, text='## 自然指令\n正常稿。'):
        return {'text': text, 'runs': [{'text': text, 'color': 'black'}]}

    def test_one_bad_record_does_not_block_others(self):
        with tempfile.TemporaryDirectory() as batch:
            path = Path(batch) / r2v_quality.FILENAME
            path.write_text(json.dumps({
                'good': self.doc(),
                'bad': {'text': '甲', 'runs': [{'text': '乙', 'color': 'black'}]},
            }, ensure_ascii=False), encoding='utf-8')
            healthy, issues, fatal = r2v_quality.load_report(batch)
            self.assertIsNone(fatal)
            self.assertIn('good', healthy)
            self.assertNotIn('bad', healthy)
            self.assertEqual([i['key'] for i in issues], ['bad'])
            # 兼容旧调用不抛错
            self.assertEqual(set(r2v_quality.load(batch)), {'good'})

    def test_save_preserves_bad_records(self):
        with tempfile.TemporaryDirectory() as batch:
            path = Path(batch) / r2v_quality.FILENAME
            original = {
                'good': self.doc(),
                'bad': {'text': '甲', 'runs': [{'text': '乙', 'color': 'black'}]},
            }
            path.write_text(json.dumps(original, ensure_ascii=False), encoding='utf-8')
            r2v_quality.save(batch, 'new', self.doc('## 自然指令\n新稿。'))
            raw = json.loads(path.read_text(encoding='utf-8'))
            self.assertIn('bad', raw, '坏题不能被静默清空')
            self.assertIn('new', raw)
            self.assertIn('good', raw)

    def test_unreadable_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as batch:
            path = Path(batch) / r2v_quality.FILENAME
            path.write_text('{broken', encoding='utf-8')
            _healthy, _issues, fatal = r2v_quality.load_report(batch)
            self.assertTrue(fatal)
            with self.assertRaises(ValueError):
                r2v_quality.save(batch, 'x', self.doc())
            self.assertEqual(path.read_text(encoding='utf-8'), '{broken')


class RecoveryLog(unittest.TestCase):
    def setUp(self):
        self._prev_client_data = os.environ.get('R2V_CLIENT_DATA')
        self.tmp = tempfile.TemporaryDirectory()
        os.environ['R2V_CLIENT_DATA'] = self.tmp.name

    def tearDown(self):
        if self._prev_client_data is None:
            os.environ.pop('R2V_CLIENT_DATA', None)
        else:
            os.environ['R2V_CLIENT_DATA'] = self._prev_client_data
        self.tmp.cleanup()

    def test_record_clear_pending(self):
        batch = os.path.join(self.tmp.name, '批次A')
        os.makedirs(batch)
        recovery.record(batch, 'quality', 'task1', {'text': '未落盘', 'runs': []})
        items = recovery.pending(batch)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['kind'], 'quality')
        self.assertEqual(items[0]['task_key'], 'task1')
        self.assertFalse(items[0]['stale'], '刚写入的自动保存检查点不应提示崩溃恢复')
        # 摘要不含正文，避免诊断日志带原文
        self.assertNotIn('未落盘', json.dumps(items, ensure_ascii=False))
        recovery.clear(batch, 'quality', 'task1')
        self.assertEqual(recovery.pending(batch), [])

    def test_same_name_different_paths_do_not_collide(self):
        a = recovery.batch_key('/tmp/hostA/批次A')
        b = recovery.batch_key('/Users/other/Downloads/批次A')
        self.assertNotEqual(a, b, '同名批次不能共用恢复目录，否则会串题')

    def test_task_key_is_windows_safe(self):
        # Windows 文件名不允许冒号，u:<uid> 必须清洗后再落盘。
        key = recovery._safe_key('u:abc123')
        self.assertNotIn(':', key)
        batch = os.path.join(self.tmp.name, '批次W')
        os.makedirs(batch)
        path = recovery.record(batch, 'quality', 'u:abc123', {'text': '甲'})
        self.assertTrue(path.is_file())

    def test_unknown_kind_rejected(self):
        batch = os.path.join(self.tmp.name, '批次B')
        os.makedirs(batch)
        with self.assertRaises(ValueError):
            recovery.record(batch, 'secret', 't', {})

    def test_pending_does_not_leak_absolute_path(self):
        """v4.7.2：检查点只留批次标识，不把本机目录写进数据目录。"""
        batch = os.path.join(self.tmp.name, '批次P')
        os.makedirs(batch)
        path = recovery.record(batch, 'draft', 'task1', {'text': '未落盘'})
        text = path.read_text(encoding='utf-8')
        self.assertNotIn(self.tmp.name, text, '检查点不应包含本机绝对路径')
        self.assertIn('batch_key', text)
        self.assertNotIn(self.tmp.name, json.dumps(recovery.pending(batch), ensure_ascii=False))

    def test_history_snapshot_is_not_treated_as_pending(self):
        """恢复前备份放在 history/，不能挡住保存屏障。"""
        batch = os.path.join(self.tmp.name, '批次H')
        os.makedirs(batch)
        spare = recovery.snapshot(batch, 'quality', 'task1', {'text': '恢复前的版本'})
        self.assertTrue(spare.is_file())
        self.assertEqual(recovery.pending(batch), [], '历史备份不算未落盘内容')

    def test_clear_prunes_empty_batch_folder(self):
        batch = os.path.join(self.tmp.name, '批次E')
        os.makedirs(batch)
        recovery.record(batch, 'quality', 'task1', {'text': '甲'})
        folder = recovery._root() / recovery.batch_key(batch)
        self.assertTrue(folder.is_dir())
        recovery.clear(batch, 'quality', 'task1')
        self.assertFalse(folder.exists(), '清空后不留空目录')


class SaveBarrier(ReviewMixin):
    def __init__(self, batch):
        self.current_batch_dir = batch
        self.tasks = []


class SaveBarrierTests(unittest.TestCase):
    def setUp(self):
        self._prev_client_data = os.environ.get('R2V_CLIENT_DATA')
        self.tmp = tempfile.TemporaryDirectory()
        os.environ['R2V_CLIENT_DATA'] = self.tmp.name
        self.batch = os.path.join(self.tmp.name, '批次C')
        os.makedirs(self.batch)

    def tearDown(self):
        if self._prev_client_data is None:
            os.environ.pop('R2V_CLIENT_DATA', None)
        else:
            os.environ['R2V_CLIENT_DATA'] = self._prev_client_data
        self.tmp.cleanup()

    def test_barrier_blocks_when_pending(self):
        tool = SaveBarrier(self.batch)
        task = {'sample_id': 'S1', 'task_uid': 'u1'}
        from intake.identity import task_key
        recovery.record(self.batch, 'quality', task_key(task), {'text': '草稿'})
        with self.assertRaises(ValueError) as ctx:
            tool._flush_pending_saves(task)
        self.assertIn('未落盘', str(ctx.exception))

    def test_barrier_points_to_recovery_actions(self):
        """被挡时要告诉用户去哪里点，而不是只说「请重试」。"""
        tool = SaveBarrier(self.batch)
        recovery.record(self.batch, 'markers', 'u:abc', {'markers': []})
        with self.assertRaises(ValueError) as ctx:
            tool._flush_pending_saves(None)
        message = str(ctx.exception)
        self.assertIn('恢复', message)
        self.assertIn('忽略', message)

    def test_barrier_passes_when_clean(self):
        tool = SaveBarrier(self.batch)
        self.assertIn('通过', tool._flush_pending_saves(None))


if __name__ == '__main__':
    unittest.main()
