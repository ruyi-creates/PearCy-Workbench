import tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from intake.reference_management import action,read

class ReferenceManagementTests(unittest.TestCase):
 def test_delete_restore_order_and_target_protection(self):
  with tempfile.TemporaryDirectory() as root:
   task={'task_uid':'stable','sample_id':'sample','assets':[{'role':'target_video','index':1},{'role':'reference_image','index':1},{'role':'reference_image','index':2}]}
   tool=SimpleNamespace(current_batch_dir=root,state=None)
   ids=['reference_image#1','reference_image#2']
   for mode,items in [('order',list(reversed(ids))),('delete',ids),('restore',ids[:1])]:action(tool,task,{'action':'reference_manage','mode':mode,'assets':items})
   record=next(iter(read(root).values()));self.assertEqual(record['order'],list(reversed(ids)));self.assertEqual(record['deleted'],ids[1:]);self.assertEqual(task['assets'][1]['index'],1)
   with self.assertRaises(ValueError):action(tool,task,{'action':'reference_manage','mode':'delete','assets':['target_video#1']})
   with self.assertRaises(ValueError):action(tool,task,{'action':'reference_manage','mode':'order','assets':[]})
