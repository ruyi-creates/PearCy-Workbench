/* v4.7.0 工作台打磨：意见侧栏、偏好记忆、统一保存屏障、恢复检查点与入口。
   只做增量控制，不改已确认的富文本颜色编码与复制格式。 */
(() => {
  'use strict';
  const PREF = location.pathname + 'prefs';
  const prefs = { autoGrab:false, fineOn:false, opinionSide:false, listCollapsed:false, refPinned:false, templateId:'' };

  async function loadPrefs(){
    try {
      const r = await clientFetch(PREF);
      if (r.ok) Object.assign(prefs, await r.json());
    } catch (_) {}
  }
  function savePref(patch){
    Object.assign(prefs, patch);
    clientFetch(PREF, { method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(patch), keepalive:true }).catch(() => {});
  }

  function taskLabel(id){
    const list = [...(tasks || []), ...(snapshot.archived_tasks || []), ...(snapshot.trashed_tasks || [])];
    const owner = list.find(item => item.id === id);
    if (!owner) return id;
    return owner.display || owner.row || owner.sample || id;
  }

  /* ---------------- 质检意见侧栏 ---------------- */
  let sideOn = false;
  function narrow(){ return innerWidth < 980; }

  function applySide(){
    const region = document.getElementById('r2v-quality');
    if (!region) return;
    const owner = typeof task === 'function' ? task() : null;
    const r2v = owner && owner.project !== 't2v';
    const want = sideOn && r2v && !narrow();
    region.classList.toggle('side-opinion', want);
    const page = document.getElementById('quality-page');
    const opinion = document.getElementById('quality-opinion');
    if (want) {
      if (page) page.hidden = false;
      if (opinion) opinion.hidden = false;
    } else if (page && opinion) {
      // 收起侧栏或窗口变窄时退回原有页签，两个区域不能同时展开。
      const opinionOnly = docMode === 'quality_opinion';
      page.hidden = opinionOnly;
      opinion.hidden = !opinionOnly;
    }
    const toggle = document.getElementById('quality-side-toggle');
    if (toggle) {
      toggle.setAttribute('aria-pressed', String(sideOn));
      toggle.textContent = sideOn ? '收起意见栏' : '显示意见栏';
      toggle.hidden = !owner || owner.project === 't2v';
    }
  }

  function installToggle(){
    const region = document.getElementById('r2v-quality');
    if (!region || document.getElementById('quality-side-toggle')) return;
    const footer = region.querySelector('.quality-footer');
    if (!footer) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.id = 'quality-side-toggle';
    button.textContent = '显示意见栏';
    button.setAttribute('aria-pressed', 'false');
    button.title = '与整篇质检稿同屏显示意见；窄窗口自动退回页签';
    button.onclick = () => { sideOn = !sideOn; savePref({opinionSide: sideOn}); applySide(); };
    footer.append(button);
  }

  /* ---------------- 统一保存屏障 ---------------- */
  let checkpointTimer = null;
  let checkpointWriting = Promise.resolve();

  async function writeCheckpoint(taskId, entry){
    if (!taskId || !entry) return null;
    const job = api('recovery_checkpoint', {
      task:taskId, kind:entry.kind, payload:entry.payload
    }).catch(() => null);
    checkpointWriting = job.catch(() => null);
    return checkpointWriting;
  }

  async function clearCheckpoints(taskId){
    if (!taskId) return;
    // 保存成功后再统一清一次：检查点若晚于保存请求抵达，也不会留下假「未落盘」。
    await Promise.all(['quality','sections','draft','markers'].map(kind =>
      requestAction('recovery_clear', { task:taskId, kind }).catch(() => null)));
  }

  async function flushAll(taskId){
    clearTimeout(checkpointTimer);
    // 计时器被清掉的那一刻，先把编辑器里的当前内容写成检查点：
    // 随后保存失败或断电时，最后几百毫秒的改动仍然找得回来。
    const owner = taskId && typeof tasks !== 'undefined'
      ? tasks.find(item => item.id === taskId) : null;
    if (owner) await writeCheckpoint(taskId, checkpointFor(owner));
    // 已发出的检查点先落地，再由后续正式保存清理，避免保存后又被旧检查点覆盖。
    try { await checkpointWriting; } catch (_) {}
    // 普通草稿、六栏、打点由现有保存链统一落盘；失败必须阻止后续动作。
    if (typeof flushDraft === 'function') {
      try { await flushDraft(); }
      catch (error) { throw Error('仍有稿件未保存：' + (error.message || error)); }
    }
    try {
      if (typeof window.__r2vQualityFlush === 'function') await window.__r2vQualityFlush(taskId);
    } catch (error) {
      throw Error('质检稿未保存：' + (error.message || error));
    }
    try {
      if (typeof flushSections === 'function') await flushSections(taskId);
    } catch (error) {
      throw Error('六章核对稿未保存：' + (error.message || error));
    }
    if (typeof persisting !== 'undefined' && persisting?.values) {
      try { await Promise.all([...persisting.values()]); }
      catch (error) { throw Error('稿件写入未完成：' + (error.message || error)); }
    }
    if ((typeof dirtyDrafts !== 'undefined' && dirtyDrafts.size) ||
        (typeof dirtyMarks !== 'undefined' && dirtyMarks.size) ||
        (typeof dirtySections !== 'undefined' && dirtySections.size)) {
      throw Error('仍有内容待保存，请等待保存完成后重试');
    }
    await clearCheckpoints(taskId);
  }

  const BARRIER = new Set([
    'task_archive','task_trash','task_purge','export_task','open_batch',
    'import_task','exit_app'
  ]);

  function askBarrier(error, allowForce){
    return new Promise(resolve => {
      const body = '<h2>还有内容没保存</h2>' +
        '<p class="identity-hint">' + esc(String(error.message || error)) + '</p>' +
        '<div class="buttons"><button class="btn" id="bar-cancel">取消</button>' +
        '<button class="btn yellow" id="bar-retry">重试保存</button>' +
        (allowForce ? '<button class="btn" id="bar-force">强制退出（内容留在检查点）</button>' : '') +
        '</div>';
      showDialog(body, () => {
        document.getElementById('bar-cancel').onclick = () => { hideDialog(); resolve('cancel'); };
        document.getElementById('bar-retry').onclick = () => { hideDialog(); resolve('retry'); };
        const force = document.getElementById('bar-force');
        if (force) force.onclick = () => { hideDialog(); resolve('force'); };
      });
    });
  }

  async function forceExit(){
    try {
      const owner = current && tasks.find(item => item.id === current);
      if (owner) await writeCheckpoint(current, checkpointFor(owner));
    } catch (_) {}
    try { await requestAction('exit_app', { force:true }); }
    catch (error) { note('无法退出：' + error.message); }
  }

  async function runBarrier(id, wholeBatch){
    await flushAll(wholeBatch ? null : id);
    const guard = await requestAction('flush_saves', { task: wholeBatch ? null : id });
    if (guard && guard.message) note(guard.message);
  }

  const previousApi = api;
  api = async function(action, data = {}){
    if (BARRIER.has(action)) {
      const id = data.task || current;
      const wholeBatch = action === 'open_batch' || action === 'import_task';
      for (;;) {
        try { await runBarrier(id, wholeBatch); break; }
        catch (error) {
          // 后端说「有未落盘内容」时，把待处理项直接摆到界面上，让用户当场能点。
          await refreshNotices(true).catch(() => {});
          if (action !== 'exit_app') throw error;
          const choice = await askBarrier(error, true);
          if (choice === 'retry') continue;
          if (choice === 'force') { await forceExit(); return; }
          throw error;
        }
      }
    }
    return previousApi(action, data);
  };

  // 切题也走同一屏障。原有 changeTask 只做内存切换，不等待质检稿落盘。
  const previousChangeTask = changeTask;
  changeTask = async function(id){
    if (id === current) return previousChangeTask(id);
    try {
      await flushAll(current);
      await requestAction('flush_saves', { task: current });
    } catch (error) {
      await refreshNotices(true).catch(() => {});
      note('已阻止切题：' + error.message);
      return;
    }
    return previousChangeTask(id);
  };

  /* ---------------- 编辑检查点（崩溃/断电恢复） ---------------- */
  function checkpointFor(owner){
    if (!owner) return null;
    if (owner.project !== 't2v') {
      const region = document.getElementById('r2v-quality');
      const page = document.getElementById('quality-page');
      if (!region || region.hidden || !page || typeof R2VRichText !== 'object') return null;
      const body = R2VRichText.read(page);
      const opinion = document.getElementById('quality-opinion');
      return { kind:'quality', payload:{ text:body.text, runs:body.runs, opinion:opinion ? opinion.value : '' } };
    }
    if ((docMode === 'sections' || docMode === 'markc') &&
        typeof sectionValues === 'function' && typeof sectionRuns === 'function') {
      return { kind:'sections', payload:{ sections:sectionValues(owner), runs:sectionRuns(owner) } };
    }
    if (docMode === 'draft' && editing) {
      return { kind:'draft', payload:{ text:owner.draft || '' } };
    }
    return null;
  }

  function scheduleCheckpoint(){
    if (!current) return;
    const id = current;
    clearTimeout(checkpointTimer);
    checkpointTimer = setTimeout(() => {
      if (id !== current) return;
      const owner = tasks.find(item => item.id === id);
      writeCheckpoint(id, checkpointFor(owner));
    }, 300);
  }

  // 编辑区输入统一记检查点；粘贴框、筛选框不进入这里。
  document.addEventListener('input', event => {
    if (!event.target.closest('#quality-page,#quality-opinion,#sections-doc,#review-doc,#home-doc')) return;
    scheduleCheckpoint();
  }, true);

  // 打点检查点必须先于正式保存落地：save_markers 成功会清检查点，检查点若
  // 晚到就会留下永远清不掉的「假未落盘」，把切题/导出/退出全挡住（v4.7.2）。
  const previousPersistMarks = typeof persistMarks === 'function' ? persistMarks : null;
  if (previousPersistMarks && typeof serialSave === 'function') {
    persistMarks = function(){
      const owner = typeof task === 'function' ? task() : null;
      if (!owner || !owner.id) return previousPersistMarks.apply(this, arguments);
      const id = owner.id;
      const marks = structuredClone(owner.marks || []);
      dirtyMarks.set(id, marks);
      const checkpoint = api('recovery_checkpoint', {
        task:id, kind:'markers', payload:{ markers: marks }
      }).catch(() => null);
      checkpointWriting = checkpoint;
      const saving = serialSave('marks:'+id, async () => {
        await checkpoint;
        await api('save_markers', { task:id,
          markers:marks.map(mark => { const { at, ...rest } = mark; return { ...rest, time:at }; }) });
        if (dirtyMarks.get(id) === marks) dirtyMarks.delete(id);
      });
      saving.catch(() => {});
      return saving;
    };
  }

  /* ---------------- 恢复提示与坏题提示 ---------------- */
  function noticeHost(){
    let host = document.getElementById('workspace-notices');
    if (host) return host;
    const bar = document.getElementById('project-bar');
    const grab = document.getElementById('grab');
    host = document.createElement('div');
    host.id = 'workspace-notices';
    host.className = 'workspace-notices';
    host.hidden = true;
    if (bar) bar.after(host);
    else if (grab) grab.after(host);
    else document.querySelector('.paste')?.append(host);
    return host;
  }

  function noticeRow(kind, text, actions = []){
    const row = document.createElement('div');
    row.className = 'notice-row ' + kind;
    const label = document.createElement('span');
    label.className = 'notice-text';
    label.textContent = text;
    row.append(label);
    for (const [name, handler] of actions) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn';
      button.textContent = name;
      button.onclick = handler;
      row.append(button);
    }
    return row;
  }

  async function recoverItem(item){
    const label = taskLabel(item.task_key);
    if (!confirm('恢复 ' + label + ' 的' + kindName(item.kind) +
        '会覆盖当前未保存内容，继续？')) return;
    try {
      const restored = await requestAction('recovery_restore', { task:item.task_key, kind:item.kind });
      let data;
      try { data = JSON.parse(restored.message); }
      catch (_) { throw Error('恢复内容格式无效'); }
      const payload = data?.payload;
      if (!payload || typeof payload !== 'object') throw Error('恢复内容为空');
      const taskId = item.task_key;
      if (item.kind === 'quality') {
        await requestAction('save_quality_document', { task:taskId, document:payload });
      } else if (item.kind === 'sections') {
        await requestAction('save_sections', {
          task:taskId, sections:payload.sections, runs:payload.runs, alternate:false
        });
      } else if (item.kind === 'draft') {
        await requestAction('save_draft', { task:taskId, text:String(payload.text || '') });
      } else if (item.kind === 'markers') {
        await requestAction('save_markers', { task:taskId, markers:payload.markers || [] });
      } else {
        throw Error('未知恢复类型：' + item.kind);
      }
      note('已恢复 ' + label + ' 的' + kindName(item.kind) + '并保存' +
        (data.backup ? '；恢复前的版本已另存为 ' + data.backup : ''));
      await reload();
    } catch (error) {
      note('恢复失败：' + error.message);
    }
  }

  function kindName(kind){
    return ({quality:'质检稿',sections:'六栏核对稿',draft:'草稿',markers:'时间点'})[kind] || kind;
  }

  let forceAllNotices = false;

  /* 屏障拦截后立刻拉一次待处理项，并把「恢复/忽略」直接摆出来，
     避免后端提示「还有未落盘内容」但界面里找不到可点的行。 */
  async function refreshNotices(force){
    if (force) forceAllNotices = true;
    try {
      const list = JSON.parse((await requestAction('recovery_pending', { task:current })).message);
      if (Array.isArray(list)) {
        snapshot.recovery_pending = list;
        if (!list.length) forceAllNotices = false;
      }
    } catch (_) { /* 取不到就沿用上一份快照 */ }
    updateNotices();
  }

  function updateNotices(){
    const host = noticeHost();
    const rows = [];
    const fatal = snapshot.quality_fatal;
    const issues = Array.isArray(snapshot.quality_issues) ? snapshot.quality_issues : [];
    if (fatal) {
      rows.push(noticeRow('error', '整份质检记录无法读取，原文件已保留，未做覆盖。请先备份批次目录：' + fatal));
    } else if (issues.length) {
      const names = issues.slice(0, 5).map(item => taskLabel(item.key || item.task_key) + '（' + (item.reason || '格式异常') + '）');
      const more = issues.length > 5 ? ' 等 ' + issues.length + ' 题' : '';
      rows.push(noticeRow('warn', '有 ' + issues.length + ' 题质检记录格式异常，已逐题隔离，健康题可继续：' + names.join('、') + more));
    }
    const rec = (Array.isArray(snapshot.recovery_pending) ? snapshot.recovery_pending : [])
      .filter(item => forceAllNotices || item.stale !== false);
    if (!rec.length) forceAllNotices = false;
    for (const item of rec) {
      const label = taskLabel(item.task_key);
      const when = item.saved_at ? '（' + item.saved_at + '）' : '';
      rows.push(noticeRow('recovery', '发现未落盘的' + kindName(item.kind) + '：' + label + when, [
        ['恢复', () => recoverItem(item)],
        ['忽略', async () => {
          try {
            await api('recovery_clear', { task:item.task_key, kind:item.kind });
            await reload();
          } catch (error) { note('无法忽略：' + error.message); }
        }]
      ]));
    }
    host.replaceChildren(...rows);
    host.hidden = rows.length === 0;
    applyVersion();
  }

  function applyVersion(){
    const version = document.documentElement.dataset.appVersion || '';
    if (!version) return;
    document.querySelectorAll('.client-version').forEach(node => { node.textContent = version; });
  }

  /* ---------------- 无表头项目模板 ---------------- */
  let templates = [];
  let currentTemplate = null;
  let manualPick = false;
  let detectTimer = null;
  let detectSequence = 0;

  function templateBar(){
    const grab = document.getElementById('grab');
    if (!grab || document.getElementById('project-bar')) return;
    const bar = document.createElement('div');
    bar.id = 'project-bar';
    bar.className = 'project-bar';
    bar.innerHTML = '<label class="project-pick">项目格式 ' +
      '<select id="project-select" aria-label="当前项目格式" title="选择已保存的项目格式"><option value="">自动识别</option></select></label>' +
      '<button type="button" id="mapping-check" class="btn">检查字段对应</button>' +
      '<button type="button" id="manage-formats" class="btn">管理格式</button>' +
      '<span id="project-note" role="status"></span>';
    // v4.7.5: 第一层必须独立横排，不能挤在编号按钮右边被压成竖字。
    (grab.closest('.pbody') || grab.parentElement).prepend(bar);
    bar.querySelector('#project-select').onchange = event => {
      clearTimeout(detectTimer);
      ++detectSequence;
      const id = event.target.value;
      manualPick = Boolean(id);
      currentTemplate = templates.find(t => t.id === id) || null;
      savePref({ templateId: currentTemplate ? currentTemplate.id : '' });
      document.getElementById('project-note').textContent = currentTemplate
        ? '将按「' + currentTemplate.name + '」导入，不再逐批确认'
        : '';
      if (!manualPick) detectTemplate();
    };
    bar.querySelector('#mapping-check').onclick = openMapping;
    bar.querySelector('#manage-formats').onclick = () => {
      const layer = document.createElement('div');
      layer.className = 'local-map-layer';
      const card = document.createElement('div');
      card.className = 'local-map-card';
      const close = document.createElement('button');
      close.textContent = '关闭格式管理';
      close.onclick = () => layer.remove();
      card.append(close);
      /* §12 模板分享：导出/导入格式包，换机或交接给同事用。 */
      const share = document.createElement('div');
      share.className = 'local-map-share';
      const exportBtn = document.createElement('button');
      exportBtn.textContent = '导出格式包';
      exportBtn.onclick = async () => {
        if (!templates.length) { note('当前没有可导出的格式'); return; }
        const name = prompt('导出哪些格式？留空 = 全部', templates.map(t => t.name).join('、'));
        if (name === null) return;
        const targets = templates.filter(t => !name.trim() || name.includes(t.name));
        if (!targets.length) { note('没有匹配的格式'); return; }
        const pack = {format: 'r2v-format-pack', version: 1, templates: []};
        for (const t of targets) {
          try {
            const one = JSON.parse(await api('template_export', {template_id: t.id}));
            pack.templates.push(one);
          } catch (e) { note('导出「' + t.name + '」失败：' + e.message); }
        }
        if (!pack.templates.length) return;
        const blob = new Blob([JSON.stringify(pack, null, 2)], {type: 'application/json'});
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url; link.download = 'r2v-format-pack-' + Date.now() + '.json';
        link.click(); URL.revokeObjectURL(url);
        note('已导出 ' + pack.templates.length + ' 个格式');
      };
      const importBtn = document.createElement('button');
      importBtn.textContent = '导入格式包';
      const importFile = document.createElement('input');
      importFile.type = 'file'; importFile.accept = '.json'; importFile.hidden = true;
      importBtn.onclick = () => importFile.click();
      importFile.onchange = async () => {
        const file = importFile.files?.[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = async (e) => {
          try {
            const payload = JSON.parse(e.target.result);
            const list = Array.isArray(payload) ? payload : (payload.templates || [payload]);
            let ok = 0;
            for (const one of list) {
              try {
                const record = JSON.parse(await api('template_import', {payload: one}));
                ok += 1;
                note('已导入格式「' + record.name + '」');
              } catch (err) { note('导入一个格式失败：' + err.message); }
            }
            if (ok) await refreshTemplates();
          } catch (err) { note('格式包解析失败：' + err.message); }
        };
        reader.readAsText(file);
        importFile.value = '';
      };
      share.append(exportBtn, importBtn, importFile);
      card.append(share);
      const list = document.createElement('div');
      list.className = 'local-map-rows';
      for (const template of templates) {
        const row = document.createElement('div');
        row.className = 'local-map-row';
        const name = document.createElement('span');
        name.textContent = template.name;
        const remove = document.createElement('button');
        remove.textContent = '删除格式';
        remove.onclick = async () => {
          if (!confirm('删除「' + template.name + '」字段设置？已抓取任务和文稿会保留。')) return;
          remove.disabled = true;
          try {
            await api('template_delete', {template_id:template.id});
            if (currentTemplate?.id === template.id) {
              currentTemplate = null;
              manualPick = false;
              document.getElementById('project-select').value = '';
              savePref({templateId:''});
            }
            await refreshTemplates();
            row.remove();
          } catch (error) { note(error.message); remove.disabled = false; }
        };
        const rename = document.createElement('button');
        rename.textContent = '改名';
        rename.onclick = async () => {
          const value = prompt('格式名称', template.name);
          if (!value?.trim()) return;
          try {
            await api('template_rename', {template_id:template.id, name:value.trim()});
            template.name = value.trim(); name.textContent = template.name;
            await refreshTemplates();
          } catch (error) { note(error.message); }
        };
        row.append(name, rename, remove); list.append(row);
      }
      card.append(list); layer.append(card); document.body.append(layer);
    };
  }

  async function refreshTemplates(){
    try {
      const result = await api('template_list');
      templates = JSON.parse(result.message || '[]');
    } catch (_) { templates = []; }
    const select = document.getElementById('project-select');
    if (!select) return;
    const keep = select.value;
    select.replaceChildren(new Option('自动识别', ''));
    for (const t of templates) select.append(new Option(t.name + ' · ' + t.project.toUpperCase(), t.id));
    const remembered = keep || prefs.templateId;
    select.value = remembered && templates.some(t => t.id === remembered) ? remembered : '';
    currentTemplate = templates.find(t => t.id === select.value) || null;
    manualPick = !!select.value;
    if (currentTemplate) setProjectNote('将按「' + currentTemplate.name + '」导入，不再逐批确认');
    if (!manualPick) detectTemplate();
  }

  function setProjectNote(text){
    const node = document.getElementById('project-note');
    if (node) node.textContent = text || '';
  }

  async function detectTemplate(){
    clearTimeout(detectTimer);
    if (manualPick) return;
    const paste = document.getElementById('paste');
    const text = paste ? paste.value : '';
    if (!text.trim()) {
      currentTemplate = null;
      const select = document.getElementById('project-select');
      if (select) select.value = '';
      setProjectNote('');
      return;
    }
    const seq = ++detectSequence;
    detectTimer = setTimeout(async () => {
      if (seq !== detectSequence || manualPick) return;
      try {
        const preview = JSON.parse((await api('column_preview', { text })).message);
        if (seq !== detectSequence || manualPick) return;
        const match = preview.match;
        const select = document.getElementById('project-select');
        currentTemplate = match || null;
        if (select) select.value = match ? match.id : '';
        setProjectNote(match
          ? '已自动匹配「' + match.name + '」；点「立即抓取」按已确认字段导入'
          : (preview.reason || '没有匹配的已保存模板，请先检查字段对应'));
      } catch (error) {
        currentTemplate = null;
        setProjectNote('自动识别失败：' + error.message);
      }
    }, 350);
  }

  /* 字段对应：显示真实内容卡片，优先用已保存模板映射，用户只管确认。 */
  async function openMapping(){
    const paste = document.getElementById('paste');
    const text = paste ? paste.value : '';
    if (!text.trim()) return note('先粘贴任务数据行，再检查字段对应');
    let preview;
    try { preview = JSON.parse((await api('column_preview', { text })).message); }
    catch (error) { return note('无法读取列内容：' + error.message); }
    const cols = preview.columns || [];
    if (!cols.length) return note('没有读到可用列');
    const matched = preview.match;
    const seed = matched?.mapping || guessMapping(cols);
    const options = (multi, selected) => {
      const chosen = new Set((multi ? (Array.isArray(selected) ? selected : []) : [selected])
        .filter(value => Number.isInteger(value)).map(String));
      return cols.map(c => '<option value="' + c.index + '"' +
        (chosen.has(String(c.index)) ? ' selected' : '') + '>' +
        c.label + '（' + c.filled + ' 填写 / ' + c.links + ' 链接）</option>').join('');
    };
    const field = (key, label, multi) => '<label>' + label + (multi ? '（可多选）' : '') +
      '<select data-field="' + key + '"' + (multi ? ' multiple size="3"' : '') + '>' +
      '<option value="">不使用</option>' + options(multi, seed[key]) + '</select></label>';
    const project = matched?.project || 'r2v';
    const body = '<h2>检查字段对应</h2>' +
      '<p class="identity-hint">以下是粘贴内容的真实列。保存后同一项目格式不再逐批确认；列结构一变会重新要求确认。</p>' +
      '<div class="mapping-preview">' + cols.map(c =>
        '<div class="mapping-col"><b>' + c.label + '</b><span>' + c.filled + '/' + c.rows +
        ' 填写 · ' + c.links + ' 链接' + (c.has_count ? ' · 素材数量' : '') + '</span>' +
        '<em>' + esc(c.head || '（空）') + '</em></div>').join('') + '</div>' +
      '<div class="mapping-fields">' +
      field('sample_id', '样本 ID') + field('target', '目标视频') +
      field('image', '参考图片', true) + field('audio', '参考音频', true) +
      field('video', '参考视频', true) +
      field('annotation', '机标全文') + field('caption', '标注成稿') +
      field('instruction', '原始指令') + field('count', '素材数量（可选）') +
      '</div>' +
      '<label>项目格式<select id="map-project">' +
      '<option value="r2v"' + (project === 'r2v' ? ' selected' : '') + '>R2V</option>' +
      '<option value="t2v"' + (project === 't2v' ? ' selected' : '') + '>T2V</option></select></label>' +
      '<label>项目/模板名称<input id="map-name" maxlength="60" value="' +
      esc(matched ? matched.name : '') + '"></label>' +
      '<p class="identity-hint" id="map-match">' + esc(preview.reason || '') + '</p>' +
      '<div class="error-line" id="map-error" role="alert"></div>' +
      '<div class="buttons"><button class="btn" id="map-cancel">取消</button>' +
      '<button class="btn yellow" id="map-save">保存并使用</button></div>';
    showDialog(body, () => {
      document.getElementById('map-cancel').onclick = hideDialog;
      document.getElementById('map-save').onclick = async () => {
        const error = document.getElementById('map-error');
        const mapping = {};
        for (const select of document.querySelectorAll('[data-field]')) {
          if (select.multiple) {
            const values = [...select.selectedOptions]
              .map(option => option.value)
              .filter(value => value !== '')
              .map(Number)
              .filter(value => Number.isInteger(value));
            if (values.length) mapping[select.dataset.field] = values;
          } else if (select.value !== '') {
            mapping[select.dataset.field] = Number(select.value);
          }
        }
        const button = document.getElementById('map-save');
        button.disabled = true; error.textContent = '';
        try {
          const record = JSON.parse((await api('template_save', {
            name:document.getElementById('map-name').value,
            project:document.getElementById('map-project').value,
            mapping, text,
            template_id:matched?.id || undefined,
          })).message);
          hideDialog();
          await refreshTemplates();
          const select = document.getElementById('project-select');
          manualPick = true;
          if (select) { select.value = record.id; }
          currentTemplate = record;
          savePref({ templateId: record.id });
          setProjectNote('将按「' + record.name + '」导入，不再逐批确认');
          note('已保存项目格式「' + record.name + '」，可直接点「立即抓取」');
        } catch (failure) {
          error.textContent = failure.message;
        } finally { button.disabled = false; }
      };
    });
  }

  /* v4.7.5：按整列多数票猜角色，不再由第一个非空单元格替整列拍板。
     参考列整批为空是合法缺省，不参与投票，也不会让后续列前移。 */
  function guessMapping(cols){
    const out = {};
    if (cols[0]) out.sample_id = 0;
    const votes = (col, re) => (col.samples && col.samples.length ? col.samples : [col.head])
      .filter(v => re.test(v || '')).length;
    const ranked = re => cols.filter(c => votes(c, re) > 0)
      .sort((a,b) => votes(b,re) - votes(a,re) || b.links - a.links);
    const VIDEO = /\.(mp4|mov|mkv|webm|m4v)(\?|#|$)/i;
    const IMAGE = /\.(jpe?g|png|webp|gif|bmp|heic)(\?|#|$)/i;
    const AUDIO = /\.(mp3|wav|m4a|aac|flac|ogg|opus)(\?|#|$)/i;
    const target = ranked(VIDEO)[0];
    if (target) out.target = target.index;
    const images = ranked(IMAGE).filter(c => c.index !== out.target);
    const audios = ranked(AUDIO).filter(c => c.index !== out.target && !images.some(i => i.index === c.index));
    const videos = ranked(VIDEO).filter(c => c.index !== out.target &&
      !images.some(i => i.index === c.index) && !audios.some(a => a.index === c.index));
    if (images.length) out.image = images.map(c => c.index);
    if (audios.length) out.audio = audios.map(c => c.index);
    if (videos.length) out.video = videos.map(c => c.index);
    const counters = cols.filter(c => c.has_count);
    if (counters.length) out.count = counters[0].index;
    const longs = cols.filter(c => c.long);
    if (longs.length) {
      out.annotation = longs[0].index;
      if (longs.length > 1) out.caption = longs[1].index;
    }
    return out;
  }

  /* 套用模板时，抓取按钮走模板导入而不是重新猜列。 */
  function installTemplateSubmit(){
    const grab = document.getElementById('grab');
    const paste = document.getElementById('paste');
    if (!grab || grab.dataset.templateHooked) return;
    grab.dataset.templateHooked = '1';
    grab.addEventListener('click', async event => {
      if (!currentTemplate) return;
      event.preventDefault(); event.stopImmediatePropagation();
      const text = paste ? paste.value : '';
      if (!text.trim()) return note('先粘贴任务数据行');
      const rows = document.getElementById('rows');
      const rowText = rows ? rows.value : '';
      const label = grab.textContent;
      grab.disabled = true; grab.textContent = '导入中…';
      try {
        const result = await api('ingest_template', {
          text, template_id:currentTemplate.id, rows:rowText
        });
        const outcome = JSON.parse(result.message);
        note(outcome.message || '已按模板导入');
        if (paste && paste.value === text) paste.value = '';
        if (rows && rows.value === rowText) rows.value = '';
        await reload();
        if (!snapshot.busy && !snapshot.parsing) {
          queueRequested = true;
          await api('start').catch(error => note('任务已导入，开始下载失败：' + error.message));
        }
      } catch (error) {
        note(error.message);
        if (/检查字段对应|字段|列/.test(error.message || '')) await openMapping();
      }
      finally { grab.disabled = false; grab.textContent = label || '立即抓取'; }
    }, true);
  }

  window.__workspaceTemplates = { refreshTemplates, openMapping, current:() => currentTemplate };

  /* ---------------- 初始化 ---------------- */
  loadPrefs().then(() => {
    sideOn = prefs.opinionSide === true;
    installToggle();
    applySide();
  });
  templateBar();
  installTemplateSubmit();
  refreshTemplates();
  noticeHost();

  // 粘贴数据变化时只做模板匹配，不提交；是否下载仍由用户或原自动开关决定。
  document.getElementById('paste')?.addEventListener('input', () => {
    clearTimeout(detectTimer);
    detectTimer = setTimeout(detectTemplate, 250);
  });

  // 每次渲染后重新套用侧栏状态（renderDocs 会按页签重置 hidden）。
  const previousRenderDocs = renderDocs;
  renderDocs = function(){
    const result = previousRenderDocs.apply(this, arguments);
    installToggle();
    applySide();
    return result;
  };

  // 每次状态刷新后更新恢复、坏题和版本提示。
  const previousReload = reload;
  reload = async function(){
    const result = await previousReload.apply(this, arguments);
    updateNotices();
    return result;
  };
  updateNotices();

  addEventListener('resize', () => applySide());

  // 供外部（诊断/测试）查询侧栏、保存屏障和模板状态
  window.__workspacePolish = {
    applySide, flushAll, updateNotices,
    prefs:() => ({ ...prefs }),
    template:() => currentTemplate,
  };
})();
