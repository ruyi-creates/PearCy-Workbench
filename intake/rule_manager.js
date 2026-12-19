/* §8.6 规则管理界面：搜索/筛选/启停/编辑/删除/导入导出。
 *
 * 设计要点：
 * - 弹窗内完成所有规则管理，不遮挡主编辑区；
 * - 搜索按名称/匹配内容过滤；筛选按项目；
 * - 每条规则有启停开关、编辑、删除按钮；
 * - 导入/导出按钮放底部，导出生成 JSON 文件下载，导入读取文件；
 * - 编辑表单验证：名称/匹配内容必填，正则有效性在保存时报错。
 */
(function (root) {
  'use strict';
  const doc = root.document;
  if (!doc) return;

  let currentFilter = {search: '', project: ''};
  let editingRuleId = null;

  /* 打开规则管理弹窗 */
  function open() {
    const dialogHtml = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">
        <h3 style="margin:0;font-size:15px">规则管理</h3>
        <button type="button" onclick="document.getElementById('rule-manager-close').click()"
          style="background:none;border:none;font-size:18px;cursor:pointer">×</button>
      </div>
      <div style="display:flex;gap:8px;margin-bottom:12px;flex-wrap:wrap">
        <input type="text" id="rule-search" placeholder="搜索规则名称或匹配内容…"
          style="flex:1;min-width:120px;padding:5px 8px;border:1px solid #ddd;border-radius:4px">
        <select id="rule-filter-project" style="padding:5px 8px;border:1px solid #ddd;border-radius:4px">
          <option value="">全部项目</option>
          <option value="t2v">T2V</option>
          <option value="r2v">R2V</option>
        </select>
        <button type="button" id="rule-add" style="padding:5px 12px;background:#245bdb;color:#fff;
          border:none;border-radius:4px;cursor:pointer">新增规则</button>
      </div>
      <div id="rule-list" style="max-height:400px;overflow-y:auto;margin-bottom:12px">
        <p style="color:#8f959e;font-size:12px">加载中…</p>
      </div>
      <div style="display:flex;gap:8px;align-items:center;border-top:1px solid #eee;padding-top:12px;flex-wrap:wrap">
        <button type="button" id="rule-export" style="padding:5px 12px;border:1px solid #ddd;
          border-radius:4px;cursor:pointer;background:#fff">导出规则包</button>
        <button type="button" id="rule-import" style="padding:5px 12px;border:1px solid #ddd;
          border-radius:4px;cursor:pointer;background:#fff">导入规则包</button>
        <button type="button" id="rule-defaults" style="padding:5px 12px;border:1px solid #ddd;
          border-radius:4px;cursor:pointer;background:#fff">恢复默认</button>
        <label title="只隐藏屏幕标记；规则检查与复制前复查仍在进行"
          style="display:flex;align-items:center;gap:4px;font-size:12px;margin-left:auto">
          <input type="checkbox" id="rule-global-toggle" checked> 显示校对标记
        </label>
        <input type="file" id="rule-import-file" accept=".json" hidden>
      </div>
      <button type="button" id="rule-manager-close" hidden onclick="this.closest('.overlay').hidden=true">关闭</button>
    `;
    root.showDialog(dialogHtml, () => {
      bindSearch();
      bindAdd();
      bindExport();
      bindImport();
      bindGlobalToggle();
      bindDefaults();
      loadList();
    });
  }

  /* 加载规则列表：内置与自定义同屏，共用启停语义 */
  async function loadList() {
    const container = doc.getElementById('rule-list');
    if (!container) return;
    try {
      const payload = JSON.parse(
        (await root.api('proofread_rules', {project: currentFilter.project || ''})).message || '{}');
      const builtin = payload.builtin || [];
      const custom = payload.custom || [];
      const matches = rule => {
        if (!currentFilter.search) return true;
        const q = currentFilter.search.toLowerCase();
        return String(rule.name || '').toLowerCase().includes(q) ||
               String(rule.pattern || '').toLowerCase().includes(q);
      };
      const builtinShown = builtin.filter(matches);
      const customShown = custom.filter(matches);
      if (!builtinShown.length && !customShown.length) {
        container.innerHTML = '<p style="color:#8f959e;font-size:12px;text-align:center;padding:20px">' +
          ((builtin.length || custom.length) ? '没有匹配的规则'
            : '还没有自定义规则，点击「新增规则」创建第一条') + '</p>';
        return;
      }
      container.replaceChildren();
      if (builtinShown.length) {
        const title = doc.createElement('div');
        title.style.cssText = 'font-size:11px;color:#8f959e;margin:2px 0 6px';
        title.textContent = '内置规则 · 可逐条启停（停用后不再显示该类问题，检查仍会运行）';
        container.append(title);
        for (const rule of builtinShown) container.append(renderBuiltinItem(rule));
      }
      if (customShown.length) {
        const title = doc.createElement('div');
        title.style.cssText = 'font-size:11px;color:#8f959e;margin:12px 0 6px';
        title.textContent = '自定义规则 · 可编辑生效范围';
        container.append(title);
        for (const rule of customShown) container.append(renderRuleItem(rule));
      }
    } catch (e) {
      container.innerHTML = '<p style="color:#e8542f;font-size:12px">加载失败：' +
        escapeHtml(e.message || String(e)) + '</p>';
    }
  }

  /* 内置规则条目：只有启停，没有编辑/删除（规则本体在引擎内） */
  function renderBuiltinItem(rule) {
    const item = doc.createElement('div');
    item.style.cssText = 'padding:8px 10px;border:1px solid #e5e5e5;border-radius:6px;margin-bottom:6px;' +
      'background:' + (rule.enabled ? '#fff' : '#fafbfc');
    const levelColor = rule.level === 'error' ? '#e8542f' :
                       rule.level === 'warn' || rule.level === 'serious' ? '#d83931' :
                       rule.level === 'format' ? '#8f959e' : '#de7802';
    item.innerHTML =
      '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px">' +
        '<div style="flex:1;min-width:0;font-size:13px">' +
          '<span style="display:inline-block;width:8px;height:8px;border-radius:50%;' +
            'background:' + levelColor + ';margin-right:6px"></span>' +
          escapeHtml(rule.name) +
          '<span style="font-size:11px;color:#8f959e;margin-left:6px">' +
            escapeHtml(rule.id) + '</span>' +
        '</div>' +
        '<label style="display:flex;align-items:center;cursor:pointer;font-size:12px;flex:none">' +
          '<input type="checkbox" data-builtin-id="' + escapeHtml(rule.id) + '" ' +
            (rule.enabled ? 'checked' : '') + ' style="margin-right:4px">启用' +
        '</label>' +
      '</div>';
    item.querySelector('input[type=checkbox]').onchange = async event => {
      const enabled = event.target.checked;
      try {
        await root.api('rule_builtin_toggle', {rule_id: rule.id, enabled});
        root.note?.('内置规则「' + rule.name + '」已' + (enabled ? '启用' : '停用'));
        root.R2VProofread?.loadRules?.(await currentRules());
      } catch (e) {
        root.note?.(e.message || '操作失败');
        event.target.checked = !enabled;
      }
    };
    return item;
  }

  /* 取一份最新规则视图，供校对层继承停用状态 */
  async function currentRules() {
    try {
      return JSON.parse((await root.api('proofread_rules',
        {project: currentFilter.project || ''})).message || '{}');
    } catch (_) { return {builtin: [], custom: [], disabled_builtin: []}; }
  }

  /* 渲染单条规则条目 */
  function renderRuleItem(rule) {
    const item = doc.createElement('div');
    item.style.cssText = 'padding:10px;border:1px solid #e5e5e5;border-radius:6px;margin-bottom:8px';
    const enabled = !!rule.enabled;
    const projectLabel = rule.project === 't2v' ? 'T2V' : 'R2V';
    const docsLabel = (rule.docs || []).map(d =>
      d === 'machine' ? '机标' : d === 'annotated' ? '标注' : '质检').join('/');
    const fieldsLabel = (rule.fields || []).join('/');
    const levelColor = rule.level === 'error' ? '#e8542f' :
                       rule.level === 'warn' ? '#d83931' : '#8f959e';
    item.innerHTML =
      '<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px">' +
        '<div style="flex:1;min-width:0">' +
          '<div style="font-weight:600;font-size:13px;margin-bottom:4px">' +
            '<span style="display:inline-block;width:8px;height:8px;border-radius:50%;' +
              'background:' + levelColor + ';margin-right:6px"></span>' +
            escapeHtml(rule.name) +
          '</div>' +
          '<div style="font-size:11px;color:#5f6368;margin-bottom:3px">' +
            '<code style="background:#f4f7fb;padding:1px 4px;border-radius:3px">' +
              escapeHtml(rule.pattern) + '</code>' +
            ' <span style="opacity:.6">·</span> ' + escapeHtml(rule.match) +
          '</div>' +
          '<div style="font-size:11px;color:#8f959e">' +
            projectLabel + ' · ' + docsLabel + ' · ' + fieldsLabel +
          '</div>' +
        '</div>' +
        '<div style="display:flex;gap:6px;flex:none;align-items:center">' +
          '<label style="display:flex;align-items:center;cursor:pointer;font-size:12px">' +
            '<input type="checkbox" data-rule-id="' + rule.id + '" ' +
              (enabled ? 'checked' : '') + ' style="margin-right:4px">启用' +
          '</label>' +
          '<button type="button" data-edit="' + rule.id + '" style="padding:3px 8px;' +
            'font-size:11px;border:1px solid #ddd;border-radius:4px;cursor:pointer;background:#fff">编辑</button>' +
          '<button type="button" data-delete="' + rule.id + '" style="padding:3px 8px;' +
            'font-size:11px;border:1px solid #e8542f;color:#e8542f;border-radius:4px;' +
            'cursor:pointer;background:#fff">删除</button>' +
        '</div>' +
      '</div>';
    // 启停
    item.querySelector('input[type=checkbox]').onchange = async (event) => {
      const enabled = event.target.checked;
      try {
        await root.api('rule_toggle', {rule_id: rule.id, enabled});
        root.R2VRuleHighlight?.loadRules?.(rule.project);
        root.note?.('规则已' + (enabled ? '启用' : '停用'));
      } catch (e) {
        root.note?.(e.message || '操作失败');
        event.target.checked = !enabled;
      }
    };
    // 编辑
    item.querySelector('[data-edit]').onclick = () => openEditForm(rule);
    // 删除
    item.querySelector('[data-delete]').onclick = async () => {
      if (!confirm('确定删除规则「' + rule.name + '」？此操作不可撤销。')) return;
      try {
        await root.api('rule_delete', {rule_id: rule.id});
        root.R2VRuleHighlight?.loadRules?.(rule.project);
        root.note?.('规则已删除');
        loadList();
      } catch (e) {
        root.note?.(e.message || '删除失败');
      }
    };
    return item;
  }

  /* 打开新增/编辑表单 */
  function openEditForm(rule) {
    editingRuleId = rule?.id || null;
    const isEdit = !!rule;
    const formHtml = `
      <h3 style="margin:0 0 12px;font-size:15px">${isEdit ? '编辑规则' : '新增规则'}</h3>
      <form id="rule-form" style="display:flex;flex-direction:column;gap:10px">
        <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
          <span>规则名称（必填）</span>
          <input type="text" name="name" required maxlength="50"
            value="${isEdit ? escapeAttr(rule.name) : ''}"
            placeholder="例如：时间戳必须递增"
            style="padding:6px 8px;border:1px solid #ddd;border-radius:4px">
        </label>
        <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
          <span>匹配内容（必填，关键词或正则表达式）</span>
          <input type="text" name="pattern" required
            value="${isEdit ? escapeAttr(rule.pattern) : ''}"
            placeholder="例如：第\d+秒 或 时间戳"
            style="padding:6px 8px;border:1px solid #ddd;border-radius:4px;font-family:monospace">
        </label>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
            <span>匹配方式</span>
            <select name="match" style="padding:6px 8px;border:1px solid #ddd;border-radius:4px">
              <option value="keyword" ${isEdit && rule.match === 'keyword' ? 'selected' : ''}>关键词</option>
              <option value="regex" ${isEdit && rule.match === 'regex' ? 'selected' : ''}>正则表达式</option>
            </select>
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
            <span>提示级别</span>
            <select name="level" style="padding:6px 8px;border:1px solid #ddd;border-radius:4px">
              <option value="info" ${isEdit && rule.level === 'info' ? 'selected' : ''}>提示</option>
              <option value="warn" ${isEdit && rule.level === 'warn' ? 'selected' : ''}>警告</option>
              <option value="error" ${isEdit && rule.level === 'error' ? 'selected' : ''}>错误</option>
            </select>
          </label>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
            <span>文字颜色</span>
            <select name="ink" style="padding:6px 8px;border:1px solid #ddd;border-radius:4px">
              ${['red','orange','yellow','green','blue','purple','gray','black'].map(c =>
                `<option value="${c}" ${isEdit && rule.ink === c ? 'selected' : ''}>${c}</option>`
              ).join('')}
            </select>
          </label>
          <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
            <span>高亮底色</span>
            <select name="highlight" style="padding:6px 8px;border:1px solid #ddd;border-radius:4px">
              ${['yellow','orange','red','green','blue','purple','gray','black'].map(c =>
                `<option value="${c}" ${isEdit && rule.highlight === c ? 'selected' : ''}>${c}</option>`
              ).join('')}
            </select>
          </label>
        </div>
        <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
          <span>生效项目</span>
          <select name="project" style="padding:6px 8px;border:1px solid #ddd;border-radius:4px">
            <option value="t2v" ${isEdit && rule.project === 't2v' ? 'selected' : ''}>T2V</option>
            <option value="r2v" ${isEdit && rule.project === 'r2v' ? 'selected' : ''}>R2V</option>
          </select>
        </label>
        <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
          <span>生效模板（留空=全部模板）</span>
          <input type="text" name="template" maxlength="60"
            value="${isEdit ? escapeAttr(rule.template || '') : ''}"
            placeholder="留空表示对该项目所有模板生效"
            style="padding:6px 8px;border:1px solid #ddd;border-radius:4px">
        </label>
        <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
          <span>生效工作稿（可多选）</span>
          <div style="display:flex;gap:12px;flex-wrap:wrap">
            ${['machine','annotated','quality'].map(d =>
              `<label style="display:flex;align-items:center;gap:4px;font-weight:400">
                <input type="checkbox" name="docs" value="${d}"
                  ${isEdit && rule.docs?.includes(d) ? 'checked' : ''}>
                ${d === 'machine' ? '机标' : d === 'annotated' ? '标注' : '质检'}
              </label>`
            ).join('')}
          </div>
        </label>
        <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
          <span>生效字段（可多选，不选=全部六栏）</span>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            ${['基调','场景','主体','画面元素','总结','自然指令'].map(f =>
              `<label style="display:flex;align-items:center;gap:4px;font-weight:400">
                <input type="checkbox" name="fields" value="${f}"
                  ${isEdit && rule.fields?.includes(f) ? 'checked' : ''}>
                ${f}
              </label>`
            ).join('')}
          </div>
        </label>
        <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
          <span>正确示例（可选）</span>
          <input type="text" name="example_ok" maxlength="200"
            value="${isEdit ? escapeAttr(rule.example_ok || '') : ''}"
            placeholder="例如：第1秒…第2秒"
            style="padding:6px 8px;border:1px solid #ddd;border-radius:4px">
        </label>
        <label style="display:flex;flex-direction:column;gap:4px;font-size:12px">
          <span>错误示例（可选，高亮时显示）</span>
          <input type="text" name="example_bad" maxlength="200"
            value="${isEdit ? escapeAttr(rule.example_bad || '') : ''}"
            placeholder="例如：第2秒…第1秒"
            style="padding:6px 8px;border:1px solid #ddd;border-radius:4px">
        </label>
        <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:8px">
          <button type="button" id="rule-form-cancel" style="padding:6px 14px;border:1px solid #ddd;
            border-radius:4px;cursor:pointer;background:#fff">取消</button>
          <button type="submit" style="padding:6px 14px;background:#245bdb;color:#fff;
            border:none;border-radius:4px;cursor:pointer">${isEdit ? '保存修改' : '创建规则'}</button>
        </div>
      </form>
    `;
    root.showDialog(formHtml, () => {
      doc.getElementById('rule-form-cancel').onclick = () => {
        hideDialog();
        loadList();
      };
      doc.getElementById('rule-form').onsubmit = async (event) => {
        event.preventDefault();
        const formData = new FormData(event.target);
        const record = {
          name: formData.get('name'),
          pattern: formData.get('pattern'),
          match: formData.get('match'),
          level: formData.get('level'),
          ink: formData.get('ink'),
          highlight: formData.get('highlight'),
          project: formData.get('project'),
          template: String(formData.get('template') || '').trim(),
          docs: formData.getAll('docs'),
          fields: formData.getAll('fields'),
        };
        try {
          await root.api('rule_save', {rule: record, rule_id: editingRuleId});
          root.note?.(isEdit ? '规则已保存' : '规则已创建');
          hideDialog();
          root.R2VRuleHighlight?.loadRules?.(record.project);
          loadList();
        } catch (e) {
          alert('保存失败：' + (e.message || String(e)));
        }
      };
    });
  }

  /* 绑定搜索/筛选 */
  function bindSearch() {
    const searchInput = doc.getElementById('rule-search');
    const projectSelect = doc.getElementById('rule-filter-project');
    if (searchInput) {
      searchInput.oninput = () => {
        currentFilter.search = searchInput.value;
        loadList();
      };
    }
    if (projectSelect) {
      projectSelect.onchange = () => {
        currentFilter.project = projectSelect.value;
        loadList();
      };
    }
  }

  /* 绑定新增 */
  function bindAdd() {
    const btn = doc.getElementById('rule-add');
    if (btn) btn.onclick = () => openEditForm(null);
  }

  /* 绑定导出 */
  function bindExport() {
    const btn = doc.getElementById('rule-export');
    if (!btn) return;
    btn.onclick = async () => {
      try {
        const pack = JSON.parse((await root.api('rule_export', {})).message);
        const blob = new Blob([JSON.stringify(pack, null, 2)], {type: 'application/json'});
        const url = URL.createObjectURL(blob);
        const link = doc.createElement('a');
        link.href = url;
        link.download = 'rule-pack-' + Date.now() + '.json';
        link.click();
        URL.revokeObjectURL(url);
        root.note?.('规则包已导出');
      } catch (e) {
        root.note?.('导出失败：' + (e.message || String(e)));
      }
    };
  }

  /* 绑定导入 */
  function bindImport() {
    const btn = doc.getElementById('rule-import');
    const fileInput = doc.getElementById('rule-import-file');
    if (!btn || !fileInput) return;
    btn.onclick = () => fileInput.click();
    fileInput.onchange = async (event) => {
      const file = event.target.files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = async (e) => {
        try {
          const payload = JSON.parse(e.target.result);
          const replace = confirm('导入规则包：\n\n' +
            '确定 = 替换同名规则（按 ID 匹配）\n' +
            '取消 = 同名规则新建版本（保留原规则）');
          const result = await root.api('rule_import', {payload, replace});
          const parsed = JSON.parse(result.message || '{}');
          root.note?.('导入完成：新增 ' + (parsed.added || 0) +
            '，替换 ' + (parsed.replaced || 0));
          loadList();
          root.R2VRuleHighlight?.loadRules?.();
        } catch (err) {
          root.note?.('导入失败：' + (err.message || String(err)));
        }
      };
      reader.readAsText(file);
      fileInput.value = '';
    };
  }

  /* 总开关只控制标记显示，不停用检查；停用请用每条规则的启停开关。 */
  function bindGlobalToggle() {
    const toggle = doc.getElementById('rule-global-toggle');
    if (!toggle) return;
    toggle.checked = root.R2VProofread?.enabled !== false;
    toggle.onchange = () => {
      root.R2VProofread?.setEnabled?.(toggle.checked);
      root.note?.(toggle.checked
        ? '已显示校对标记；规则检查仍在进行'
        : '已隐藏校对标记；规则检查与复制前复查仍在进行，未停用任何规则');
    };
  }

  function bindDefaults() {
    const button = doc.getElementById('rule-defaults');
    if (!button) return;
    button.onclick = async () => {
      if (!confirm('恢复默认：删除全部用户自定义规则？内置规则、作业数据和颜色不受影响。')) return;
      try {
        const result = JSON.parse((await root.api('rule_defaults', {})).message || '{}');
        root.note?.('已恢复默认，移除 ' + (result.removed || 0) + ' 条自定义规则');
        root.R2VRuleHighlight?.loadRules?.();
        root.R2VProofread?.refresh?.({force: true});
        loadList();
      } catch (error) {
        root.note?.('恢复默认失败：' + (error.message || error));
      }
    };
  }

  function hideDialog() {
    const layer = doc.getElementById('dialog-layer');
    if (layer) layer.hidden = true;
  }

  function escapeHtml(value) {
    return String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function escapeAttr(value) {
    return escapeHtml(value).replace(/"/g, '&quot;');
  }

  root.R2VRuleManager = {open};
})(typeof globalThis !== 'undefined' ? globalThis : this);
