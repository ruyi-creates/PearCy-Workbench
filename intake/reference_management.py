"""Reference visibility/order, using stable asset IDs; never removes media files."""
import json,os
from pathlib import Path
from .identity import task_key

def read(root):
    if not root:return {}
    path=Path(root)/'_r2v_reference_management.json'
    if not path.exists():return {}
    value=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value,dict):raise ValueError('素材管理记录格式错误，未覆盖原记录')
    return value

def action(tool,task,data):
    known={f"{a['role']}#{a['index']}":a for a in task['assets'] if a['role']!='target_video'}
    ids=data.get('assets',[])
    if not isinstance(ids,list) or not ids or len(ids)!=len(set(ids)) or any(key not in known for key in ids):raise ValueError('请重新选择参考素材；不能删除目标视频')
    if data['action']=='copy_reference_image':
        if len(ids)!=1 or known[ids[0]]['role']!='reference_image':raise ValueError('每次复制一张图片内容；多选请复制原文件')
        path=tool._asset_full_path(task,known[ids[0]])
        if not path or not os.path.isfile(path):raise ValueError('图片尚未下载')
        from .file_clipboard import copy_image
        copy_image(tool.root,path);return '图片内容已复制'
    if not tool.current_batch_dir:raise ValueError('先建立本批保存目录')
    store=read(tool.current_batch_dir);key=task_key(task);config=store.get(key,{'deleted':[],'order':[]});mode=data.get('mode')
    if mode=='delete':config['deleted']=list(dict.fromkeys(config.get('deleted',[])+ids))
    elif mode=='restore':config['deleted']=[x for x in config.get('deleted',[]) if x not in ids]
    elif mode=='order':
        active=set(known)-set(config.get('deleted',[]))
        if set(ids)!=active:raise ValueError('素材列表已变化，请重新排序')
        config['order']=ids
    else:raise ValueError('未知素材操作')
    store[key]=config;path=Path(tool.current_batch_dir)/'_r2v_reference_management.json';tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(store,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(tmp,path)
    if tool.state and mode in ('delete','restore'):
        for asset_id in ids:
            rec=tool.state.get_asset_record(task,known[asset_id])
            if rec is not None:
                if mode=='delete':rec['reference_previous_skip']=rec.get('skip_download',False);rec['skip_download']=True
                else:rec['skip_download']=rec.pop('reference_previous_skip',False)
        tool.state.save()
    return '参考素材已更新，引用编号保持不变'
