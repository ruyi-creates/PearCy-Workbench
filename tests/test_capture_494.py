"""4.9.4 真实作业表抓取与不可下载链接防瘫痪回归测试。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from intake import download, parser, r2v_core, r2v_ingest, review_ui, state, t2v_semantic


R2V_1_HEAD = (
    '样本ID\t任务类型\t目标视频\t来源池\t时长（秒）\t素材数（图/视/音）\t'
    '参考图片1\t参考图片2\t参考图片3\t参考图片4\t参考图片5\t参考图片6\t'
    '参考图片7\t参考图片8\t参考图片9\t参考图片10\t参考图片11\t参考图片12\t参考图片13\t'
    '参考视频1\t参考视频2\t参考视频3\t参考视频4\t参考音频1\t提示【回扫结果】\t\t'
    '是否有严重AI异常感\t视频标注员\t标注状态\t质检备注\t质检人\t质检是否合格\t'
    '首轮打分\t是否返修完成\t返修人\t音频回扫\t严重问题\t轻微问题\t格式问题'
)
R2V_1_ROW = (
    'mu0db84785\t延长/切镜后延长\t'
    'https://media-cdn.example.invalid/video_data/demo_batch_a/r2v/music_v1020/media/mu0db84785_target_video_01.mp4\t'
    '77w\t6.67 实测\t0/1/0\t\t\t\t\t\t\t\t\t\t\t\t\t\t'
    'https://media-cdn.example.invalid/video_data/demo_batch_a/r2v/music_v1020/media/mu0db84785_reference_video_01.mp4\t'
    '\t\t\t\t"## 提示\n参考<视频1>的造型"\t'
    '"## 任务类型\n人物参考\n\n## 输入描述\n<视频1>：古装场景中测试内容很长很长\n\n## 基调\n古风短剧\n\n## 自然指令\n0-6秒，测试自然指令"\t'
    '\t【67\t已完成\t"1.格式有问题"\t彭佳怡\t是\t1\t是\t黎以欣\tzyt\t【自然指令】严重问题很长很长很长很长很长很长很长\t\t'
)

R2V_2_HEAD = (
    ' \t"参考素材\n"\t参考素材\t参考素材\t目标视频\t题目信息\t题目信息\t题目信息\t题目信息\t题目信息\t题目信息\t'
    + '\t'.join(['机器标注参考 (gemini-4)'] * 11) + '\t原始文本\t\t标注\t标注\t质检\t质检\t质检\t质检管理\t回扫总结问题备注\t'
    '二审\t二审\t二审\t质检管理\t质检管理\t音频标注\t音频标注\t音频质检管理\t音频质检管理\t音频质检管理\t人工标注\t验收\t验收是否通过'
)
R2V_2_ROW = (
    'XH_gcbfJ0yeb3c_cut_000008_tn_000007\t'
    '"https://media-cdn.example.invalid/video_data/demo_batch_b/sample_data_prep/specialists_1k_20261117/references/multi_subject_1k/reference_20w/XH_gcbfJ0yeb3c_cut_000008_tn_000007-33f1b98f494213ee/image_1_5f95fcfa5d49bc7aab78.jpg\n'
    'https://media-cdn.example.invalid/video_data/demo_batch_b/sample_data_prep/specialists_1k_20261117/references/multi_subject_1k/reference_20w/XH_gcbfJ0yeb3c_cut_000008_tn_000007-33f1b98f494213ee/image_3_4767aabf725512b7e399.jpg"\t'
    '\t\thttps://media-cdn.example.invalid/video_data/demo_batch_b/sample_data_prep/specialists_1k_20261117/targets/multi_subject_1k/reference_20w/XH_gcbfJ0yeb3c_cut_000008_tn_000007/36d3edd92bbcefd72e0398595d290b126763cdc87332e07abb87824c177c147d.mp4'
    + '\t' * 18 +
    '"## 任务类型\n人物参考\n\n## 输入描述\n<图片1>：一稿描述很长很长很长\n\n## 基调\n写实\n\n## 自然指令\n0-3秒，一稿"\t'
    '"## 任务类型\n人物参考\n\n## 输入描述\n<图片1>：二稿描述很长很长很长\n\n## 基调\n写实\n\n## 自然指令\n0-3秒，二稿"\t'
    '张媛媛\t已完成\t\t通过\t彭汝毅\t2'
)

T2V_1_HEAD = (
    'boss\t最终-切片\tlevel1\tlevel2\t名称\ttime\tCaption V2\t'
    '基调v2\t场景v2\t主体v2\t画面元素v2\t总结v2\t自然指令v2\t'
    '标注人\t视频标注状态\t返修状态\t驳回理由\t回扫\t回扫状态\t'
    '一审\t视频审核状态（一审）\t复核结果（一审）\t质检意见\t'
    '二审\t视频审核状态（二审）\t复核结果（二审）\t质检意见\t'
    '三审\t视频审核状态（三审）\t复核结果（三审）\t质检意见\t'
    '音频标注人\t音频标注状态\t音频返修状态\t音频回扫人\t音频回扫状态\t音频质检人\t审核状态\t质检备注\t音频验收\t验收是否通过'
)
T2V_1_ROW = (
    'http://vision-oss.example.invalid/media-raw/demo-delivery-GUVP9D/demoVideoTokena4c125f5eb.mp4\t'
    '目中无人2.mp4\t冷兵器战\t冷兵器-短兵器\t目中无人2\t29s\t'
    '"## 基调\n古装武侠\n\n## 场景\n<场景1>：木质建筑室内\n\n## 主体\n<主体1>：刀客\n\n## 画面元素\n无。\n\n## 总结\n刀客反击。\n\n## 自然指令\n0-5秒，测试机标"\t'
    '紧张凌厉的国产古装武侠片《目中无人2》片段。\t<场景1>：昏暗室内。\t<主体1>：谢苗饰演的成瞎子。\t画面上下有黑色电影遮幅。\t<主体1>击倒围攻者。\t0-6秒，镜头切换，展现决斗。'
    '\t余姿壹\t已完成\t\t驳回理由\t刘梦竹\t完成\t胡志娟\t一审驳回\t\t一审意见\t\t\t\t\t\t\t\t\t王嘉翊\t已完成\t\t\t\t白露\t质检通过\t音频备注\t\t'
)

T2V_2_HEAD = (
    '\tImage\t人物IP\tboss链接\t最终-video\tGemini4 Argon Agentic｜中文 V2 Caption\t'
    '基调v2\t场景v2\t主体v2\t画面元素v2\t总结v2\t自然指令v2\t'
    '标注人\t视频标注状态\t返修状态\t驳回理由\t'
    '一审\t视频审核状态（一审）\t复核结果（一审）\t质检意见\t'
    '二审\t视频审核状态（二审）\t复核结果（二审）\t质检意见\t'
    '三审\t视频审核状态（三审）\t复核结果（三审）\t质检意见\t'
    '音频标注人\t音频标注状态\t音频返修状态\t音频质检人\t审核状态\t质检备注\t验收\t验收是否通过'
)
T2V_2_ROW = (
    '汪汪队立大功\t\t阿奇\t'
    'http://vision-oss.example.invalid/media-raw/demo-delivery-1113/6DZrJT/demoVideoToken74ef13dd8b.mp4\t'
    '汪汪队立大功-01.mp4\t'
    '"## 基调\n三维动画\n\n## 场景\n<场景1>：乡间道路\n\n## 主体\n<主体1>：威力阿奇\n\n## 画面元素\n无。\n\n## 总结\n拦车追击。\n\n## 自然指令\n0-7秒，俯拍中景"\t'
    '3DQ版卡通CG动画《汪汪队立大功》片段。\t<场景1>：白天乡间道路。\t<主体1>：威力阿奇。\t无。\t在<场景1>中追击。\t0-26秒，镜头多次切换，第1秒刹车。'
    '\t刘诗颖\t已完成\t\t\t李沛龙\t一审完成\t\t一审意见\t陈虹妤\t二审完成\t\t二审意见\t孙小雪\t三审完成\t\t三审意见\t苏北\t已完成\t\t张中原\t质检完成\t无问题\t是\t音频备注'
)


class Capture494Tests(unittest.TestCase):
    def test_r2v_case_1_with_and_without_header(self):
        for txt in (R2V_1_HEAD + '\n' + R2V_1_ROW, R2V_1_ROW):
            self.assertEqual(t2v_semantic.analyze(parser._split_rows_tsv(txt))['kind'], 'not_t2v')
            parsed = r2v_core.parse_tasks(txt)
            task = r2v_ingest.build_task(parsed['tasks'][0])
            self.assertEqual(task['sample_id'], 'mu0db84785')
            roles = {(a['role'], a['index']) for a in task['assets']}
            self.assertEqual(roles, {('reference_video', 1), ('target_video', 1)})
            self.assertIn('古风短剧', task['machine_annotation'])
            self.assertEqual(task['existing_caption'], '')

    def test_r2v_case_2_long_id_and_mid_number(self):
        for txt in (R2V_2_HEAD + '\n' + R2V_2_ROW, R2V_2_ROW):
            self.assertEqual(t2v_semantic.analyze(parser._split_rows_tsv(txt))['kind'], 'not_t2v')
            parsed = r2v_core.parse_tasks(txt)
            task = r2v_ingest.build_task(parsed['tasks'][0])
            self.assertEqual(task['sample_id'], 'XH_gcbfJ0yeb3c_cut_000008_tn_000007')
            imgs = sorted(a['index'] for a in task['assets'] if a['role'] == 'reference_image')
            self.assertEqual(imgs, [1, 3])
            self.assertIn('一稿描述', task['machine_annotation'])
            self.assertIn('二稿描述', task['existing_caption'])

    def test_r2v_pure_hash_urls_auto_classified(self):
        row = (
            'b4b45ccef939679aa71485aca9ae7550046b3457a75af729adc5d086dcbf943f\t'
            '"https://x.test/human_1201/videos/38e4972a10e69b51dd138b7dcf21930fc4f4b87ca2fa91e0b47b55e86af81e2f.png\n'
            'https://x.test/human_1201/videos/c7370d79ef0f12fd45a203f4ab6644b74d97d6d81fb09cd9b4da1e61ebe4f8e0.jpg"\t'
            'https://x.test/human_1201/videos/83a4a474a61793530927029ae945fa95c376bd4618e4a239d2f45028a1a49bae.mp3\t'
            'https://x.test/human_1201/videos/6fbe53ac2ce7f10ca67df763c020695db044bb7e0c19af9ff6767d219d1cfb40.mov\t'
            '"## 任务类型\n人物参考\n\n## 输入描述\n<图片1>：纯哈希表一稿内容\n\n## 基调\n写实\n\n## 自然指令\n0-5秒，测试"'
        )
        task = r2v_ingest.build_task(r2v_core.parse_tasks(row)['tasks'][0])
        self.assertEqual(task['sample_id'], 'b4b45ccef939679aa71485aca9ae7550046b3457a75af729adc5d086dcbf943f')
        by_role = {}
        for a in task['assets']:
            by_role.setdefault(a['role'], []).append(a['index'])
        self.assertEqual(by_role, {'reference_image': [1, 2], 'reference_audio': [1], 'target_video': [1]})

    def test_t2v_case_1_and_2_with_and_without_header_drop_multi_opinion(self):
        cases = [
            (T2V_1_HEAD + '\n' + T2V_1_ROW, '目中无人2.mp4', '古装武侠', '谢苗饰演的成瞎子'),
            (T2V_1_ROW, '目中无人2.mp4', '古装武侠', '谢苗饰演的成瞎子'),
            (T2V_2_HEAD + '\n' + T2V_2_ROW, '汪汪队立大功-01.mp4', '三维动画', '威力阿奇'),
            (T2V_2_ROW, '汪汪队立大功-01.mp4', '三维动画', '威力阿奇'),
        ]
        for txt, expected_id, expected_v1_tone, expected_v2_subj in cases:
            tasks, _ = parser.parse_table_text(txt)
            self.assertEqual(len(tasks), 1)
            task = tasks[0]
            self.assertEqual(task['project'], 't2v')
            self.assertEqual(task['sample_id'], expected_id)
            self.assertEqual(len(task['assets']), 1)
            self.assertIn(expected_v1_tone, task['tv2_sections']['基调'])
            self.assertIn(expected_v2_subj, task['mark_c_sections']['主体'])
            self.assertEqual(task['t2v_quality_opinion'], '')

    def test_unreachable_host_fast_skips_batch_without_retrying(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st = state.BatchState(root)
            tasks = [
                {
                    'task_uid': f'u{i}', 'sample_id': f'sample-{i}.mp4', 'project': 't2v',
                    'assets': [{'role': 'target_video', 'index': 1,
                                'url': f'http://unreachable-intranet.invalid/v{i}.mp4',
                                'original_filename': f'v{i}.mp4'}],
                }
                for i in range(3)
            ]
            for t in tasks:
                st.register_task(t)
            dl = download.BatchDownloader(tasks, root, st, concurrency=1, max_attempts=3)
            calls = []

            def fake_fetch(task, asset, part, deadline):
                calls.append(asset['url'])
                raise download.TransferError('域名不可达', permanent=True, host_unreachable=True)

            with mock.patch.object(dl, '_fetch_isolated', side_effect=fake_fetch):
                summary = dl.run()
            self.assertEqual(summary['failed'], 3)
            # 同一不可达主机整批只尝试 1 次，其余 2 题 0ms 直接跳过。
            self.assertEqual(len(calls), 1)
            for t in tasks:
                rec = st.get_asset_record(t, t['assets'][0])
                self.assertTrue(rec.get('skip_download'))

    def test_live_host_is_never_blacklisted_by_transient_error(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st = state.BatchState(root)
            tasks = [
                {
                    'task_uid': f'live-{i}', 'sample_id': f'sample-live-{i}', 'project': 'r2v',
                    'assets': [{'role': 'reference_image', 'index': 1,
                                'url': f'https://cdn.example.test/img_{i}.png',
                                'original_filename': f'img_{i}.png'}],
                }
                for i in range(3)
            ]
            for t in tasks:
                st.register_task(t)
            dl = download.BatchDownloader(tasks, root, st, concurrency=1, max_attempts=1)
            calls = []

            def fake_fetch(task, asset, part, deadline):
                calls.append(asset['url'])
                if len(calls) == 2:
                    raise download.TransferError('临时网络抖动', permanent=True, host_unreachable=True)
                Image.new('RGB', (2, 2), color='red').save(part, 'PNG')
                size = Path(part).stat().st_size
                return {'complete': True, 'ok': True, 'bytes': size, 'total': size, 'content_type': 'image/png'}

            with mock.patch.object(dl, '_fetch_isolated', side_effect=fake_fetch):
                summary = dl.run()
            self.assertEqual(len(calls), 3)
            self.assertEqual(summary['ok'], 2)
            self.assertEqual(summary['failed'], 1)
            self.assertNotIn('cdn.example.test', dl._dead_hosts)
            self.assertFalse(st.get_asset_record(tasks[1], tasks[1]['assets'][0]).get('skip_download'))

    def test_unbound_tasks_do_not_block_review_download_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            class DummyTool(review_ui.ReviewMixin):
                pass

            tool = DummyTool()
            tool._transfer_busy = False
            tool._parse_running = False
            tool._parse_queue = []
            tool._review_stop_requested = False
            tool._review_download_error = ''
            tool._review_download_notice = ''
            tool.tasks = [{'task_uid': 'u1', 'sample_id': 'no-row-task', 'original_row': None, 'display_id': None, 'assets': []}]
            tool.out_entry = mock.Mock()
            tool.out_entry.get.return_value = tmp
            busy = [False]
            tool._review_download_busy = lambda: busy[0]
            started = []

            def fake_start(confirm_unbound=True):
                started.append(confirm_unbound)
                busy[0] = True

            tool._start_intake = fake_start
            msg = tool._review_download_control('start')
            self.assertIn('已开始抓取', msg)
            self.assertEqual(started, [False])

    def test_auto_skip_unreachable_host_exposes_diagnosis_and_host_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st = state.BatchState(root)
            tasks = [
                {
                    'task_uid': f'u_unreach_{i}', 'sample_id': f'sample-unreach-{i}', 'project': 'r2v',
                    'assets': [{'role': 'target_video', 'index': 1,
                                'url': f'http://intranet-only.example.co/v{i}.mp4',
                                'original_filename': f'v{i}.mp4'}],
                }
                for i in range(2)
            ]
            for t in tasks:
                st.register_task(t)
            dl = download.BatchDownloader(tasks, root, st, concurrency=1, max_attempts=1)

            def fake_fetch(task, asset, part, deadline):
                raise download.TransferError(
                    '无法连接主机（intranet-only.example.co，内网或域名不可达）；已自动跳过下载，不影响审稿，可直接拖入本地视频。',
                    permanent=True, host_unreachable=True)

            with mock.patch.object(dl, '_fetch_isolated', side_effect=fake_fetch):
                dl.run()

            for t in tasks:
                rec = st.get_asset_record(t, t['assets'][0])
                self.assertTrue(rec.get('skip_download'))
                self.assertTrue(rec.get('auto_skipped'))

            class DummyServer:
                def __init__(self):
                    self.published = None
                def publish(self, payload, files=None):
                    self.published = payload

            class DummyTool(review_ui.ReviewMixin):
                pass

            tool = DummyTool()
            tool.state = st
            tool.tasks = tasks
            tool.current_batch_dir = str(root)
            tool._review_server = DummyServer()
            tool._review_drafts = {}
            tool._review_sections = {}
            tool._review_section_runs = {}
            tool._review_markers = {}
            tool._review_download_error = ''
            tool._review_stop_requested = False
            tool._transfer_busy = False
            tool._parse_running = False
            tool._parse_queue = []
            tool._review_download_busy = lambda: False
            tool._asset_full_path = lambda task, asset: ''
            tool._task_dir = lambda task: str(root / st.task_dirname(task))
            tool._tag = lambda asset: '目标视频'
            tool._load_durations = lambda: {}
            tool._load_review_drafts = lambda: None
            tool._load_review_sections = lambda: None
            tool._load_review_section_runs = lambda: None
            tool._load_markers = lambda: None
            tool._load_view = lambda key: None
            tool._rebuild_list = lambda: None
            tool.select = lambda key: None
            tool._selected_task = lambda: tasks[0]
            tool.out_entry = mock.Mock()
            tool.out_entry.get.return_value = str(root)
            tool._publish_review(force=True)

            published_tasks = tool._review_server.published['tasks']
            self.assertEqual(published_tasks[0]['assets'][0]['status'], '主机不可达')
            self.assertTrue(published_tasks[0]['assets'][0]['auto_skipped'])
            self.assertEqual(published_tasks[0]['assets'][0]['host'], 'intranet-only.example.co')
            level, msg = tool._review_download_status(published_tasks)
            self.assertEqual(level, 'error')
            self.assertIn('intranet-only.example.co', msg)
            self.assertIn('主机不可达', msg)

    def test_retry_task_clears_auto_skip_and_falls_back_when_no_state(self):
        class FakeServer:
            def __init__(self):
                self.results = []
            def finish(self, cid, ok, message):
                self.results.append((cid, ok, message))

        class DummyTool(review_ui.ReviewMixin):
            pass

        # 1) self.state is None -> safely falls back to _review_download_control('start')
        t_no_state = {'task_uid': 'ns1', 'sample_id': 'no-state', 'project': 'r2v',
                      'assets': [{'role': 'target_video', 'index': 1, 'url': 'https://x.test/a.mp4'}]}
        tool0 = DummyTool()
        tool0.state = None
        tool0.tasks = [t_no_state]
        tool0.current_batch_dir = ''
        tool0._review_server = FakeServer()
        tool0._publish_review = lambda force=False: None
        tool0._review_download_control = mock.Mock(return_value='已开始抓取')
        with mock.patch('intake.resume.checkpoint'):
            tool0._review_action({'id': 'c0', 'data': {'action': 'retry_task', 'task': 'u:ns1'}})
        tool0._review_download_control.assert_called_once_with('start')
        self.assertEqual(tool0._review_server.results[-1], ('c0', True, '已开始抓取'))

        # 2) self.state exists -> clears skip_download & auto_skipped and invokes _run_downloader
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            st = state.BatchState(root)
            task = {'task_uid': 'rt1', 'sample_id': 'retry-1', 'project': 'r2v',
                    'assets': [{'role': 'target_video', 'index': 1,
                                'url': 'https://x.test/v.mp4', 'original_filename': 'v.mp4'}]}
            st.register_task(task)
            st.update_asset_record(task, task['assets'][0], {
                'download_status': 'failed', 'skip_download': True, 'auto_skipped': True,
                'error': '无法连接主机'})
            st.save()

            tool1 = DummyTool()
            tool1.state = st
            tool1.tasks = [task]
            tool1.current_batch_dir = str(root)
            tool1._review_server = FakeServer()
            tool1._publish_review = lambda force=False: None
            tool1._review_download_busy = lambda: False
            tool1._asset_full_path = lambda t, a: ''
            called = []
            tool1._run_downloader = lambda only_failed, tasks_override=None: called.append((only_failed, tasks_override))
            with mock.patch('intake.resume.checkpoint'):
                tool1._review_action({'id': 'c1', 'data': {'action': 'retry_task', 'task': 'u:rt1'}})
            rec = st.get_asset_record(task, task['assets'][0])
            self.assertFalse(rec.get('skip_download'))
            self.assertFalse(rec.get('auto_skipped'))
            self.assertEqual(len(called), 1)
            self.assertEqual(called[0][0], True)
            self.assertEqual(called[0][1], [task])
            self.assertTrue(tool1._review_server.results[-1][1])

    def test_playback_proxy_requires_opt_in_except_known_webview_format(self):
        from intake.review import ReviewServer
        for width, height, needs_720 in (
            (3840, 1608, True), (1920, 1080, True), (1080, 1920, True),
            (1280, 720, False), (720, 1280, False),
        ):
            with self.subTest(width=width, height=height):
                stream = dict(codec_name='h264', pix_fmt='yuv420p', width=width, height=height)
                self.assertFalse(ReviewServer._needs_playback_proxy(stream))
                self.assertEqual(ReviewServer._needs_playback_proxy(stream, '720'), needs_720)
        self.assertTrue(ReviewServer._needs_playback_proxy(dict(
            codec_name='h264', pix_fmt='yuv420p10le', width=1280, height=720)))
        self.assertTrue(ReviewServer._needs_playback_proxy(None, 'compat'))

    def test_review_server_result_wait_wakes_immediately_and_clipboard_endpoint(self):
        import json as _json
        import queue as _queue
        import threading as _threading
        import time as _time
        import urllib.request as _req
        from intake.review import ReviewServer

        ev_q = _queue.Queue()
        srv = ReviewServer(ev_q)
        try:
            # 1) POST /action + GET /result/<cid>?wait=1 wakes immediately when finish() runs
            post = _req.Request(
                srv.url + 'action',
                data=_json.dumps({'action': 'refresh'}).encode('utf-8'),
                headers={'Content-Type': 'application/json'},
            )
            with _req.urlopen(post, timeout=5) as resp:
                cid = _json.loads(resp.read().decode('utf-8'))['id']

            def complete_soon():
                _time.sleep(0.03)
                srv.finish(cid, True, 'ok-fast')

            t = _threading.Thread(target=complete_soon, daemon=True)
            t.start()
            t0 = _time.monotonic()
            with _req.urlopen(srv.url + 'result/' + cid + '?wait=1', timeout=5) as resp:
                body = _json.loads(resp.read().decode('utf-8'))
            elapsed = _time.monotonic() - t0
            self.assertFalse(body['pending'])
            self.assertTrue(body['ok'])
            self.assertEqual(body['message'], 'ok-fast')
            self.assertLess(elapsed, 0.8)

            # 2) GET /clipboard returns structured {text, html}
            with _req.urlopen(srv.url + 'clipboard', timeout=5) as resp:
                clip = _json.loads(resp.read().decode('utf-8'))
            self.assertIn('text', clip)
            self.assertIn('html', clip)
        finally:
            srv.stop()

    def test_preview_css_and_editor_clipboard_contracts(self):
        root = Path(__file__).resolve().parent.parent / 'intake'
        css = (root / 'immersive_preview.css').read_text(encoding='utf-8')
        self.assertNotIn('.review-assets,\nbody.immersive-preview', css)
        self.assertIn('contain:layout style paint', css)
        rich = (root / 't2v_rich.js').read_text(encoding='utf-8')
        for marker in ("['复制'", "['剪切'", "['粘贴'", "['粘贴为纯文本'", "['全选'", "parseClipboardRuns", "handleCopyOrCut(event, true)"):
            self.assertIn(marker, rich)
        # style.color must take precedence over stale data-section-color so foreColor edits survive view switches
        self.assertLess(rich.index('const fromInline = parseColorValue('),
                        rich.index('const tagged = element.dataset?.sectionColor;'))
        self.assertIn('syncColorAttributes(area)', rich)
        client_js = (root / 'client.js').read_text(encoding='utf-8')
        self.assertIn('const SPEED_PRESETS = [0.5, 1, 1.5, 2];', client_js)
        self.assertIn('window.r2vSetPlaybackRate = applyPlaybackRate;', client_js)
        preview_js = (root / 'immersive_preview.js').read_text(encoding='utf-8')
        self.assertIn('[0.5, 1, 1.5, 2]', preview_js)


if __name__ == '__main__':
    unittest.main()
