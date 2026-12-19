import tempfile
import unittest
from types import SimpleNamespace
from intake.review_ui import ReviewMixin
from intake.identity import check_batch_conflicts


class DownloadConflictTests(unittest.TestCase):
    def test_revised_history_does_not_block_unrelated_download(self):
        class Tool(ReviewMixin):
            def _review_download_busy(self):
                return getattr(self, 'started', False)

            def _start_intake(self, confirm_unbound=True):
                self.started = True

        with tempfile.TemporaryDirectory() as output:
            tool = Tool()
            tool.out_entry = SimpleNamespace(get=lambda: output)
            tool.tasks = [
                {'sample_id': 'old', 'original_row': 186, 'task_uid': 'a',
                 'machine_annotation': 'old', 'assets': []},
                {'sample_id': 'old', 'original_row': 23, 'task_uid': 'b',
                 'machine_annotation': 'revised', 'assets': []},
                {'sample_id': 'current', 'original_row': 343, 'task_uid': 'c', 'assets': []},
            ]
            self.assertTrue(any(i['severity'] == 'block' for i in check_batch_conflicts(tool.tasks)))
            self.assertIn('已开始抓取', tool._review_download_control('start'))
            self.assertTrue(tool.started)
