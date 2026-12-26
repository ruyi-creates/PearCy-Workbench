"""测试本地媒体预处理流水线（intake/video_analysis.py）与发给AI.txt联动。"""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from intake import ai_handoff, video_analysis


class VideoAnalysisTests(unittest.TestCase):
    def test_no_target_video_graceful(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / 'T1'
            tdir.mkdir()
            res = video_analysis.analyze_task_video({'sample_id': 'T1', 'assets': []}, tdir)
            self.assertEqual(res['status'], 'no_target_video')

    def test_no_ffmpeg_graceful_degradation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / 'T2'
            tdir.mkdir()
            vid = tdir / 'target.mp4'
            vid.write_bytes(b'fake-mp4')
            task = {
                'sample_id': 'T2',
                'assets': [{'role': 'target_video', 'index': 1, 'path': str(vid)}],
            }
            with mock.patch.object(video_analysis, '_find_ffmpeg', return_value=None):
                res = video_analysis.analyze_task_video(task, tdir)
            self.assertEqual(res['status'], 'no_ffmpeg')
            self.assertTrue((tdir / '视频分析' / '切镜时间.json').is_file())

    def test_corrupt_video_graceful_degradation(self):
        if not video_analysis._find_ffmpeg() or not video_analysis._find_ffprobe():
            self.skipTest('ffmpeg/ffprobe not installed')
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / 'T3'
            tdir.mkdir()
            vid = tdir / 'bad.mp4'
            vid.write_bytes(b'not-a-valid-video-stream')
            task = {
                'sample_id': 'T3',
                'assets': [{'role': 'target_video', 'index': 1, 'path': str(vid)}],
            }
            res = video_analysis.analyze_task_video(task, tdir)
            self.assertEqual(res['status'], 'probe_failed')

    def test_full_pipeline_cache_and_handoff_and_no_audio(self):
        ffmpeg = video_analysis._find_ffmpeg()
        ffprobe = video_analysis._find_ffprobe()
        if not ffmpeg or not ffprobe:
            self.skipTest('ffmpeg/ffprobe not installed')

        with tempfile.TemporaryDirectory() as tmp:
            # 1) 带音轨的 2 秒双色切换视频
            tdir = Path(tmp) / 'S1'
            tdir.mkdir()
            vid = tdir / 'target.mp4'
            cmd = [
                ffmpeg, '-hide_banner', '-y',
                '-f', 'lavfi', '-i', 'color=c=red:s=320x180:d=1',
                '-f', 'lavfi', '-i', 'color=c=blue:s=320x180:d=1',
                '-f', 'lavfi', '-i', 'sine=frequency=440:duration=2',
                '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]',
                '-map', '[v]', '-map', '2:a',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
                str(vid),
            ]
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
            if proc.returncode != 0:
                self.skipTest('ffmpeg libx264/aac unavailable in test env')

            task = {
                'sample_id': 'S1', 'row': '8', 'project': 'r2v', 'folder_name': 'S1',
                'assets': [{'role': 'target_video', 'index': 1, 'path': str(vid)}],
            }
            res = video_analysis.analyze_task_video(task, tdir)
            self.assertEqual(res['status'], 'ready')
            self.assertTrue(res['has_audio'])
            self.assertGreaterEqual(res['duration'], 1.5)
            self.assertTrue(any(0.8 <= c <= 1.2 for c in (res.get('cuts') or [])), f"expected ~1.0s cut in {res.get('cuts')}")
            self.assertTrue((tdir / '视频分析' / '切镜时间.json').is_file())
            self.assertTrue((tdir / '视频分析' / '全片总览_1fps.jpg').is_file())
            self.assertTrue((tdir / '视频分析' / '音轨.wav').is_file())

            # 第二次应命中缓存，不再调用 probe_video
            with mock.patch.object(video_analysis, 'probe_video', side_effect=AssertionError('should use cache')):
                cached = video_analysis.analyze_task_video(task, tdir)
            self.assertEqual(cached['status'], 'ready')

            # 按需生成 3fps 细查帧（仍命中外层缓存，只补抽 3fps）
            with mock.patch.object(video_analysis, 'probe_video', side_effect=AssertionError('should reuse cache')):
                res_fine = video_analysis.analyze_task_video(task, tdir, include_fine_3fps=True)
            fine_files = list((tdir / '视频分析' / '全片细查_3fps').glob('*.jpg'))
            self.assertGreaterEqual(len(fine_files), 3)
            self.assertGreaterEqual((res_fine.get('fine_3fps') or {}).get('frames', 0), 3)

            # 联动 发给AI.txt
            handoff_path = ai_handoff.write_ai_handoff(task, tmp)
            txt = Path(handoff_path).read_text(encoding='utf-8')
            self.assertIn('## 视频分析缓存（视频分析/）', txt)
            self.assertIn('视频分析/全片总览_1fps.jpg', txt)
            self.assertIn('视频分析/音轨.wav', txt)
            self.assertIn('视频分析/全片细查_3fps/', txt)

            # 2) 无音轨视频：跳过音轨.wav，不报错
            tdir2 = Path(tmp) / 'S2'
            tdir2.mkdir()
            vid2 = tdir2 / 'silent.mp4'
            cmd2 = [
                ffmpeg, '-hide_banner', '-y',
                '-f', 'lavfi', '-i', 'color=c=green:s=160x120:d=1',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(vid2),
            ]
            subprocess.run(cmd2, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=True)
            task2 = {
                'sample_id': 'S2', 'assets': [{'role': 'target_video', 'index': 1, 'path': str(vid2)}],
            }
            res2 = video_analysis.analyze_task_video(task2, tdir2)
            self.assertEqual(res2['status'], 'ready')
            self.assertFalse(res2['has_audio'])
            self.assertIsNone(res2['audio_wav'])
            self.assertFalse((tdir2 / '视频分析' / '音轨.wav').exists())


if __name__ == '__main__':
    unittest.main()
