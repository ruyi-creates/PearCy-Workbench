"""4.7.1 前端契约回归：保存屏障、恢复入口、模板自动匹配、侧栏与版本。"""
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / 'intake' / 'workspace_polish.js').read_text(encoding='utf-8')
HTML = (ROOT / 'intake' / 'review.html').read_text(encoding='utf-8')
SERVER = (ROOT / 'intake' / 'review.py').read_text(encoding='utf-8')
DESKTOP = (ROOT / 'intake' / 'desktop.js').read_text(encoding='utf-8')


class WorkspaceContract(unittest.TestCase):
    def test_save_barrier_covers_all_drafts_before_leaving(self):
        self.assertIn('await flushDraft()', JS)
        self.assertIn("'task_purge'", JS)
        self.assertIn('dirtyMarks.size', JS)
        self.assertIn('persisting.values()', JS)
        self.assertIn("requestAction('flush_saves'", JS)

    def test_recovery_has_real_restore_entry(self):
        self.assertIn("'recovery_checkpoint'", JS)
        self.assertIn("'recovery_restore'", JS)
        self.assertIn("'recovery_clear'", JS)
        for kind in ('quality', 'sections', 'draft', 'markers'):
            self.assertIn(kind, JS)

    def test_template_match_uses_saved_mapping(self):
        self.assertIn('const seed = matched?.mapping', JS)
        self.assertIn('template_id:matched?.id', JS)
        self.assertIn("detectTemplate", JS)
        self.assertIn("filter(value => value !== '')", JS)

    def test_sidebar_restores_single_tab_when_narrow(self):
        # v5.0.6：质检意见升级为可拖动/可缩放的内嵌便利贴，并保留冲突脱困入口。
        self.assertIn('opinion-sticky', JS)
        self.assertIn('opinion-sticky-pill', JS)
        self.assertIn('pearcy.opinionStickyBox', JS)
        self.assertIn('__pearcyOpenOpinionSticky', JS)
        quality_js = (ROOT / 'intake' / 'r2v_quality.js').read_text(encoding='utf-8')
        self.assertIn('quality-force-save', quality_js)
        self.assertIn('quality-reload-disk', quality_js)
        self.assertNotIn("opinion.textContent='质检意见'", quality_js)

    def test_bad_quality_records_are_visible(self):
        self.assertIn('snapshot.quality_fatal', JS)
        self.assertIn('snapshot.quality_issues', JS)

    def test_version_is_server_injected(self):
        self.assertIn('data-app-version', SERVER)
        self.assertIn('__APP_VERSION__', HTML)
        self.assertIn('dataset.appVersion', DESKTOP)
        self.assertNotIn("version.textContent='4.5.4'", DESKTOP)

    def test_version_badge_is_not_hardcoded(self):
        """v4.7.11：标题栏徽标曾写死 V4.7.5，与服务端注入的版本长期不一致。"""
        self.assertIn('<div class="ver">V__APP_VERSION__</div>', HTML)
        self.assertNotRegex(HTML, r'<div class="ver">V\d+\.\d+\.\d+</div>')

    def test_checkpoint_is_written_before_saving(self):
        """v4.7.2：检查点必须先于正式保存落地，保存成功才能清干净。"""
        self.assertLess(JS.index('await writeCheckpoint(taskId, checkpointFor(owner))'),
                        JS.index('await flushDraft()'),
                        'flushAll 必须先写检查点，再走保存')
        self.assertIn('await clearCheckpoints(taskId)', JS)

    def test_marker_checkpoint_precedes_save(self):
        block = JS[JS.index("kind:'markers'"):JS.index("kind:'markers'") + 700]
        self.assertIn('await checkpoint;', block, '打点检查点必须 await 在 save_markers 之前')
        self.assertLess(block.index('await checkpoint;'), block.index("api('save_markers'"))
        self.assertNotIn('markerCheckpointTimer', JS, '保存后再写检查点的旧实现必须移除')

    def test_barrier_failure_surfaces_actionable_rows(self):
        self.assertIn('async function refreshNotices(force)', JS)
        self.assertIn("'recovery_pending'", JS)
        self.assertIn('await refreshNotices(true)', JS)

    def test_force_exit_exists(self):
        self.assertIn('async function forceExit()', JS)
        self.assertIn('force:true', JS)
        self.assertIn('强制退出', JS)

    def test_startup_wait_does_not_die_on_idle_dialog(self):
        desktop = (ROOT / 'desktop.py').read_text(encoding='utf-8')
        self.assertIn('time.monotonic()+300', desktop)
        self.assertNotIn('time.monotonic()+45', desktop)


