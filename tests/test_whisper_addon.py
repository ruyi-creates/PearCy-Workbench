"""测试 Whisper 离线扩展包管理（intake/whisper_addon.py）与发给AI.txt联动。"""
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

from intake import ai_handoff, whisper_addon


class WhisperAddonTests(unittest.TestCase):
    def test_not_installed_and_zip_slip_blocked_and_valid_install_and_transcribe(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_data = Path(tmp) / 'data'
            fake_data.mkdir()
            with mock.patch.object(whisper_addon.client_paths, 'data_dir', return_value=fake_data):
                # 1. 未安装
                st0 = whisper_addon.find_whisper()
                self.assertFalse(st0['installed'])

                # 2. Zip Slip 拦截
                bad_zip = Path(tmp) / 'bad.zip'
                with zipfile.ZipFile(bad_zip, 'w') as zf:
                    zf.writestr('../escape.txt', 'evil')
                with self.assertRaises(ValueError):
                    whisper_addon.install_addon_zip(bad_zip)

                # 3. 合法扩展包安装
                good_zip = Path(tmp) / 'PearCy-Whisper-test.zip'
                with zipfile.ZipFile(good_zip, 'w') as zf:
                    zf.writestr('whisper-cli', '#!/bin/sh\necho ok\n')
                    zf.writestr('ggml-base.bin', b'0' * (1024 * 1024 + 64))
                st1 = whisper_addon.install_addon_zip(good_zip)
                self.assertTrue(st1['installed'])
                self.assertEqual(st1['model_name'], 'ggml-base.bin')

                # 4. 离线转写并联动写入 发给AI.txt
                tdir = Path(tmp) / 'S1'
                (tdir / '视频分析').mkdir(parents=True)
                wav = tdir / '视频分析' / '音轨.wav'
                wav.write_bytes(b'RIFF' + b'\x00' * 100)
                fake_proc = mock.Mock(
                    returncode=0,
                    stdout='[00:00:00.000 --> 00:00:03.000] 你好，世界。'.encode('utf-8'),
                    stderr=b'whisper_full_with_state: auto-detected language: zh (p = 0.99)\n',
                )
                with mock.patch('intake.whisper_addon.subprocess.run', return_value=fake_proc):
                    res = whisper_addon.transcribe_wav(wav, tdir / '视频分析' / '音轨转写.txt')
                self.assertEqual(res['status'], 'ready')
                self.assertEqual(res['language'], 'zh')
                tr_txt = (tdir / '视频分析' / '音轨转写.txt').read_text(encoding='utf-8')
                self.assertIn('你好，世界。', tr_txt)

                task = {'sample_id': 'S1', 'row': '5', 'project': 'r2v', 'folder_name': 'S1', 'assets': []}
                handoff = ai_handoff.write_ai_handoff(task, tmp)
                h_txt = Path(handoff).read_text(encoding='utf-8')
                self.assertIn('## 离线台词转写（视频分析/音轨转写.txt）', h_txt)
                self.assertIn('你好，世界。', h_txt)


if __name__ == '__main__':
    unittest.main()
