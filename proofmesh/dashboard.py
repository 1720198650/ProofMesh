"""Private blackboard view. User-supplied values only enter DOM text nodes."""

PAGE = """<!doctype html>
<html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ProofMesh · 协作黑板</title>
<style>
:root{color-scheme:light;--ink:#162e38;--sea:#156459;--edge:#cedbd6}
*{box-sizing:border-box}body{margin:0;background:#f3f6f3;color:var(--ink);font:16px/1.5 'Inter',system-ui,sans-serif}
main{max-width:960px;margin:0 auto;padding:32px 18px}header,form,.controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{justify-content:space-between}h1{font-size:2rem}h2{font-size:1.1rem}section{padding:18px;margin:16px 0;background:white;border:1px solid var(--edge);border-radius:8px}
button,input,select{font:inherit;padding:6px 10px;border-radius:4px;border:1px solid var(--edge)}button{background:var(--sea);color:white;cursor:pointer}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.6 ui-monospace,monospace}article{border-top:1px solid var(--edge);padding:10px 0}
small{display:block}output{color:#8e3526}mark{background:#ffe9ba;color:#663e00;padding:2px 6px;border-radius:4px}
</style>
<main><header><h1>ProofMesh</h1><form id="auth"><label>访问令牌 <input type="password" id="token" autocomplete="off"></label><button>连接</button></form></header>
<div class="controls"><label>任务 <select id="tasks"></select></label><button id="refresh">刷新</button><span id="state"></span></div>
<output id="message" aria-live="polite"></output><section><h2>证明节点与租约</h2><div id="nodes"></div></section>
<section><h2>失败记录</h2><div id="cache"></div></section><section><h2>合并证明</h2><pre id="proof"></pre></section>
<section><h2>贡献记录</h2><pre id="credits"></pre></section></main>
<script>
const el=id=>document.getElementById(id);
let serial=0;
async function api(path){const t=el('token').value;const r=await fetch(path,{headers:t?{Authorization:'Bearer '+t}:{}});if(!r.ok)throw Error('HTTP '+r.status);return r.json()}
function element(tag,text){const e=document.createElement(tag);e.textContent=text;return e}
async function update(){
 const sequence=++serial;
 try{
  const tasks=await api('/api/tasks');if(sequence!==serial)return;
  const old=el('tasks').value;
  el('tasks').replaceChildren(...tasks.map(t=>new Option(t.module_name,t.task_id)));
  if(tasks.some(t=>t.task_id===old))el('tasks').value=old;
  const id=el('tasks').value;
  const base='/api/tasks/'+id;
  const [task,merged,credits]=id?await Promise.all([api(base),api(base+'/merged'),api(base+'/credits')]):[{nodes:[]},{},{}];
  if(sequence!==serial)return;
  el('message').textContent='';el('state').textContent=id?task.status+' · '+task.backend:'暂无任务';
  el('nodes').replaceChildren();el('cache').replaceChildren();
  for(const n of task.nodes){
   const row=element('article','');row.append(element('strong',n.node_id+' · '),
    element(n.status==='NEEDS_REPLAN'?'mark':'span',n.status),element('small',(n.parent_node_id||'根定理')+' → '+n.statement));
   if(n.depends_on.length)row.append(element('small','依赖节点：'+n.depends_on.join(', ')));
   if(n.planner_guidance)row.append(element('pre','Planner 指导意见：'+n.planner_guidance));
   if(n.claimed_by)row.append(element('small',n.claimed_by+' · '+Math.max(0,Math.ceil(n.lease_expires_at-Date.now()/1000))+' s'));
   el('nodes').append(row);
   for(const f of n.negative_cache){const d=element('details','');d.append(element('summary',n.node_id+' · '+f.failure_class),element('pre',JSON.stringify(f,null,2)));el('cache').append(d)}
  }
  if(!el('cache').childElementCount)el('cache').textContent='暂无记录';
  el('proof').textContent=merged.merged_source||merged.merge_error||'等待所有叶子完成';
  el('credits').textContent=credits.contributors?.length?credits.attribution_markdown:'暂无贡献记录';
 }catch(e){if(sequence===serial)el('message').textContent=e.message}
}
el('auth').onsubmit=e=>{e.preventDefault();update()};el('tasks').onchange=update;el('refresh').onclick=update;
update();setInterval(()=>{if(!document.hidden)update()},5000)
</script></html>"""
