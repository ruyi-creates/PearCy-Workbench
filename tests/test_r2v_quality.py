import csv, io, json, os, tempfile, unittest
from unittest.mock import patch
from pathlib import Path
from intake import parser, r2v_quality
from intake.review_ui import ReviewMixin
from intake.identity import task_key

class QualityTests(unittest.TestCase):
 def document(self):
  return {'text':'## 主体\n<主体1>你好！\n第3秒，切镜。','runs':[{'text':'## 主体\n<主体1>你','color':'black'},{'text':'好','color':'#00FF00'},{'text':'！\n第3秒，切镜。','color':'black'}]}
 def test_quoted_newlines_and_z_aa(self):
  row=['x_sample','多类图参考','多主体','2/0/0','https://example.invalid/1.jpg\nhttps://example.invalid/2.jpg','','','https://example.invalid/t.mp4']+['']*18+['标注员成稿']
  row[25]='## 任务类型\n人物参考\n## 输入描述\n<图片1>\n## 自然指令\n0-5秒，走路。'
  out=io.StringIO();csv.writer(out,delimiter='\t').writerow(row)
  tasks,_=parser.parse_table_text(out.getvalue());t=tasks[0]
  self.assertEqual(t['existing_caption'],'标注员成稿');self.assertEqual(t['machine_annotation'],row[25]);self.assertEqual(len(t['assets']),3)
 def test_save_reopen_and_task_isolation(self):
  with tempfile.TemporaryDirectory() as batch:
   r2v_quality.save(batch,'a',self.document());r2v_quality.save(batch,'b',{'text':'另一题','runs':[{'text':'另一题','color':'black'}]})
   self.assertEqual(r2v_quality.load(batch)['a'],self.document());self.assertEqual(r2v_quality.load(batch)['b']['text'],'另一题')
 def test_history_preserves_colors_and_saves_before_restore(self):
  with tempfile.TemporaryDirectory() as batch, patch.dict(os.environ, {'R2V_CLIENT_DATA': batch}):
   original=self.document()
   edited={'text':'当前','runs':[{'text':'当前','color':'red'}]}
   r2v_quality.save(batch,'a',edited,initial=original)
   self.assertEqual(r2v_quality.versions(batch,'a')[0]['document'],original)
   r2v_quality.save(batch,'a',original,restore=True)
   self.assertEqual(r2v_quality.versions(batch,'a')[0]['document'],edited)
   self.assertEqual(r2v_quality.load(batch)['a'],original)
   self.assertEqual(r2v_quality.versions(batch,'b'),[])
 def test_clipboard_one_cell_exact_colors_and_tags(self):
  text,html=r2v_quality.clipboard(self.document());self.assertEqual(text,self.document()['text']);self.assertEqual(html.count('<td '),1);self.assertIn('#00FF00',html);self.assertIn('&lt;主体1&gt;',html);self.assertNotIn('\t',text)
 def test_mismatched_runs_rejected(self):
  doc=self.document();doc['text']='不相同'
  with self.assertRaises(ValueError):r2v_quality.validate(doc)
 def test_native_action_uses_backend_and_keeps_original(self):
  class Server:
   def finish(self,*args):self.result=args
  class Tool(ReviewMixin):
   def _publish_review(self,**kw):pass
  with tempfile.TemporaryDirectory() as batch:
   tool=Tool();tool.current_batch_dir=batch;tool.tasks=[{'sample_id':'test','machine_annotation':'机标','existing_caption':'原稿'}];tool._review_server=Server()
   t=tool.tasks[0];tid=task_key(t)
   tool._review_action({'id':'save','data':{'action':'save_quality_document','task':tid,'document':self.document()}})
   self.assertTrue(tool._review_server.result[1]);self.assertEqual(r2v_quality.load(batch)[tid],self.document());self.assertEqual(t['existing_caption'],'原稿')

 def test_startup_denied_directory_does_not_abort(self):
  import ast
  from types import SimpleNamespace
  tree=ast.parse((Path(__file__).resolve().parents[1]/'app.py').read_text(encoding='utf-8'))
  method=next(node for cls in tree.body if isinstance(cls,ast.ClassDef) and cls.name=='App' for node in cls.body if isinstance(node,ast.FunctionDef) and node.name=='_restore_last_batch')
  namespace={};exec(compile(ast.Module(body=[method],type_ignores=[]),'startup','exec'),namespace)
  def denied():raise PermissionError('Downloads denied')
  tool=SimpleNamespace(_restore_last_batch_available=denied,_set_info=lambda value:None,_set_status=lambda value:None)
  namespace['_restore_last_batch'](tool)
  self.assertIn('下载目录',tool._startup_notice)

 def test_opinion_roundtrip_keeps_manuscript_and_colors(self):
  with tempfile.TemporaryDirectory() as batch:
   doc={**self.document(),'opinion':'第3秒：核对左右手。\n请返修。'}
   r2v_quality.save(batch,'task',doc)
   self.assertEqual(r2v_quality.load(batch)['task'],doc)
   self.assertEqual(r2v_quality.clipboard(doc)[0],self.document()['text'])
 def test_invalid_opinion_rejected(self):
  with self.assertRaises(ValueError):r2v_quality.validate({**self.document(),'opinion':123})
