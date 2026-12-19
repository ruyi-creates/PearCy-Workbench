/* Match local filenames to missing slots; never assign by selection order. */
(()=>{
 const leaf=path=>String(path).split(/[\\/]/).at(-1);
 const key=name=>{let value=leaf(name);try{value=decodeURIComponent(value)}catch{}return value.normalize('NFKC').toLowerCase().replace(/\s*\(\d+\)(?=\.[^.]+$)/,'')};
 const kind=name=>{const ext=leaf(name).split('.').at(-1).toLowerCase();return ['png','jpg','jpeg','webp','gif','bmp'].includes(ext)?'image':['wav','mp3','flac','ogg'].includes(ext)?'audio':['mp4','mov','mkv','webm'].includes(ext)?'video':null};
 const assetKind=a=>a.role==='image'||a.role==='reference_image'?'image':a.role==='audio'||a.role==='reference_audio'?'audio':'video';
 function plan(paths,assets){
  const seen=new Set(),rows=[];
  for(const path of paths){if(typeof path!=='string'||!path||seen.has(path.toLowerCase()))continue;seen.add(path.toLowerCase());
   const type=kind(path),matches=assets.filter(a=>[a.name,a.source_name].filter(Boolean).some(name=>key(name)===key(path))&&assetKind(a)===type);
   const available=matches.filter(a=>!a.ready),ready=matches.some(a=>a.ready);
   rows.push({path,name:leaf(path),kind:type,asset:available.length===1?available[0].id:'',ignored:!available.length&&ready,reason:!type?'不支持的文件类型':!available.length&&ready?'已就绪，无需重复导入':available.length===1?'文件名对应一致':'请选择对应位置'});
  }
  const counts=new Map();for(const row of rows)if(row.asset)counts.set(row.asset,(counts.get(row.asset)||0)+1);
  for(const row of rows)if(row.asset&&counts.get(row.asset)>1){row.asset='';row.reason='多个文件对应同一素材，请选择其中一份'}
  return rows;
 }
 window.R2VImportMatch={leaf,kind,assetKind,plan};
})();
