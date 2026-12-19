"""DL-01 诊断契约（后端一半）：动作留痕与 worker 状态必须是真实可观测值。

注意：本文件只覆盖"后端提供了什么"。前端是否真的把字段导出，
由 tests/acceptance_dl01_export.mjs 在真实页面里执行 downloadDiagnosticSummary() 证明。
两者都通过，才说明失败现场能被复核；**仍不代表 DL-01 已修复**。
"""
import threading
import time
import unittest

from intake.review_ui import ReviewMixin


class _Worker:
    name = 'r2v-download'

    def __init__(self, alive):
        self._alive = alive

    def is_alive(self):
        return self._alive


class _Host(ReviewMixin):
    _record_action = ReviewMixin._record_action
    _worker_state = ReviewMixin._worker_state


class ActionLogTests(unittest.TestCase):
    def setUp(self):
        self.host = _Host()

    def test_start_failure_lands_in_both_slots(self):
        self.host._record_action('start', False, '下载器未就绪：缺少登录态')
        self.assertEqual(self.host._last_action['action'], 'start')
        self.assertFalse(self.host._last_action['ok'])
        self.assertIn('登录态', self.host._last_action['message'])
        self.assertEqual(self.host._start_response, self.host._last_action)

    def test_other_actions_do_not_overwrite_start_response(self):
        self.host._record_action('start', True, '已启动')
        first = dict(self.host._start_response)
        # 只有 start/stop/ingest 会占用 last_action，普通保存不该把下载现场冲掉。
        self.host._record_action('save_sections', True, '已保存')
        self.assertEqual(self.host._last_action['action'], 'start')
        self.host._record_action('stop', False, '用户中止')
        self.assertEqual(self.host._last_action['action'], 'stop')
        self.assertEqual(self.host._start_response, first, 'start_response 只记 start 的真实返回')

    def test_log_keeps_only_recent_entries(self):
        for index in range(30):
            self.host._record_action('save_sections', True, '第%d次' % index)
        self.assertEqual(len(self.host._action_log), 20)
        self.assertEqual(self.host._action_log[-1]['message'], '第29次')

    def test_message_truncated_not_dropped(self):
        self.host._record_action('ingest', False, 'x' * 5000)
        self.assertEqual(len(self.host._last_action['message']), 600)

    def test_entry_has_wall_clock(self):
        self.host._record_action('start', True, 'ok')
        stamp = self.host._last_action['at']
        self.assertRegex(stamp, r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$')
        # 时间戳必须接近现在，避免"记录了但时间是假的"
        self.assertLess(abs(time.mktime(time.strptime(stamp, '%Y-%m-%d %H:%M:%S')) - time.time()), 120)


class WorkerStateTests(unittest.TestCase):
    def test_without_worker(self):
        state = _Host()._worker_state()
        self.assertEqual(set(state), {'created', 'thread_name', 'alive', 'done',
                                      'downloader', 'stop_requested', 'last_error'})
        self.assertFalse(state['created'])
        self.assertFalse(state['alive'])
        self.assertTrue(state['done'])

    def test_running_worker(self):
        host = _Host()
        host.worker = _Worker(True)
        host.worker_done = False
        host.downloader = object()
        state = host._worker_state()
        self.assertTrue(state['created'])
        self.assertTrue(state['alive'])
        self.assertFalse(state['done'])
        self.assertTrue(state['downloader'])
        self.assertEqual(state['thread_name'], 'r2v-download')

    def test_finished_worker_with_error(self):
        host = _Host()
        host.worker = _Worker(False)
        host.worker_done = True
        host._review_download_error = 'HTTP 403 Forbidden'
        state = host._worker_state()
        self.assertFalse(state['alive'])
        self.assertTrue(state['done'])
        self.assertIn('403', state['last_error'])

    def test_real_thread_reports_alive(self):
        host = _Host()
        done = threading.Event()
        host.worker = threading.Thread(target=done.wait, name='r2v-download')
        host.worker.daemon = True
        host.worker.start()
        try:
            self.assertTrue(host._worker_state()['alive'])
        finally:
            done.set()
            host.worker.join(2)
        self.assertFalse(host._worker_state()['alive'])


if __name__ == '__main__':
    unittest.main()
