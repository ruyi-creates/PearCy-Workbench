/* 无表头 T2V 逐列确认（复核 T2V-01D + 抓取改造方案 §四.3 / §五）。
 *
 * 只做一件事：把「后端能接收显式列映射」变成「用户能按内容确认并提交」。
 * - 每列展示真实内容预览，不要求用户手填列号；
 * - 不按列数、列位、长文篇数猜 v1/v2 身份，下拉初始全部为「不使用」；
 * - 字段清单由后端 t2v_preview / t2v_columns 返回，前端不再自带一份顺序与 key；
 * - 只选了一部分 v1/v2 时明确列出缺哪些，需要再点一次才提交，不静默漏列；
 * - 提交失败回到同一弹窗，保留全部选择，只报错不重来；
 * - 确认前不建任务、不下载；取消后原始输入原样保留；
 * - 弹窗打开期间暂停 650ms 自动抓取，避免后台重复提交。
 */
(() => {
  'use strict';
  const root = window;
  const doc = root.document;
  if (!doc || !root.api) return;

  const LABEL_FALLBACK = {
    raw_id: '原始数据ID', sample_id: '数据ID / 样本ID', target: '视频地址',
  };
  const GROUPS = [
    ['identity', '身份列（原始数据ID / 数据ID 二者选一，必填）'],
    ['target', '目标视频（必填）'],
    ['v1', '机标 v1（4 个，只读来源；按内容选择，可留空）'],
    ['v2', '人标 v2（6 个，按内容选择；全部留空表示只有机标）'],
    ['quality', '质检意见（可选）'],
  ];
  const SECTIONS = ['基调', '场景', '主体', '画面元素', '总结', '自然指令'];

  /* 后端字段分组：新版是 identity/target/v1/v2/quality；旧版统一叫 base/extra。
     两种都认，避免后端回滚或旧包混用时字段整组消失、下拉框不渲染。 */
  const groupOf = field => {
    const group = field.group || '';
    if (group === 'base') return field.key === 'target' ? 'target' : 'identity';
    if (group === 'extra') return 'quality';
    return group;
  };

  let busy = false;
  let labels = {};       // 字段中文名来自后端字段清单，提示文字与下拉标题保持一致。
  let lastState = null;  // {text, rows, info, chosen}：失败重开时回填用。

  const labelOf = key => labels[key] || LABEL_FALLBACK[key] || key;
  const esc = value => String(value ?? '').replace(/[&<>"']/g,
    c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

  /* 必填口径与后端 confirm_columns() 一致：视频地址必填；ID 二选一；v1/v2 可留空。 */
  function fieldHint(field) {
    if (field.required) return '（必填）';
    if (field.required_any) return '（必填，与同组另一项二选一）';
    return '（可留空）';
  }

  function columnOptions(columns, selected) {
    const chosen = selected === undefined || selected === null ? '' : String(selected);
    return columns.map(c => {
      const empty = !c.filled;
      const kind = [c.links ? c.links + ' 链接' : '', c.long ? '长文' : '', empty ? '空列' : '']
        .filter(Boolean).join(' · ');
      const text = '第' + (c.index + 1) + '列 · ' + c.filled + '/' + c.rows + ' 填写' +
        (kind ? ' · ' + kind : '') + ' · ' + (c.head ? c.head.slice(0, 34) : '（空）');
      return '<option value="' + c.index + '"' + (empty ? ' disabled' : '') +
        (String(c.index) === chosen ? ' selected' : '') + '>' + esc(text) + '</option>';
    }).join('');
  }

  function fieldSelect(field, columns, chosen) {
    const current = chosen ? chosen[field.key] : undefined;
    return '<label>' + esc(labelOf(field.key)) + fieldHint(field) +
      '<select data-field="' + field.key + '"><option value="">不使用</option>' +
      columnOptions(columns, current) + '</select></label>';
  }

  /* 只选了一部分 v1 / 一部分 v2：把这些字段名列出来，交给用户决定。 */
  function partialSections(chosen, fields) {
    const picked = key => chosen[key] !== undefined;
    const notes = [];
    const v1 = fields.filter(f => groupOf(f) === 'v1');
    const v2 = fields.filter(f => groupOf(f) === 'v2');
    const missingV1 = v1.filter(f => !picked(f.key));
    const missingV2 = v2.filter(f => !picked(f.key));
    if (v1.some(f => picked(f.key)) && missingV1.length) {
      notes.push('机标 v1 缺：' + missingV1.map(f => f.label).join('、'));
    }
    if (v2.some(f => picked(f.key)) && missingV2.length) {
      notes.push('人标 v2 缺：' + missingV2.map(f => f.label).join('、'));
    }
    return notes;
  }

  function openPanel(text, rows, info, state = {}) {
    const columns = info.columns || [];
    const fields = info.fields || [];
    labels = Object.fromEntries(fields.map(f => [f.key, f.label]));
    const chosen = state.chosen || {};
    const body =
      '<h2>确认列对应关系（无表头 T2V）</h2>' +
      '<p class="identity-hint">' + esc(info.reason || '未识别到列名，请按下方真实内容逐列指定。') +
      '<br>确认前不会生成任务、不会开始下载，也不会把内容送进 R2V；原始输入保持不动。</p>' +
      '<div class="mapping-preview">' + columns.map(c =>
        '<div class="mapping-col"><b>第' + (c.index + 1) + '列</b>' +
        '<span>' + c.filled + '/' + c.rows + ' 填写 · ' + c.links + ' 链接' +
        (c.long ? ' · 长文' : '') + '</span>' +
        '<em title="' + esc((c.samples || []).join(' / ')) + '">' + esc(c.head || '（空）') + '</em></div>'
      ).join('') + '</div>' +
      GROUPS.map(([group, title]) => {
        const list = fields.filter(f => groupOf(f) === group);
        if (!list.length) return '';
        return '<p class="t2v-confirm-group">' + esc(title) + '</p>' +
          '<div class="mapping-fields">' + list.map(f => fieldSelect(f, columns, chosen)).join('') + '</div>';
      }).join('') +
      '<div class="error-line" id="t2v-confirm-error" role="alert">' + esc(state.error || '') + '</div>' +
      '<div class="buttons"><button class="btn" id="t2v-confirm-cancel">取消（保留输入）</button>' +
      '<button class="btn yellow" id="t2v-confirm-ok">确认并导入</button></div>';
    root.r2vPauseAuto?.();
    root.showDialog(body, () => {
      const error = doc.getElementById('t2v-confirm-error');
      const button = doc.getElementById('t2v-confirm-ok');
      const cancel = doc.getElementById('t2v-confirm-cancel');
      let partialConfirmed = false;
      cancel.onclick = () => {
        root.hideDialog();
        root.r2vResumeAuto?.();
        if (root.note) root.note('已取消：未生成任务，输入内容原样保留。');
      };
      button.onclick = async () => {
        if (busy) return;
        const result = collect(columns);
        if (result.error) { error.textContent = result.error; return; }
        const partial = partialSections(result.columns, fields);
        if (partial.length && !partialConfirmed) {
          partialConfirmed = true;
          error.textContent = '你只选了一部分文稿列：' + partial.join('；') +
            '。如果确实没有这些列，请再点一次「仍按当前选择导入」。';
          button.textContent = '仍按当前选择导入';
          return;
        }
        error.textContent = '';
        busy = true;
        button.disabled = true;
        cancel.disabled = true;
        button.textContent = '导入中…';
        lastState = {text, rows, info, chosen: {...result.columns}};
        // 提交期间先收起弹窗，避免盖住进度；失败时用 lastState 回到同一弹窗。
        root.hideDialog();
        try {
          await Promise.resolve(root.r2vSubmit?.({semanticColumns: result.columns}));
          root.r2vResumeAuto?.();
        } catch (e) {
          busy = false;
          openPanel(text, rows, info, {
            chosen: lastState.chosen,
            error: (e?.message || '导入未完成') + '；选择已保留，改完可直接重试。',
          });
        } finally {
          busy = false;
          if (button.isConnected) { button.disabled = false; button.textContent = '确认并导入'; }
          if (cancel.isConnected) cancel.disabled = false;
        }
      };
    });
  }

  /* 只做完整性校验，不替用户判断「它一定是哪个字段」。 */
  function collect(columns) {
    const byIndex = new Map(columns.map(c => [c.index, c]));
    const picks = [];
    for (const select of doc.querySelectorAll('#dialog [data-field]')) {
      if (select.value === '') continue;
      picks.push({field: select.dataset.field, index: Number(select.value)});
    }
    const seen = new Map();
    for (const pick of picks) {
      if (!seen.has(pick.index)) seen.set(pick.index, []);
      seen.get(pick.index).push(labelOf(pick.field));
    }
    for (const [index, names] of seen) {
      if (names.length > 1) {
        return {error: '第' + (index + 1) + '列被同时指定为「' + names.join('」「') +
          '」；一个列只能对应一个字段，请重新选择。'};
      }
    }
    const map = Object.fromEntries(picks.map(p => [p.field, p.index]));
    if (map.target === undefined) return {error: '请指定「视频地址」所在列。'};
    if (map.raw_id === undefined && map.sample_id === undefined) {
      return {error: '请指定「原始数据ID」或「数据ID / 样本ID」所在列（二者选一）。'};
    }
    const semantic = Object.keys(map).filter(k => k.startsWith('v1_') || k.startsWith('v2_'));
    if (!semantic.length) return {error: '至少要指定一个 v1 或 v2 字段列。'};
    const target = byIndex.get(map.target);
    if (target && !target.links) {
      return {error: '第' + (map.target + 1) + '列没有任何链接，不像「视频地址」；' +
        '请选择确实含视频链接的列。'};
    }
    const idField = map.sample_id !== undefined ? 'sample_id' : 'raw_id';
    const idCol = byIndex.get(map[idField]);
    if (idCol && idCol.long) {
      return {error: '第' + (map[idField] + 1) + '列是长文，不像「数据ID / 样本ID」；' +
        '请选择编号列。'};
    }
    return {columns: map, error: ''};
  }

  root.R2VT2VConfirm = {
    /* 返回 true 表示已接管本次提交（弹窗已打开），调用方不应继续 ingest。 */
    async gate(text, rows) {
      if (!String(text || '').trim()) return false;
      let info;
      try {
        info = JSON.parse((await root.api('t2v_preview', {text})).message || '{}');
      } catch (_) {
        return false;   // 读不到列信息就交回原流程，由它给出真实错误
      }
      if (info.kind !== 'need_confirm') return false;
      openPanel(text, rows, info);
      return true;
    },
    /* 提交阶段被上游判定失败（非异常路径）时，回到同一弹窗保留选择。 */
    fail(error) {
      if (!lastState || doc.getElementById('t2v-confirm-ok')) return;
      openPanel(lastState.text, lastState.rows, lastState.info, {
        chosen: lastState.chosen,
        error: (error?.message || String(error || '导入未完成')) + '；选择已保留，改完可直接重试。',
      });
    },
    collect,
    open: openPanel,
  };
})();
