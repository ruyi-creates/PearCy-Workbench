"""返修验收：逐行多任务、文稿候选放宽、点选规则、task_id 回填作用域。"""
import csv
import io
import unittest

from intake import r2v_core, r2v_refill
from intake.model import ROLE_IMAGE, ROLE_VIDEO, ROLE_TARGET


def tsv(rows):
    buffer = io.StringIO(newline='')
    csv.writer(buffer, delimiter='\t', lineterminator='\n').writerows(rows)
    return buffer.getvalue()


def row(sample_id, machine_name=None, annotated_name=None):
    machine_name = machine_name or sample_id
    annotated_name = annotated_name or sample_id
    return [
        sample_id, '类似',
        'https://x.test/%s_reference_image_01.png' % sample_id,
        'https://x.test/%s_reference_video_01.mp4' % sample_id,
        'https://x.test/%s_target_video_01.mp4' % sample_id,
        '## 任务类型\n类似\n## 输入描述\n%s 的机标正文内容足够长用于单元测试' % machine_name,
        '## 任务类型\n类似\n## 输入描述\n%s 的标注正文内容足够长用于单元测试' % annotated_name,
        '', 'AI感', '张三（11.27）', '2',
    ]


HEADER = ['样本ID', '类型', '参考图片', '参考视频', '目标视频', '机标', '标注',
          '', 'AI感', '姓名', '打分']


class MultiTaskTests(unittest.TestCase):
    def test_two_different_ids_produce_two_independent_tasks(self):
        text = tsv([HEADER, row('aaa111'), row('bbb222')])
        parsed = r2v_core.parse_tasks(text)
        self.assertEqual(len(parsed['tasks']), 2)
        first, second = parsed['tasks']
        self.assertEqual(first['sample_id'], 'aaa111')
        self.assertEqual(second['sample_id'], 'bbb222')
        self.assertNotEqual(first['task_id'], second['task_id'])
        self.assertIn('aaa111', first['references'][ROLE_IMAGE][0]['url'])
        self.assertIn('bbb222', second['references'][ROLE_IMAGE][0]['url'])
        self.assertEqual(len(first['targets']), 1)
        self.assertEqual(len(second['targets']), 1)
        self.assertIn('aaa111', first['manuscripts']['machine']['text'])
        self.assertIn('bbb222', second['manuscripts']['machine']['text'])
        self.assertIn('aaa111', first['manuscripts']['annotated']['text'])
        self.assertIn('bbb222', second['manuscripts']['annotated']['text'])
        self.assertEqual(first['row_index'], 1)
        self.assertEqual(second['row_index'], 2)

    def test_optional_columns_do_not_affect_any_task(self):
        base = r2v_core.parse_tasks(tsv([HEADER, row('aaa111'), row('bbb222')]))
        changed = [r + ['额外'] for r in [HEADER, row('aaa111'), row('bbb222')]]
        after = r2v_core.parse_tasks(tsv(changed))
        for left, right in zip(base['tasks'], after['tasks']):
            self.assertEqual(left['refs_summary'], right['refs_summary'])
            self.assertEqual(left['targets'], right['targets'])
            self.assertEqual(left['manuscripts']['machine']['text'],
                             right['manuscripts']['machine']['text'])
            self.assertEqual(left['manuscripts']['annotated']['text'],
                             right['manuscripts']['annotated']['text'])

    def test_renamed_sections_are_candidates(self):
        renamed_machine = '## 创作目的\n同类场景衔接\n## 画面细节\n主体保持原样，镜头缓慢推进，光影延续原片质感，整段正文足够长'
        renamed_annotated = '## 复核要点\n补全动作动机\n## 声音描述\n保留环境底噪并让人物对白清晰可辨，整段正文同样足够长'
        text = tsv([['ID', '图', '目标', '机标', '标注'], [
            'ren001', '', 'https://x.test/a_target_video_01.mp4',
            renamed_machine, renamed_annotated]])
        task = r2v_core.parse_tasks(text)['tasks'][0]
        self.assertTrue(task['manuscripts']['machine'])
        self.assertTrue(task['manuscripts']['annotated'])
        self.assertIn('创作目的', task['manuscripts']['machine']['text'])

    def test_generic_long_text_pair_without_headings(self):
        machine = '这段机标没有章节标题，只是连续描述主体在长廊中缓慢向前行走，镜头平稳跟随，光影与场景细节保持一致，内容足够长用于识别。'
        annotated = '这段标注同样没有章节，补充了人物动作与对白节奏，并说明镜头在结尾处轻微上摇，正文长度足以构成可靠候选。'
        text = tsv([['ID', '图', '目标', '机标', '标注'], [
            'gen001', '', 'https://x.test/a_target_video_01.mp4', machine, annotated]])
        task = r2v_core.parse_tasks(text)['tasks'][0]
        self.assertTrue(task['manuscripts']['machine'])
        self.assertTrue(task['manuscripts']['annotated'])

    def test_single_manuscript_can_be_assigned_by_point_click(self):
        machine = '## 任务类型\n类似\n## 输入描述\n只有一篇文稿，内容足够长且结构完整用于点选归属测试'
        text = tsv([['ID', '图', '目标', '文稿'], [
            'one001', '', 'https://x.test/a_target_video_01.mp4', machine]])
        guessed = r2v_core.parse_tasks(text)['tasks'][0]
        # 单机标默认按机标处理，不阻塞；点选能力仍保留。
        self.assertFalse(guessed['manuscripts']['ambiguous'])
        self.assertIsNotNone(guessed['manuscripts']['machine'])
        self.assertIsNone(guessed['manuscripts']['annotated'])
        picked = r2v_core.parse_tasks(text, rules={'manuscripts': {'machine': 3}})['tasks'][0]
        self.assertFalse(picked['manuscripts']['ambiguous'])
        self.assertIn('只有一篇', picked['manuscripts']['machine']['text'])
        self.assertEqual(picked['manuscripts']['machine']['coord']['rule'], 'user-pick:column')

    def test_refill_by_task_id_does_not_touch_other_tasks(self):
        text = tsv([HEADER, row('aaa111'), row('bbb222')])
        tasks = r2v_core.parse_tasks(text)['tasks']
        state = {'tasks': tasks, 'active_task_id': tasks[0]['task_id']}
        before_other = tasks[1]['references'][ROLE_IMAGE][0]['url']
        tasks[0]['references'][ROLE_IMAGE] = []
        result = r2v_refill.apply_rules(
            state, None, task_id=tasks[0]['task_id'], blocks=['references'])
        self.assertTrue(result['ok'])
        self.assertEqual(len(state['tasks'][0]['references'][ROLE_IMAGE]), 1)
        self.assertEqual(state['tasks'][1]['references'][ROLE_IMAGE][0]['url'], before_other)
        self.assertEqual(state['tasks'][1]['manuscripts']['machine'],
                         tasks[1]['manuscripts']['machine'])

    def test_refill_rejects_unknown_task_id_without_changes(self):
        text = tsv([HEADER, row('aaa111')])
        tasks = r2v_core.parse_tasks(text)['tasks']
        state = {'tasks': tasks}
        result = r2v_refill.apply_rules(state, None, task_id='not-exist',
                                        blocks=['targets'])
        self.assertFalse(result['ok'])
        self.assertEqual(state['tasks'][0]['targets'], tasks[0]['targets'])


if __name__ == '__main__':
    unittest.main()
