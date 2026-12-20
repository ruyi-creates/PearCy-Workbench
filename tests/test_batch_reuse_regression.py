import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from intake import asset_reuse, identity, resume
from intake.model import ROLE_IMAGE, ST_DECODED, ST_DOWNLOADED
from intake.state import BatchState


class FakeEntry:
    def __init__(self, value=''):
        self.value = value

    def get(self):
        return self.value

    def configure(self, **_kwargs):
        pass

    def delete(self, *_args):
        self.value = ''

    def insert(self, _index, text):
        self.value = str(text)


class FakeProgress:
    def __init__(self):
        self.config = {}

    def configure(self, **kwargs):
        self.config.update(kwargs)


class BatchReuseRegressionTests(unittest.TestCase):
    def setUp(self):
        self._tools = []
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._prev_client_data = os.environ.get('R2V_CLIENT_DATA')
        self.client_data = self.root / 'client_data'
        self.client_data.mkdir(parents=True, exist_ok=True)
        os.environ['R2V_CLIENT_DATA'] = str(self.client_data)

    def tearDown(self):
        for tool in self._tools:
            if getattr(tool, 'logger', None) is not None:
                try:
                    tool.logger.close()
                except Exception:
                    pass
        if self._prev_client_data is None:
            os.environ.pop('R2V_CLIENT_DATA', None)
        else:
            os.environ['R2V_CLIENT_DATA'] = self._prev_client_data
        self._tmp.cleanup()

    def _make_task(self, uid, row, sample_id, filename, url):
        task = {
            'task_uid': uid,
            'original_row': row,
            'sample_id': sample_id,
            'project': 'r2v',
            'task_status': 'active',
            'assets': [{
                'role': ROLE_IMAGE,
                'index': 1,
                'url': url,
                'original_filename': filename,
            }],
        }
        task['folder'] = identity.folder_name(task)
        return task

    def _build_stub_app(self, out_root):
        import sys
        import types
        injected = []
        try:
            import tkinter  # noqa: F401
        except ModuleNotFoundError:
            tk_stub = types.ModuleType('tkinter')
            tk_stub.NORMAL = 'normal'
            tk_stub.DISABLED = 'disabled'
            tk_stub.END = 'end'
            tk_stub.BOTH = 'both'
            tk_stub.X = 'x'
            tk_stub.Y = 'y'
            tk_stub.LEFT = 'left'
            tk_stub.RIGHT = 'right'
            tk_stub.TOP = 'top'
            tk_stub.BOTTOM = 'bottom'
            tk_stub.HORIZONTAL = 'horizontal'
            tk_stub.VERTICAL = 'vertical'
            tk_stub.CENTER = 'center'
            tk_stub.W = 'w'
            tk_stub.E = 'e'
            tk_stub.FLAT = 'flat'
            tk_stub.WORD = 'word'
            tk_stub.TclError = RuntimeError
            tk_stub.filedialog = types.ModuleType('tkinter.filedialog')
            tk_stub.messagebox = types.ModuleType('tkinter.messagebox')
            tk_stub.ttk = types.ModuleType('tkinter.ttk')
            for mod_name, mod_obj in (
                ('tkinter', tk_stub),
                ('tkinter.filedialog', tk_stub.filedialog),
                ('tkinter.messagebox', tk_stub.messagebox),
                ('tkinter.ttk', tk_stub.ttk),
            ):
                sys.modules[mod_name] = mod_obj
                injected.append(mod_name)
        try:
            import app as app_mod
        finally:
            for mod_name in injected:
                sys.modules.pop(mod_name, None)
        tool = app_mod.App.__new__(app_mod.App)
        tool.config = {'output_root': str(out_root)}
        tool.tasks = []
        tool.state = None
        tool.downloader = None
        tool.worker = None
        tool.worker_done = True
        tool.logger = None
        tool.notes = []
        tool.current_batch_dir = None
        tool.total_files = 0
        tool.done_files = 0
        tool.out_entry = FakeEntry(str(out_root))
        tool.progress = FakeProgress()
        tool.progress_label = FakeProgress()
        tool._rebuild_list = lambda: None
        tool._set_status = lambda *_a, **_kw: None
        self._tools.append(tool)
        return tool

    def test_subfolder_restored_batch_reused_in_place_without_redownloading_old_tasks(self):
        outer_root = self.root / 'R2V素材'
        sub_batch = outer_root / '子项目分类' / 'R2V任务_20261208_120000'
        sub_batch.mkdir(parents=True)

        old_task = self._make_task(
            'old111222333', 50, 'sample-old', 'old.png', 'http://offline.example.invalid/old.png'
        )
        st = BatchState(sub_batch, batch_id='20261208_120000')
        st.register_task(old_task)
        old_attach = sub_batch / st.task_dirname(old_task) / '附件'
        old_attach.mkdir(parents=True)
        payload = b'\x89PNG\r\n\x1a\nOLD_ASSET_BYTES'
        old_file = old_attach / 'old.png'
        old_file.write_bytes(payload)
        st.update_asset_record(old_task, old_task['assets'][0], {
            'download_status': ST_DOWNLOADED,
            'validation_status': ST_DECODED,
            'bytes': len(payload),
            'sha256': hashlib.sha256(payload).hexdigest(),
            'relative_path': os.path.relpath(old_file, sub_batch),
            'error': None,
        })
        st.save()

        new_task = self._make_task(
            'new444555666', 47, 'sample-new', 'new.png', 'http://live.example.invalid/new.png'
        )

        # Simulate stale outer_root in out_entry while current_batch_dir is inside subfolder
        tool = self._build_stub_app(outer_root)
        tool.current_batch_dir = str(sub_batch)
        tool.state = st
        tool.tasks = [old_task, new_task]

        scheduled = []
        tool._run_downloader = lambda only_failed, tasks_override=None: scheduled.append(
            (only_failed, [t['task_uid'] for t in (tasks_override or [])])
        )

        with mock.patch('app.save_config'):
            tool._start_intake(confirm_unbound=False)

        self.assertEqual(Path(tool.current_batch_dir).resolve(), sub_batch.resolve())
        self.assertEqual(Path(tool.out_entry.get()).resolve(), sub_batch.parent.resolve())
        self.assertEqual(
            tool.state.real_status(old_task, old_task['assets'][0]),
            ST_DOWNLOADED,
        )
        # Only the newly added task is scheduled for download; old task is untouched
        self.assertEqual(scheduled, [(False, ['new444555666'])])

    def test_explicit_output_dir_switch_carries_over_downloaded_files_and_quality_docs(self):
        old_parent = self.root / 'OldRoot'
        old_batch = old_parent / 'R2V任务_20261208_120000'
        old_batch.mkdir(parents=True)

        old_task = self._make_task(
            'old111222333', 63, 'sample-63', 'keep.png', 'http://offline.example.invalid/keep.png'
        )
        st = BatchState(old_batch, batch_id='20261208_120000')
        st.register_task(old_task)
        old_attach = old_batch / st.task_dirname(old_task) / '附件'
        old_attach.mkdir(parents=True)
        payload = b'\x89PNG\r\n\x1a\nKEEP_BYTES'
        old_file = old_attach / 'keep.png'
        old_file.write_bytes(payload)
        st.update_asset_record(old_task, old_task['assets'][0], {
            'download_status': ST_DOWNLOADED,
            'validation_status': ST_DECODED,
            'bytes': len(payload),
            'sha256': hashlib.sha256(payload).hexdigest(),
            'relative_path': os.path.relpath(old_file, old_batch),
            'error': None,
        })
        st.save()
        quality_doc = {'u:old111222333': {'opinion': '保留质检意见'}}
        (old_batch / '_r2v_quality_documents.json').write_text(
            json.dumps(quality_doc, ensure_ascii=False), encoding='utf-8'
        )

        new_parent = self.root / 'NewRoot'
        new_parent.mkdir(parents=True)
        new_task = self._make_task(
            'new777888999', 48, 'sample-48', 'fresh.png', 'http://live.example.invalid/fresh.png'
        )

        tool = self._build_stub_app(old_parent)
        tool.current_batch_dir = str(old_batch)
        tool.state = st
        tool.tasks = [old_task, new_task]

        scheduled = []
        tool._run_downloader = lambda only_failed, tasks_override=None: scheduled.append(
            [t['task_uid'] for t in (tasks_override or [])]
        )

        with mock.patch('app.save_config'):
            tool._choose_dir(str(new_parent))
            tool._start_intake(confirm_unbound=False)

        new_batch = Path(tool.current_batch_dir)
        self.assertEqual(new_batch.parent.resolve(), new_parent.resolve())
        self.assertEqual(
            tool.state.real_status(old_task, old_task['assets'][0]),
            ST_DOWNLOADED,
        )
        carried_qd = json.loads((new_batch / '_r2v_quality_documents.json').read_text(encoding='utf-8'))
        self.assertEqual(carried_qd, quality_doc)
        self.assertEqual(scheduled, [['new777888999']])

    def test_resume_reconnect_syncs_out_entry_to_batch_parent(self):
        sub_batch = self.root / 'R2V素材' / '分类A' / 'R2V任务_20261208_120000'
        sub_batch.mkdir(parents=True)
        task = self._make_task('u123456789ab', 10, 's10', 'a.png', 'http://example.invalid/a.png')
        st = BatchState(sub_batch, batch_id='20261208_120000')
        st.register_task(task)
        st.save()

        cache_dir = self.client_data / 'resume-batches' / 'abcdef1234567890abcd'
        cache_dir.mkdir(parents=True)
        (cache_dir / '_r2v_batch_state.json').write_text(
            (sub_batch / '_r2v_batch_state.json').read_text(encoding='utf-8'),
            encoding='utf-8',
        )
        (self.client_data / 'resume-index.json').write_text(
            json.dumps({'batch': str(sub_batch), 'cache': str(cache_dir), 'selected': None}),
            encoding='utf-8',
        )

        tool = self._build_stub_app(self.root / 'R2V素材')
        tool.current_batch_dir = str(cache_dir)
        tool.state = BatchState.load(cache_dir)
        resume.reconnect(tool, str(sub_batch))

        self.assertEqual(Path(tool.current_batch_dir).resolve(), sub_batch.resolve())
        self.assertEqual(Path(tool.out_entry.get()).resolve(), sub_batch.parent.resolve())
        self.assertEqual(Path(tool.config['output_root']).resolve(), sub_batch.parent.resolve())

    def test_asset_reuse_discovers_nested_subfolder_batches(self):
        outer = self.root / 'R2V素材'
        nested_batch = outer / '4.7.8作业' / 'R2V任务_20261208_130141'
        nested_batch.mkdir(parents=True)
        task = self._make_task('u99988877766', 254, 's254', 'nested.png', 'http://example.invalid/nested.png')
        st = BatchState(nested_batch, batch_id='20261208_130141')
        st.register_task(task)
        attach = nested_batch / st.task_dirname(task) / '附件'
        attach.mkdir(parents=True)
        body = b'\x89PNG\r\n\x1a\nNESTED'
        sha = hashlib.sha256(body).hexdigest()
        f = attach / 'nested.png'
        f.write_bytes(body)
        st.update_asset_record(task, task['assets'][0], {
            'download_status': ST_DOWNLOADED,
            'sha256': sha,
            'relative_path': os.path.relpath(f, nested_batch),
        })
        st.save()

        locked = outer / 'unreadable_dir'
        locked.mkdir(parents=True)
        os.chmod(locked, 0)
        try:
            idx = asset_reuse.build_index(outer)
        finally:
            os.chmod(locked, 0o700)
        self.assertIn('nested.png', idx)
        self.assertEqual(idx['nested.png'][0][1], sha)


if __name__ == '__main__':
    unittest.main()
