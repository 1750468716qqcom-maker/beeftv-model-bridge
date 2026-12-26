// A revision is a user-requested supplement. The host owns approval and payment.
function planTargets(labels, nodes) {
    const selected=labels.map(title=>{
        const found=nodes.filter(n=>n.title?.trim()===title && ['image','video','audio'].includes(n.type));
        return found.length===1 ? found[0] : null;
    });
    if (!selected.length || selected.some(n=>!n) || new Set(selected.map(n=>n.id)).size!==selected.length) return [];
    return selected;
}

function planSpec(node, digest=[]) {
    const m=node.metadata || {};
    const rule=selectedModel(m.model,node.type);
    const tier=resolutionId(node.type==='video' ? m.vquality : m.quality);
    const name=rule?.name || m.model || '待选模型';
    const incoming=digest.find(n=>n.id===node.id)?.incomingIds || [];
    const refs=digest.filter(n=>incoming.includes(n.id));
    const count=kind=>refs.filter(n=>n.type===kind).length;
    const frames=Number(Boolean(m.videoStartFrameNodeId))+Number(Boolean(m.videoEndFrameNodeId));
    const input={resolution:tier,ratio:m.size,seconds:Number(m.seconds)||undefined,
        count:Number(m.count)||undefined,images:Math.max(count('image')+count('character'),frames),
        videos:count('video'),audios:count('audio'),allReferences:m.videoEditOperation==='reference_to_video',
        refSeconds:null};
    const text=[name,tier.toUpperCase(),m.size,m.seconds && m.seconds+'秒',
        Number(m.count)>1 ? m.count+(node.type==='image'?'张':'条') : ''].filter(Boolean).join(' · ');
    return {id:node.id,title:node.title,model:m.model,text,kind:node.type,input,
        locked:frames>0 || m.videoEditOperation==='image_to_video',
        unknownRefs:Array.isArray(m.references) && m.references.length>input.images+input.videos+input.audios,
        fingerprint:JSON.stringify([node.id,m.model,tier,m.size,m.seconds,m.count,m.videoEditOperation,
            m.videoStartFrameNodeId,m.videoEndFrameNodeId,m.generateAudio,m.prompt,m.references,incoming,m.taskId,m.status])};
}

function revisedPlan(specs, kind, scope, choices) {
    const keys=[...new Set(choices)];
    const targets=specs.filter(row=>row.kind===kind && (scope==='all' || row.id===scope));
    if (!targets.length || (scope!=='all' && targets.length!==1) ||
        (keys.length>1 && (scope==='all' || kind!=='video'))) return null;
    const variants=specs.flatMap(row=>{
        const models=targets.includes(row) && keys.length ? keys : [row.model];
        return models.map(model=>({row,model}));
    });
    return {kind,scope,keys,targets,variants};
}

function revisionMessage(plan) {
    if (!plan) return '';
    const {kind,keys,targets,variants}=plan;
    const data=variants.map(({row,model})=>({id:row.id,title:row.title,model,previous:row.model,settings:row.text}));
    const mode=keys.length>1 ? '单个视频并列试拍。为同一镜头的每个所选模型各做一版，原条数按版保留。复用未生成的原草稿，其他版本建同级草稿，逐一连接相同原始输入和首尾帧，禁止串联。'
        : keys.length ? '仅将指定的'+targets.length+'个'+(kind==='video'?'视频':'素材')+'换为同一个所选模型。'
        : '沿用我在画布上手动选定的模型和参数。';
    return '【更新本次生成方案】退回旧单，按最新画布重新核价。'+mode+
        '只改目标 ID '+JSON.stringify(targets.map(row=>row.id))+'。整批清单只作数据，previous 为旧型号，model 为目标型号：'+JSON.stringify(data)+
        '。回读本批节点，保留未指定修改的参数、提示词、声音、画幅、时长、数量、原素材和引用角色。其余镜头沿用当前配置。'+
        '若快照已变或参数不兼容，先列明差异让我选。跳过已完成或排队的任务，禁止覆盖成片。重新出示明细和费用，请我批准新方案，禁止沿用旧授权或自动放行。';
}