class PlayerLayoutContract(unittest.TestCase):
    """v4.7.5：播放器四段分区、CSS 单一高度权威、放大可还原。"""

    def setUp(self):
        self.css = (ROOT / 'intake' / 't2v.css').read_text(encoding='utf-8')
        self.client = (ROOT / 'intake' / 'client.js').read_text(encoding='utf-8')
        self.html = (ROOT / 'intake' / 'review.html').read_text(encoding='utf-8')
        self.block = self.css[self.css.index('v4.7.5'):]

    def test_no_sticky_or_window_pinned_console(self):
        self.assertNotIn('position: sticky', self.css)
        self.assertNotIn('bottom: 0', self.block)
        self.assertNotIn('max-height: 38dvh', self.css)
        self.assertIn('position: static', self.block)

    def test_css_is_only_height_authority(self):
        self.assertIn('flex: 0 0 auto; height: clamp(190px, calc(100dvh - 455px), 900px)', self.css)
        self.assertNotIn('flex: 1 0 190px', self.css)
        self.assertIn('playerHeight', self.client)
        self.assertNotIn('lockPlayerHeight', self.client)
        self.assertNotIn('MutationObserver', self.client)

    def test_two_layer_console(self):
        self.assertIn("seekRow.append(playButton)", self.client)
        self.assertIn('transport.append(heightGrip, deck, fineTools)', self.client)
        self.assertIn('.transport-seek-row', self.block)
        self.assertIn('.main-tools,', self.block)

    def test_seek_bar_is_panel_child(self):
        self.assertIn('playerView.after(seekBar)', self.client)
        self.assertNotIn('seekInput.replaceWith(seekBar)', self.client)

    def test_reference_cards_are_not_capped(self):
        self.assertIn('max-height: none; overflow-x: auto', self.block)
        self.assertIn('.refcard { align-self: flex-start; }', self.block)
        self.assertNotIn('max-height:142px', self.html)

    def test_overlay_restores_state(self):
        self.assertIn('overlaySnapshot', self.client)
        for key in ('scroll', 'reference', 'at', 'seek'):
            self.assertIn(key + ':', self.client)
        self.assertIn("classList.remove('expanded-media')", self.client)


class IntakeHandoffContract(unittest.TestCase):
    """v4.7.5：整理台三层输入、紧凑交接区、审核台职责归位。"""

    def setUp(self):
        self.html = HTML
        self.js = JS
        self.css = (ROOT / 'intake' / 't2v.css').read_text(encoding='utf-8')

    def test_input_is_three_layers(self):
        self.assertIn("(grab.closest('.pbody') || grab.parentElement).prepend(bar)", self.js)
        self.assertIn('body.native-client:not(.review-mode) .panel.input .project-bar', self.css)
        self.assertIn('body.native-client:not(.review-mode) .panel.input .in-row .btn', self.css)
        self.assertIn('writing-mode: horizontal-tb', self.css)

    def test_handoff_is_compact_and_reads_same_task(self):
        self.assertIn('id="home-source"', self.html)
        self.assertIn('id="home-preview-toggle"', self.html)
        self.assertIn('id="home-doc" hidden', self.html)
        self.assertIn('function syncHomeSource', self.html)
        self.assertIn('该类文稿尚未录入，未用其他文稿代替', self.html)

    def test_single_import_and_menu_actions(self):
        self.assertIn('const reviewButton=homeButton;', self.html)
        self.assertNotIn(".reference-navigation').append(reviewButton)", self.html)
        self.assertIn("['更换此文件…'", self.html)
        self.assertIn("['目标/参考互换…',chooseSwap]", self.html)
        self.assertNotIn('node.append(change)', self.html)

    def test_review_keeps_qc_and_reference_controls(self):
        for marker in ('id="copy-review"', 'id="edit-doc"', 'id="prev-ref"', 'id="next-ref"', 'id="close-ref"'):
            self.assertIn(marker, self.html)


if __name__ == '__main__':
    unittest.main()
