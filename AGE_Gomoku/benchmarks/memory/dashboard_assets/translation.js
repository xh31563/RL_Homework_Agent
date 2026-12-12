(() => {
  'use strict';
  const bar=document.createElement('div');bar.id='translation-bar';
  bar.innerHTML='<button id="translate-toggle" type="button" aria-pressed="false">一键中文翻译</button><span id="translate-status" role="status">翻译分析与理由；保留坐标、数值和差异高亮</span>';
  document.body.prepend(bar);
  const style=document.createElement('style');style.textContent='#translation-bar{position:sticky;top:0;z-index:1000;padding:10px 20px;background:#eef6ff;border-bottom:1px solid #cbdced;display:flex;align-items:center;gap:14px;flex-wrap:wrap;font:12px/1.6 system-ui;color:#46627c}#translate-toggle{border:0;border-radius:6px;background:#147d70;color:#fff;padding:9px 15px;cursor:pointer;font:600 13px system-ui}#translate-toggle[aria-pressed=true]{background:#315c9b}.translation-error{font:12px system-ui;color:#a53e30;margin:6px 0}.translation-label{font:11px system-ui;color:#45716d;margin:5px 0}';document.head.append(style);
  const button=document.getElementById('translate-toggle'),status=document.getElementById('translate-status');
  const entries=new WeakMap(),allEntries=new Set(),cache=new Map(),queue=[];let chinese=false,running=0,done=0,failed=0;
  function counts(){status.textContent=chinese?`中文译文（非原始返回） · 已完成 ${done} 组${running||queue.length?' · 正在翻译…':''}${failed?' · '+failed+' 组失败，保留原文；再次切换可重试':''} · 高亮按中文重新比对，可切回原文核对`:'已恢复原文及原始高亮；译文已缓存';}
  function groups(){const pairs=[...document.querySelectorAll('.pair, .diffgrid')].map(group=>{
    if(group.closest('article')?.hidden)return null;
    const nodes=[...group.querySelectorAll(':scope > pre, :scope > .diffcol > pre.difftext')];
    return nodes.length===2?{group,nodes}:null;
  }).filter(Boolean);
    const singles=[...document.querySelectorAll('.objective,.hint,.memory > p')].filter(n=>!n.closest('article')?.hidden&&/[a-z]{3}/i.test(n.textContent)).map(group=>({group,nodes:[group],single:true}));
    return [...pairs,...singles];}
  function apply(entry){if(!entry.nodes.every(n=>n.isConnected))return;
    if(chinese&&entry.result){if(entry.single){const temp=document.createElement('div');temp.innerHTML=entry.result.left;entry.nodes[0].textContent=temp.textContent;}else{entry.nodes[0].innerHTML=entry.result.left;entry.nodes[1].innerHTML=entry.result.right;}}
    else if(!chinese){entry.nodes.forEach((node,i)=>node.innerHTML=entry.original[i]);}
    entry.group.dataset.translation=chinese&&entry.result?'zh':'original';
    const article=entry.group.closest('article');
    if(!entry.single&&article&&chinese&&entry.result&&article.querySelector('[id^="diff-count-"]'))article.querySelector('[id^="diff-count-"]').textContent=entry.result.identical?'中文文字相同':`${entry.result.changes}处中文差异（译文）`;
  }
  async function execute(entry){running++;counts();try{
    const id=JSON.stringify(entry.source);let promise=cache.get(id);
    if(!promise){promise=fetch('/api/translate-pair',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({left:entry.source[0],right:entry.source[1]||''})}).then(async r=>{const x=await r.json();if(!r.ok)throw Error(x.error||'翻译失败');return x;});cache.set(id,promise);}
    entry.result=await promise;done++;apply(entry);
  }catch(error){failed++;cache.delete(JSON.stringify(entry.source));entry.error=String(error);}
    finally{entry.pending=false;running--;counts();pump();}
  }
  function pump(){if(!chinese)return;while(running<3&&queue.length){const entry=queue.shift();if(entry.nodes.every(n=>n.isConnected))execute(entry);else entry.pending=false;}}
  function scan(){if(!chinese)return;for(const {group,nodes,single=false} of groups()){
    let entry=entries.get(group);
    if(!entry||entry.nodes.some((n,i)=>n!==nodes[i])){entry={group,nodes,single,original:nodes.map(n=>n.innerHTML),source:nodes.map(n=>n.textContent),pending:false};entries.set(group,entry);allEntries.add(entry);}
    if(entry.result){if(group.dataset.translation!=='zh')apply(entry);}
    else if(!entry.pending&&!entry.error){entry.pending=true;queue.push(entry);}
  }queue.sort((a,b)=>Math.abs(a.group.getBoundingClientRect().top)-Math.abs(b.group.getBoundingClientRect().top));pump();}
  button.onclick=()=>{chinese=!chinese;button.textContent=chinese?'切回英文原文':'一键中文翻译';button.setAttribute('aria-pressed',String(chinese));
    if(chinese){failed=0;for(const entry of allEntries)entry.error=null;scan();}else{for(const entry of allEntries)apply(entry);if(typeof window.__restoreTraceLanguage==='function')window.__restoreTraceLanguage();}counts();};
  let scheduled=false;
  new MutationObserver(()=>{if(!chinese||scheduled)return;scheduled=true;setTimeout(()=>{scheduled=false;scan();},80);}).observe(document.body,{subtree:true,childList:true});
  document.addEventListener('change',()=>{if(chinese)setTimeout(scan,100)});
  window.__translation={get enabled(){return chinese;},get completed(){return done;},get failed(){return failed;}};
})();