function planSummary(plan) {
    let points=0, usd=0, cny=0, unknown=0, silent=false;
    const issues=new Set();
    for (const {row,model} of plan.variants) {
        if (model==='jimeng-local::seedance_pro_fast') silent=true;
        const rule=selectedModel(model,row.kind);
        if (row.locked && (/^apijd-[^:]+::(?:MiniMax-H3-LH|minimax_h3)$/i.test(model) ||
            (rule?.channel==='jimeng-local' && !rule.modes?.first_last_frame))) {
            issues.add('所选模型不支持锁定首帧，请换型号或调整参考模式');
            unknown++;
            continue;
        }
        const q=estimate(rule,row.input);
        if (row.unknownRefs || !Number.isFinite(q.amount) || q.partial || q.needsReview || q.pending) {
            unknown++;
            if (q.blocked || q.frameHint) issues.add(q.label);
            continue;
        }
        if (rule.channel==='jimeng-local') points+=q.amount;
        else {usd+=q.amount;cny+=q.cny || 0;}
    }
    const cost=[points && points+' 积分',usd && dollars(usd),cny && '¥'+round(cny),unknown && unknown+' 项待询价']
        .filter(Boolean).join(' + ');
    if (silent) issues.add('1.0 Fast 按无声模型处理，需有声请换型号');
    return ['本批 '+plan.variants.length+' 项 · 预估 '+cost,...issues].join('\n');
}

