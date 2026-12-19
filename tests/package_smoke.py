"""Exercise the actual packaged WebView with synthetic data only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

app = Path('dist') / (os.environ['PEARCY_EXE_NAME'] + '.exe' if sys.platform == 'win32'
                      else 'R2V PearCy.app/Contents/MacOS/PearCy')
with tempfile.TemporaryDirectory() as folder:
    plan = Path(folder) / 'smoke.json'
    plan.write_text(json.dumps([
        dict(name='mixed', js="""
const area=document.getElementById('quality-page');
const runs=[{text:'甲',color:'red'},{text:'乙',color:'blue'}];
R2VRichText.write(area,'甲乙',runs);
const doc=R2VRichText.flattenFrom(area.childNodes,area);
return [doc.text,doc.runs.map(r=>r.color).join(',')];
"""),
        dict(name='paste_multiline_color', js="""
const area=document.getElementById('quality-page');
area.focus();
R2VRichText.write(area,'',[]);
const html='<p><span style="color:#D83931">第一段</span></p><p><br></p><p><span style="color:#245BDB">第二段</span></p>';
const runs=R2VRichText.parseClipboardRuns(html,'第一段\\n\\n第二段');
const sel=window.getSelection();
const r=document.createRange();r.selectNodeContents(area);r.collapse(false);
sel.removeAllRanges();sel.addRange(r);
R2VRichText.insertRuns(area,runs);
const doc=R2VRichText.flattenFrom(area.childNodes,area);
return [doc.text,doc.runs.filter(x=>x.text.trim()).map(x=>x.color).join(',')];
"""),
        dict(name='complete_symbols', js="""
if (typeof tasks !== 'undefined' && !tasks.length) {
 tasks.push({id:'smoke-1',project:'r2v',row:'1',name:'smoke',assets:[],marks:[],selected:[],folder:'',machine:'',caption:'## 自然指令\\n第8秒，镜头顺时针环绕。',draft:'',quality_document:{text:'',runs:[],opinion:''}});
 current='smoke-1';
}
if (typeof docMode !== 'undefined') docMode='quality';
if (typeof setPage === 'function') setPage('review');
if (typeof renderDocs === 'function') renderDocs();
const area=document.getElementById('quality-page');
area.focus();
R2VRichText.write(area,'【注】主体1与图片 2',[{text:'【注】主体1与图片 2',color:'black'}]);
const sel=window.getSelection();
const r=document.createRange();r.selectNodeContents(area);
sel.removeAllRanges();sel.addRange(r);
R2VRichText.editManuscript('symbols');
return R2VRichText.flattenFrom(area.childNodes,area).text;
"""),
        dict(name='opinion_sticky_diff_and_typing', js="""
const area=document.getElementById('quality-page');
R2VRichText.write(area,'## 自然指令\\n第8秒，镜头逆时针环绕并后拉。',[{text:'## 自然指令\\n第8秒，镜头逆时针环绕并后拉。',color:'black'}]);
area.dispatchEvent(new Event('input',{bubbles:true}));
const toggle=document.getElementById('quality-side-toggle');
const sticky=document.getElementById('opinion-sticky');
const pill=document.getElementById('opinion-sticky-pill');
const box=document.getElementById('quality-opinion');
const minBtn=document.getElementById('opinion-sticky-min');
if (!toggle || !sticky || !pill || !box || !minBtn) return ['missing'];
toggle.click();
window.__pearcyRefreshOpinionDiff?.();
const opened=!sticky.hidden;
const diffItems=sticky.querySelectorAll('.op-diff-item').length;
const insertBtn=sticky.querySelector('.op-diff-insert');
if (insertBtn) insertBtn.click();
const focused=document.activeElement===box;
const inserted=box.value;
minBtn.click();
const collapsed=sticky.hidden && !pill.hidden && pill.textContent.includes('改');
const quickColors=[...document.querySelectorAll('#quickPairs .qp-color-dot')].map(n=>n.dataset.qpColor).join(',');
const noToolbarDots=!document.getElementById('section-quick-colors');
const grabText=document.getElementById('grab')?.textContent||'';
return [opened, diffItems>0, focused, inserted, collapsed, quickColors, noToolbarDots, grabText];
"""),
    ]), encoding='utf8')
    subprocess.run([str(app.resolve()), '--acceptance-plan', str(plan)], check=True,
                   timeout=100, env=dict(os.environ, R2V_CLIENT_DATA=folder))
    result = json.loads(Path(str(plan)+'.results').read_text(encoding='utf8'))
    assert result[0]['result'] == dict(ok=True, value=['甲乙', 'red,blue']), result
    assert result[1]['result'] == dict(ok=True, value=['第一段\n\n第二段', 'red,blue']), result
    assert result[2]['result'] == dict(ok=True, value='【注】<主体1>与<图片2>'), result
    v3 = result[3]['result']
    assert v3.get('ok') is True, result
    val = v3['value']
    assert val[0] is True and val[1] is True and val[2] is True, result
    assert '顺时针环绕' in val[3] and '逆时针环绕并后拉' in val[3], result
    assert val[4:] == [True, 'green,red,blue', True, '立即抓取'], result
