/* R2V 主流程接线：默认三块核心抓取；旧映射收起；异常点选自动生成规则。 */
(() => {
  const body = document.querySelector('.panel.input .pbody');
  if (!body) return;
  window.r2vMode = 'core';
  // 项目类型是独立维度：R2V 走三块抓取；T2V 走既有六栏 ingest。
  // 记住上次选择，避免默认入口把 T2V 误送进 R2V 解析。
  let remembered = 'r2v';
  try { remembered = localStorage.getItem('r2v-project-type') || 'r2v'; } catch (_) {}
  window.projectType = remembered === 't2v' ? 't2v' : 'r2v';

  const box = document.createElement('div');
  box.className = 'r2v-mode';
  box.innerHTML =
    '<div class="r2v-project-row">' +
      '<label><input type="radio" name="project-type" value="r2v"> R2V 项目（参考素材/目标视频/文稿）</label>' +
      '<label><input type="radio" name="project-type" value="t2v"> T2V 项目（六栏流程）</label>' +
      '<span class="r2v-project-note">粘贴飞书表格（含表头或纯数据行均可）自动识别 R2V / T2V；单篇文稿顺位入一稿，双篇入一稿 / 二稿。</span>' +
    '</div>' +
    '<div class="r2v-mode-row">' +
      '<label><input type="radio" name="r2v-mode" value="core" checked> R2V 三块抓取（默认）</label>' +
      '<label><input type="radio" name="r2v-mode" value="advanced"> 旧表兼容（模板映射）</label>' +
    '</div>' +
    '<details class="r2v-advanced"><summary>高级映射 / 回扫设置（仅需要时展开）</summary>' +
      '<div class="r2v-advanced-slot"></div>' +
      '<p class="r2v-advanced-note">此模式沿用旧的列布局与模板流程；与 T2V 项目选择是两个独立维度。</p>' +
    '</details>';
  const pasteShell = body.querySelector('.paste-shell');
  body.insertBefore(box, pasteShell || body.firstChild);

  const slot = box.querySelector('.r2v-advanced-slot');
  const details = box.querySelector('.r2v-advanced');
  const modeRow = box.querySelector('.r2v-mode-row');
  const grabHint = () => {
    const grab = document.getElementById('grab');
    if (!grab) return;
    if (window.projectType === 't2v') grab.textContent = '立即抓取';
    else grab.textContent = window.r2vMode === 'core' ? '立即抓取' : '立即抓取（旧映射）';
  };
  const setProject = value => {
    window.projectType = value === 't2v' ? 't2v' : 'r2v';
    box.querySelectorAll('input[name="project-type"]').forEach(r =>
      { r.checked = r.value === window.projectType; });
    modeRow.hidden = window.projectType === 't2v';
    details.hidden = window.projectType === 't2v';
    try { localStorage.setItem('r2v-project-type', window.projectType); } catch (_) {}
    grabHint();
  };
  box.querySelectorAll('input[name="project-type"]').forEach(radio => {
    radio.checked = radio.value === window.projectType;
    radio.addEventListener('change', () => { if (radio.checked) setProject(radio.value); });
  });
  setProject(window.projectType);

  /* 纯路由函数：提交按钮必须按项目类型分流，供测试直接断言结果。 */
  window.R2VProject = {
    set: setProject,
    detect(text) {
      const value = String(text || '');
      // 1. 先检查首行列头（最可靠）：区分 T2V 与 R2V。
      const head = value.split(/\r?\n/)[0] || '';
      const cells = head.split('\t').map(s => s.trim());
      const lower = cells.map(c => c.replace(/\s+/g, '').toLowerCase());
      const hasT2VField = c => /^(风格特点|内容总结|动态描述|静态描述|基调|场景|主体|画面元素|自然指令)(v[12])?$/.test(c) ||
                                c === '总结v2' || c === '质检意见' ||
                                (c.includes('caption') && c.includes('v2'));
      const hasT2VTarget = lower.some(c => c === '视频地址' || c === 'clip_url' || c === 'boss' || c === 'boss链接' || c === 'boss地址');
      const hasT2VId = lower.some(c => c === '数据id' || c === 'raw_id' || c === '最终-切片' || c === '最终-video' || c === '最终切片' || c === '最终video');
      const semanticHeader = (hasT2VId && hasT2VTarget && lower.filter(hasT2VField).length >= 1) ||
                             (hasT2VTarget && lower.filter(c => /^(基调|场景|主体|画面元素|总结|自然指令)v2$/.test(c)).length >= 3);
      if (cells.includes('caption_v2') || cells.includes('clip_url') ||
          (cells.includes('raw_id') && cells.some(c => c.includes('视频地址'))) ||
          semanticHeader) return 't2v';
      // 2. R2V 强特征：表头含参考素材/参考图片/素材数，或正文含 ## 任务类型 / ## 输入描述 / 参考路径。
      const r2vHeader = cells.some(c => /参考图片|参考视频|参考音频|参考素材|素材数/.test(c));
      if (r2vHeader || /##\s*(任务类型|输入描述)/.test(value) ||
          /references\/[^\s]*\/(image|audio|video)_\d/.test(value) ||
          /(?:reference_image|reference_video|reference_audio|target_video)_/i.test(value)) return 'r2v';
      // 3. 无表头 T2V 整篇六章机标 + 右侧独立六栏（含 ## 基调/场景/主体/自然指令，不含 ## 任务类型/输入描述）。
      if (/https?:\/\/[^\s"'<>]+\.(?:mp4|mov|mkv|webm|avi)/i.test(value) &&
          /##\s*基调/.test(value) && /##\s*场景/.test(value) &&
          /##\s*主体/.test(value) && /##\s*自然指令/.test(value)) return 't2v';
      return '';
    },
    route(text, projectType, mode) {
      const detected = this.detect(text) || projectType || 'r2v';
      if (detected === 't2v')
        return {action: 'ingest', project: 't2v',
                payload: {text: String(text || ''), rows: '', mode: 'normal'}};
      return mode === 'advanced'
        ? {action: 'ingest', project: 'r2v',
           payload: {text: String(text || ''), rows: '', mode: 'normal'}}
        : {action: 'r2v_ingest', project: 'r2v',
           payload: {text: String(text || '')}};
    },
  };

  box.querySelectorAll('input[name="r2v-mode"]').forEach(radio => {
    radio.addEventListener('change', () => {
      window.r2vMode = radio.value;
      details.open = radio.value === 'advanced';
      if (radio.value === 'advanced') {
        const rescan = document.getElementById('rescan-mode');
        if (rescan && rescan.parentElement !== slot) slot.append(rescan.parentElement);
      }
      grabHint();
    });
  });

  const panel = document.createElement('div');
  panel.id = 'r2v-fix-panel';
  panel.hidden = true;
  body.append(panel);

  function actionButton(label, taskId, rules, blocks, uid) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn r2v-pick';
    button.textContent = label;
    button.onclick = async () => {
      button.disabled = true;
      try {
        const result = await window.api('r2v_refill', {task_id: taskId, r2v_uid: uid || taskId, rules, blocks});
        let ok = true;
        try { ok = JSON.parse(result.message || '{}').ok !== false; } catch (_) {}
        if (!ok) throw Error(result.message || '点选未生效');
        panel.hidden = true;
        if (window.note) window.note('已按点选更新，来源规则已自动保存。');
        await window.reload();
      } catch (error) {
        if (window.note) window.note(error.message || '点选失败');
        button.disabled = false;
      }
    };
    return button;
  }

  window.R2VFixPanel = {
    show(payload) {
      const tasks = (payload && payload.tasks) || [];
      // 非阻塞提示（如「单篇默认机标」）也要让玩家看到可改判入口。
      const broken = tasks.filter(t => (t.anomalies || []).length ||
        (t.role_hint && (t.candidates || []).length === 1 && t.machine));
      panel.replaceChildren();
      if (!broken.length) { panel.hidden = true; return; }
      const title = document.createElement('div');
      title.className = 'r2v-fix-title';
      title.textContent = '以下项目需要点选确认（不需要填写列号）：';
      panel.append(title);
      for (const task of broken) {
        const group = document.createElement('div');
        group.className = 'r2v-fix-task';
        const heading = document.createElement('div');
        heading.className = 'r2v-fix-heading';
        heading.textContent = task.sample_id + ' · 第' + task.row + '行';
        group.append(heading);
        if (task.role_hint && !(task.anomalies || []).some(a => a.block === 'manuscripts')) {
          const hint = document.createElement('div');
          hint.className = 'r2v-fix-line r2v-role-hint';
          const text = document.createElement('span');
          text.textContent = task.role_hint;
          hint.append(text);
          const cand = (task.candidates || [])[0];
          if (cand) {
            hint.append(actionButton('改作二稿（成稿）', task.task_id,
              {manuscripts: {annotated: cand.col}}, ['manuscripts'], task.r2v_uid));
          }
          group.append(hint);
        }
        for (const anomaly of task.anomalies) {
          const line = document.createElement('div');
          line.className = 'r2v-fix-line';
          const text = document.createElement('span');
          text.textContent = anomaly.message;
          line.append(text);
          if (anomaly.block === 'manuscripts') {
            for (const candidate of (task.candidates || [])) {
              const name = (candidate.header || ('第' + (candidate.col + 1) + '列')) +
                '：' + String(candidate.text || '').replace(/\s+/g, ' ').slice(0, 26);
              line.append(actionButton('设为一稿 · ' + name, task.task_id,
                {manuscripts: {machine: candidate.col}}, ['manuscripts'], task.r2v_uid));
              line.append(actionButton('设为二稿 · ' + name, task.task_id,
                {manuscripts: {annotated: candidate.col}}, ['manuscripts'], task.r2v_uid));
            }
          } else {
            for (const cell of (task.url_cells || [])) {
              const name = (cell.header || ('第' + (cell.col + 1) + '列')) +
                '（' + cell.urls.length + '条）';
              for (const [label, role] of [['参考图片', 'reference_image'],
                                           ['参考视频', 'reference_video'],
                                           ['参考音频', 'reference_audio']]) {
                line.append(actionButton(label + ' · ' + name, task.task_id,
                  {references: {[cell.col]: role}}, ['references'], task.r2v_uid));
              }
              line.append(actionButton('目标视频 · ' + name, task.task_id,
                {targets: [cell.col]}, ['targets'], task.r2v_uid));
            }
          }
          group.append(line);
        }
        panel.append(group);
      }
      panel.hidden = false;
    }
  };
})();