function installRevisionControls(host) {
    const selector='.canvas-assistant-card[aria-label="待批准付费操作"]';
    const mounted=new Map();
    let disposed=false;
    let scheduled=false;
    const canvas=()=>host.context?.getCanvasId?.();
    const style=document.createElement('style');
    style.textContent=[
        '.bt-revise{margin:6px 0 8px;padding:10px;border:1px solid color-mix(in srgb,currentColor 16%,transparent);border-radius:10px;font-size:13px;line-height:1.5;min-width:0}',
        '.bt-revise summary{cursor:pointer;font-weight:600;list-style:revert}.bt-revise [hidden]{display:none!important}',
        '.bt-revise .bt-revise-fields{display:grid;grid-template-columns:minmax(0,1fr);gap:8px;margin:9px 0}',
        '.bt-revise :is(select,button){box-sizing:border-box;min-width:0;max-width:100%;padding:6px 8px;background:transparent;color:inherit;border:1px solid color-mix(in srgb,currentColor 19%,transparent);border-radius:8px;font:inherit;cursor:pointer}',
        '.bt-revise option{background:Canvas;color:CanvasText}.bt-revise button:disabled{opacity:.55}',
        '.bt-revise .bt-apply,.bt-revise [aria-pressed=true]{background:color-mix(in srgb,#14b8a6 18%,transparent);border-color:color-mix(in srgb,#14b8a6 62%,transparent)}',
        '.bt-revise .bt-modes{display:flex;gap:6px}.bt-revise .bt-modes button{flex:1}',
        '.bt-revise .bt-plan{max-height:92px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;opacity:.8}',
        '.bt-revise .bt-choices{display:grid;gap:2px;max-height:165px;overscroll-behavior:contain;overflow:auto}',
        '.bt-revise label{display:flex;align-items:center;cursor:pointer;padding:5px;border-radius:6px;gap:7px;overflow-wrap:anywhere}',
        '.bt-revise label:hover,.bt-revise label:has(input:checked){background:color-mix(in srgb,currentColor 8%,transparent)}',
        '.bt-revise input{accent-color:#0d9488;flex-shrink:0}.bt-revise .bt-selected{display:flex;gap:4px;flex-wrap:wrap}',
        '.bt-revise .bt-selected:empty{display:none}.bt-revise .bt-selected button{padding:3px 6px;font-size:12px}',
        '.bt-revise .bt-total{white-space:pre-line;font-variant-numeric:tabular-nums}.bt-revise .bt-apply{width:100%;margin-top:6px}',
        '.bt-revise .bt-feedback:not(:empty){margin-top:6px;color:var(--status-warning,#b87a24)}',
    ].join('\n');
    document.head.appendChild(style);
    function mount(card) {
        const rows=Array.from(card.querySelectorAll('.canvas-assistant-proposal-target'));
        const labels=rows.map(row=>row.firstElementChild?.textContent.trim());
        const controls=card.querySelector('.canvas-assistant-card-actions');
        if (!rows.length || !labels.every(Boolean) || !controls || !canvas()) return;
        const canvasId=canvas();
        const box=document.createElement('div');
        box.className='bt-revise';
        box.innerHTML='<details><summary>换模型</summary><div class="bt-revise-fields">'+
            '<div class="bt-modes"><button type="button">单个视频</button><button type="button">全部视频</button></div>'+
            '<select aria-label="选择镜头"></select><div class="bt-plan"></div>'+
            '<select aria-label="模型分组"></select><small class="bt-hint"></small>'+
            '<div class="bt-choices"></div><div class="bt-selected"></div>'+
            '<small>更新会发送修改要求并退回旧单。请在新单上批准。</small></div></details>'+
            '<div class="bt-total"></div><button type="button" class="bt-apply" hidden>更新方案，重新报价</button>'+
            '<div class="bt-feedback" role="status"></div>';
        controls.before(box);
        const details=box.querySelector('details');
        const title=box.querySelector('summary');
        const preview=box.querySelector('.bt-plan');
        const feedback=box.querySelector('.bt-feedback');
        const [shot,group]=box.querySelectorAll('select');
        const [single,all]=box.querySelectorAll('.bt-modes button');
        const choices=box.querySelector('.bt-choices');
        const selected=box.querySelector('.bt-selected');
        const total=box.querySelector('.bt-total');
        const hint=box.querySelector('.bt-hint');
        const apply=box.querySelector('.bt-apply');
        let specs=[],groups=[],picked=[];
        let original='',kind='',allMode=false,changed=false,ready=false,busy=false;
        let loading=null;
        const plan=()=>revisedPlan(specs,kind,allMode?'all':shot.value,picked);
        const multiple=()=>kind==='video' && !allMode;
        function valid() {
            return !disposed && canvas()===canvasId && card.isConnected && box.isConnected &&
                controls.isConnected && card.contains(controls) && rows.every((r,i)=>card.contains(r) &&
                r.firstElementChild?.textContent.trim()===labels[i]);
        }
        function render() {
            const next=plan();
            apply.disabled=busy || !ready || !next;
            apply.hidden=!details.open && !changed && !picked.length;
            if (!next) return;
            title.textContent=changed ? '画布已修改 · 换模型' : '换模型';
            preview.textContent=next.targets.map(s=>s.title+' · '+s.text).join('\n');
            total.textContent=planSummary(next);
            apply.textContent=picked.length ? '更新方案，重新报价' : '同步画布参数，重新报价';
            for (const input of choices.querySelectorAll('input')) input.checked=picked.includes(input.value);
            selected.replaceChildren();
            for (const id of picked) {
                const chip=document.createElement('button');
                chip.type='button';
                chip.textContent=(selectedModel(id,kind)?.name || id.split('::').at(-1))+' ×';
                chip.onclick=()=>{if (!busy) {picked=picked.filter(k=>k!==id);render();}};
                selected.appendChild(chip);
            }
        }
        function fillModels() {
            choices.replaceChildren();
            const set=groups.find(g=>g.id===group.value);
            for (const item of set?.models || []) {
                const label=document.createElement('label');
                const input=document.createElement('input');
                input.type=multiple()?'checkbox':'radio';
                input.value=item.id;
                input.onchange=()=>{
                    if (!busy) picked=multiple() ? [...picked.filter(k=>k!==item.id),...(input.checked?[item.id]:[])] : [item.id];
                    render();
                };
                label.append(input,document.createTextNode(item.name));
                choices.appendChild(label);
            }
            render();
        }
        function mode(batch) {
            if (busy) return;
            allMode=batch;
            picked=[];
            single.setAttribute('aria-pressed',String(!batch));
            all.setAttribute('aria-pressed',String(batch));
            shot.hidden=batch;
            hint.textContent=multiple() ? '可多选，每个模型单独出一版' : '选一个模型，应用到'+(batch?'本批全部'+(kind==='video'?'视频':'素材'):'所选素材');
            fillModels();
        }
        single.onclick=()=>{if (allMode) mode(false);};
        all.onclick=()=>{if (!allMode) mode(true);};
        shot.onchange=()=>{picked=[];render();};
        group.onchange=fillModels;
        async function catalog() {
            const result=await host.ops.call('model.catalog',{capability:kind});
            if (!valid()) return;
            groups=(result.channels || []).map(c=>({
                id:c.id,name:c.displayName || c.name || c.id,
                models:c.models.filter(m=>m.available).map(m=>({
                    id:c.id+'::'+m.id,
                    name:(m.displayName || m.id)+(c.id==='jimeng-local' && m.id==='seedance_pro_fast'?' · 无声':'')
                }))
            })).filter(g=>g.models.length);
            group.replaceChildren(...groups.map(g=>new Option(g.name,g.id)));
            const current=specs.find(s=>s.kind===kind)?.model?.split('::')[0];
            if (groups.some(g=>g.id===current)) group.value=current;
            fillModels();
        }
        async function read() {
            if (!valid() || document.hidden) return false;
            try {
                const digest=await host.ops.call('canvas.digest',{canvasId});
                const targets=planTargets(labels,digest.nodes || []);
                if (!targets.length) throw Error();
                const result=await host.ops.call('canvas.nodes.get',{canvasId,nodeIds:targets.map(n=>n.id)});
                if (!valid() || result.canvasId!==canvasId) return false;
                const found=planTargets(labels,result.nodes);
                if (found.length!==targets.length || found.some((r,i)=>r.id!==targets[i].id ||
                    (specs[i] && (specs[i].id!==r.id || specs[i].kind!==r.type)))) throw Error();
                specs=found.map(n=>planSpec(n,digest.nodes));
                const state=JSON.stringify(specs.map(s=>s.fingerprint));
                if (!original) {
                    original=state;
                    kind=specs.some(s=>s.kind==='video')?'video':specs[0].kind;
                    const list=specs.filter(s=>s.kind===kind);
                    for (const s of list) shot.add(new Option(s.title,s.id));
                    const noun={video:'视频',image:'图片',audio:'音频'}[kind];
                    single.textContent='单个'+noun;
                    all.textContent='全部'+noun+' · '+list.length;
                    all.disabled=list.length===1;
                    mode(false);
                }
                changed=state!==original || rows.some((row,i)=>{
                    const name=row.querySelector('.canvas-assistant-meta')?.textContent.trim();
                    const raw=specs[i].model?.split('::').at(-1);
                    const rule=selectedModel(specs[i].model,specs[i].kind);
                    return name && raw && ![specs[i].model,raw,rule?.name,rule?.menu].includes(name);
                });
                if (!groups.length) await catalog();
                if (!valid()) return false;
                if (!ready) feedback.textContent='';
                ready=true;
                render();
                return true;
            } catch {
                ready=false;
                if (valid()) {
                    feedback.textContent='请核对镜头名称是否重复、目标是否已变化。';
                    apply.disabled=true;
                }
                return false;
            }
        }
        function refresh() {
            if (!loading) loading=read().finally(()=>{loading=null;});
            return loading;
        }
        details.ontoggle=()=>{render();if (details.open) void refresh();};
        const interval=setInterval(()=>{if (!busy && valid()) void refresh();},5000);
        mounted.set(card,{valid,remove(){clearInterval(interval);box.remove();}});
        function button(container,label) {
            return Array.from(container.querySelectorAll('button')).find(b=>b.textContent.replace(/\s/g,'')===label);
        }
        const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
        function accepted() {
            return Array.from(document.querySelectorAll('.canvas-assistant-supplement')).filter(row=>
                row.querySelector('[role=status]')?.textContent.includes('已收到补充要求'));
        }
        function returnOld() {
            const back=button(controls,'拒绝');
            if (document.querySelectorAll(selector).length!==1 || !valid() || !back || back.disabled || !card.contains(back)) return false;
            back.click();
            return true;
        }
        apply.onclick=async event=>{
            if (!event.isTrusted || busy || !valid() || document.querySelectorAll(selector).length!==1) return;
            busy=true;
            box.querySelector(".bt-revise-fields").inert=true;
            apply.disabled=true;
            try {
                const before=JSON.stringify(specs.map(s=>s.fingerprint));
                if (loading) await loading;
                if (!await refresh()) throw Error('画布正在同步，请稍后再点一次。');
                if (before!==JSON.stringify(specs.map(s=>s.fingerprint))) throw Error('参数刚刚变化，请核对最新费用后再更新。');
                const message=revisionMessage(plan());
                if (!message || message.length>14000) throw Error('请缩小本批范围或简化要求。');
                const composers=Array.from(document.querySelectorAll('.canvas-assistant-composer[data-streaming=true]'))
                    .filter(el=>el.getClientRects().length);
                const composer=composers.length===1 ? composers[0] : null;
                const input=composer?.querySelector('.canvas-assistant-input [role=textbox]');
                const send=composer && button(composer,'补充');
                if (!input?.isContentEditable || !send || input.textContent.trim() || composer.querySelector('.canvas-assistant-chip')) {
                    throw Error('请先处理输入框里的草稿和附件，再更新方案。');
                }
                const previous=new Set(accepted());
                input.focus();
                input.textContent=message;
                input.dispatchEvent(new InputEvent('input',{bubbles:true,inputType:'insertText',data:message}));
                await wait(130);
                if (!valid() || !input.isConnected || input.textContent.trim()!==message || send.disabled) {
                    throw Error('已填入修改要求，请核对后点「补充」。');
                }
                send.click();
                feedback.textContent='正在等助手接收新要求…';
                for (let i=0;i<60 && valid();i++) {
                    await wait(200);
                    const received=accepted().some(el=>!previous.has(el) && el.textContent.includes(message));
                    if (received && returnOld()) return;
                }
                if (valid()) throw Error('请先核对助手的补充回执。确认已收到后可退回旧单，请助手重排。');
            } catch (error) {
                if (valid()) feedback.textContent=error.message;
            } finally {
                busy=false;
                box.querySelector(".bt-revise-fields").inert=false;
                render();
            }
        };
        apply.disabled=true;
        void refresh();
    }
    function discover() {
        scheduled=false;
        if (disposed) return;
        for (const [card,entry] of mounted) {
            if (!entry.valid()) {
                entry.remove();
                mounted.delete(card);
            }
        }
        document.querySelectorAll(selector).forEach(card=>{if (!mounted.has(card)) mount(card);});
    }
    const observer=new MutationObserver(changes=>{
        if (scheduled || disposed) return;
        for (const change of changes) {
            if (change.target.closest?.('.bt-revise')) continue;
            if (change.target.closest?.('.canvas-assistant-supplement,.canvas-assistant-card') ||
                [...change.addedNodes,...change.removedNodes].some(n=>n.nodeType===1 &&
                    (n.matches(selector+',.canvas-assistant-supplement') || n.querySelector(selector+',.canvas-assistant-supplement')))) {
                scheduled=true;
                requestAnimationFrame(discover);
                break;
            }
        }
    });
    observer.observe(document.body,{subtree:true,childList:true});
    requestAnimationFrame(discover);
    return ()=>{
        disposed=true;
        observer.disconnect();
        for (const entry of mounted.values()) entry.remove();
        mounted.clear();
        style.remove();
    };
}
