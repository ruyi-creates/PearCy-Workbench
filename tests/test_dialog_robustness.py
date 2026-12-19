"""Webview 目录选择与脏数据恢复的回归测试（复检 P1-1 / P1-2）。"""
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from intake import identity
from intake.review_ui import ReviewMixin


class FolderNameTests(unittest.TestCase):
    def test_int_and_numeric_string_keep_row_prefix(self):
        for row in (7, '7', ' 7 '):
            with self.subTest(row=row):
                self.assertEqual(
                    identity.folder_name({'original_row': row, 'sample_id': 'S', 'task_uid': 'abcdefgh'}),
                    '第7行_S_abcdefgh')

    def test_dirty_row_falls_back_without_raising(self):
        for row in ('QA01', '', None, True, 3.7, float('inf'), object()):
            with self.subTest(row=row):
                name = identity.folder_name({'original_row': row, 'sample_id': 'S'})
                self.assertTrue(name.startswith('行号待绑定_S'), name)


class DirectoryActionTests(unittest.TestCase):
    def setUp(self):
        self.mixin = ReviewMixin.__new__(ReviewMixin)

        class Server:
            def finish(self, cid, ok, message):
                self.result = (cid, ok, message)

        self.mixin._review_server = Server()
        self.mixin.tasks = []
        self.mixin._publish_review = lambda **kwargs: None
        self.mixin._record_action = lambda *args: None
        # 这两个方法由 App 提供，ReviewMixin 上不存在；在实例上补桩以便 patch。
        self.mixin._choose_dir = lambda path=None: None
        self.mixin._open_existing_batch = lambda path=None: None
        self.mixin._set_info = lambda *args: None
        self.mixin._set_status = lambda *args: None

    def test_choose_dir_uses_webview_path(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(self.mixin, '_choose_dir') as choose:
            self.mixin._review_action({'id': 1, 'data': {'action': 'choose_dir', 'path': folder}})
            choose.assert_called_once_with(folder)

    def test_choose_dir_rejects_missing_path(self):
        missing = os.path.join(tempfile.gettempdir(), 'pearcy-no-such-dir-9f3c')
        with patch.object(self.mixin, '_choose_dir') as choose:
            self.mixin._review_action({'id': 1, 'data': {'action': 'choose_dir', 'path': missing}})
            choose.assert_not_called()
            result = getattr(self.mixin._review_server, 'result', None)
            self.assertIsNotNone(result)
            self.assertFalse(result[1])
            self.assertIn('所选下载目录不存在', result[2])

    def test_open_batch_uses_webview_path(self):
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(self.mixin, '_open_existing_batch') as open_batch:
            self.mixin._review_action({'id': 2, 'data': {'action': 'open_batch', 'path': folder}})
            open_batch.assert_called_once_with(folder)

    def test_flush_saves_without_task_is_allowed(self):
        """切批次前保存屏障传 task=None；白名单漏掉会抛「原任务已不存在」。"""
        with patch.object(self.mixin, '_flush_pending_saves', return_value='没有未落盘内容') as flush:
            self.mixin._review_action({'id': 3, 'data': {'action': 'flush_saves', 'task': None}})
            flush.assert_called_once_with(None)
            result = getattr(self.mixin._review_server, 'result', None)
            self.assertIsNotNone(result)
            self.assertTrue(result[1])


class RestoreRobustnessTests(unittest.TestCase):
    def test_bad_batch_data_does_not_break_startup(self):
        import app
        import logging
        tool = app.App.__new__(app.App)
        def explode():
            raise TypeError('%d format: a real number is required, not str')
        tool._restore_last_batch_available = explode
        notes = []
        tool._set_info = lambda lines: notes.append(list(lines))
        tool._set_status = lambda *_: None
        with patch.object(logging, 'exception'):
            tool._restore_last_batch()
        self.assertTrue(notes)
        self.assertTrue(any('恢复上次批次时遇到问题' in str(x) for x in notes[0]))


class PickDirectoryTests(unittest.TestCase):
    def test_acceptance_uses_preset_instead_of_native_dialog(self):
        import desktop
        fake_webview = types.SimpleNamespace(
            settings={}, FileDialog=types.SimpleNamespace(FOLDER=2),
            create_file_dialog=lambda *a, **k: self.fail('验收模式不应弹原生目录框'))
        with tempfile.TemporaryDirectory() as folder, \
             patch.dict(os.environ, {'R2V_ACCEPTANCE_PICK_DIR': folder}), \
             patch.object(sys, 'argv', ['desktop.py', '--acceptance-plan', 'x.json']), \
             patch.dict(sys.modules, {'webview': fake_webview}):
            api = desktop.ClientApi()
            self.assertEqual(api.pick_directory(), folder)

    def test_acceptance_rejects_non_directory_preset(self):
        import desktop
        fake_webview = types.SimpleNamespace(
            settings={}, FileDialog=types.SimpleNamespace(FOLDER=2),
            create_file_dialog=lambda *a, **k: self.fail('验收模式不应弹原生目录框'))
        with patch.dict(os.environ, {'R2V_ACCEPTANCE_PICK_DIR': '/no/such/dir/pearcy'}), \
             patch.object(sys, 'argv', ['desktop.py', '--acceptance-plan', 'x.json']), \
             patch.dict(sys.modules, {'webview': fake_webview}):
            api = desktop.ClientApi()
            self.assertIsNone(api.pick_directory())


if __name__ == '__main__':
    unittest.main()
