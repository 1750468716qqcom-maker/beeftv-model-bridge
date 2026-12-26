// The prompt slot owns one panel, including the separate full-screen editor.
// Read the settings button's accessible summary after each committed change.
function readPanel(anchor) {
    const root = anchor.closest('.canvas-node-composer-type');
    if (!root) return null;
    const trigger = root.querySelector('.canvas-generation-settings-trigger');
    const summary = trigger?.getAttribute('aria-label') || trigger?.textContent || '';
    const label = root.querySelector('.canvas-node-composer-model .canvas-model-picker-label');
    const submit = root.querySelector('.canvas-node-composer-submit')?.parentElement;
    const menu = label?.querySelector('.truncate')?.textContent || '';
    const popupId = trigger?.getAttribute('aria-controls');
    const popup = popupId && document.getElementById(popupId);
    const allReferences = Boolean(root.querySelector('[aria-label="全能参考模式"][aria-pressed="true"]'));
    const refs = Array.from(root.querySelectorAll('[data-reference-chip]'), chip => {
        const name = chip.dataset.referenceLabel || '';
        const nodeId = chip.dataset.referenceNodeId;
        const videoToggle = chip.querySelector('[data-reference-video-audio-only]');
        const audioOnly = videoToggle?.dataset.referenceVideoAudioOnly==='true';
        let kind = 'unknown';
        if (audioOnly || /^(音频|音效|声音|audio)/i.test(name)) kind='audio';
        else if (videoToggle || /^(视频|影片|video)/i.test(name)) kind='video';
        else if (/^(图|参考图|角色|主体|场景|道具|image|character)/i.test(name)) kind='image';
        return {nodeId, kind, source:chip.dataset.referenceId, title:chip.dataset.referenceTitle};
    });
    const key = JSON.stringify([summary, menu, allReferences, refs, popupId]);
    return {root, label, submit, menu, summary, key, allReferences, refs,
            popup:popup?.hasAttribute('data-canvas-settings-popover') ? popup : null};
}

function collectInputs(props, panel, saved, voiceSeconds) {
    const fields = summaryValues(panel.summary, props.nodeType);
    const own = saved.get(props.nodeId) || {};
    const current = !own.model || own.model===props.model;
    const frameRatios=[];
    let videos=0, audios=0, refSeconds=0, unknownDuration=false, unverified=false;
    for (const item of panel.refs) {
        const ref = saved.get(item.nodeId);
        const kind = item.kind==='unknown' ? ref?.type : item.kind;
        if (kind==='image' || kind==='character') frameRatios.push(ref?.frameRatio);
        else if (kind==='audio') audios++;
        else if (kind==='video') {
            videos++;
            if (ref?.durationMs>0) refSeconds+=ref.durationMs/1000;
            else unknownDuration=true;
        } else if (!kind) unverified=true;
    }
    const images = Math.max(frameRatios.length,props.referenceImages?.length || 0);
    if (!panel.summary && current) {
        fields.seconds = Number(own.seconds) || undefined;
        fields.resolution = resolutionId(props.nodeType==='video' ? own.vquality : own.quality);
        fields.count = Number(own.count) || undefined;
    }
    return {...fields, images, videos, audios, frameRatios, refSeconds:unknownDuration ? null : round(refSeconds),
            unverified: unverified && images<panel.refs.length, allReferences:panel.allReferences,
            ratio:fields.ratio || props.aspectRatio || own.size, voiceSeconds,
            characters:props.nodeType==='audio' ? Array.from((props.prompt || '').trim()).length : 0,
            chineseSpeech:props.nodeType==='audio' && /[\u3400-\u9fff]/.test(props.prompt || '')};
}

function selectedModel(value, kind) {
    const parts = String(value || '').split('::');
    if (parts.length>2) return null;
    const id = parts.at(-1);
    const rule = Object.hasOwn(rates,id) && rates[id];
    if (!rule || rule.kind!==kind || (parts.length===2 && parts[0]!==rule.channel)) return null;
    return rule;
}

const css = [
    '.canvas-node-composer-actions .bt-estimate{order:-1;margin-right:6px;flex-shrink:0}',
    '.bt-estimate{font:inherit;font-weight:600;font-size:var(--canvas-composer-ui-fs,12px);font-variant-numeric:tabular-nums;cursor:pointer;white-space:nowrap;line-height:1.3;padding:4px 8px;border-radius:7px;border:1px solid color-mix(in srgb,currentColor 15%,transparent);background:color-mix(in srgb,#14b8a6 13%,transparent);color:inherit}',
    '.bt-estimate[data-pending]{background:color-mix(in srgb,#e9ae40 16%,transparent)}',
    '.bt-estimate:focus-visible,.bt-estimate:hover{outline:1px solid currentColor;outline-offset:1px}',
    '.bt-estimate-detail{position:fixed;box-sizing:border-box;z-index:2147483600;max-width:calc(100vw - 24px);width:315px;border-radius:12px;box-shadow:0 10px 38px #08172c33;padding:14px;line-height:1.55;font-size:13px;font-weight:400;white-space:normal;overflow-wrap:anywhere;color:inherit;border:1px solid color-mix(in srgb,currentColor 18%,transparent);text-align:left}',
    '.bt-estimate-detail small{display:block;line-height:1.6;font-size:12px;opacity:.8;margin-top:6px}',
    '.bt-estimate-total{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;font-variant-numeric:tabular-nums}',
    '.bt-estimate-total strong{font-size:14px;font-weight:650}',
    '.bt-estimate-formula{margin-top:5px;line-height:1.45;font-size:12px;white-space:normal;font-variant-numeric:tabular-nums}',
    '.bt-estimate-foot{position:sticky;bottom:-12px;z-index:2;border-top:1px solid color-mix(in srgb,currentColor 15%,transparent);padding:10px 0 8px;margin:10px 0 -8px;font-size:12px;background:inherit;color:inherit}',
    '.bt-estimate-detail input{margin:0 4px;padding:3px 6px;width:80px;border-radius:5px;border:1px solid currentColor;color:inherit;background:transparent}',
    '.bt-estimate .bt-balance{display:block;font-size:10px;line-height:1.2;font-weight:500;opacity:.85}',
    '.bt-member-line{display:flex;align-items:center;justify-content:space-between;margin:8px 0 2px;gap:6px;flex-wrap:wrap;font-size:12px}',
    '.bt-member-line button{font:inherit;cursor:pointer;background:none;color:inherit;text-decoration:underline;text-underline-offset:3px;border:none;padding:0}',
    '.bt-duration{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;font:inherit;margin:5px 0 9px}',
    '.bt-duration label{display:flex;gap:6px;align-items:center;color:inherit}',
    '.bt-duration input,.bt-duration button{font:inherit;font-size:13px;color:inherit;line-height:1.3;border:1px solid color-mix(in srgb,currentColor 18%,transparent);border-radius:7px;padding:4px 8px;background:transparent}',
    '.bt-duration input{width:65px;text-align:center;font-variant-numeric:tabular-nums}',
    '.bt-duration input:focus{outline:2px solid #12957f;outline-offset:1px}',
    '.bt-duration button{cursor:pointer;background:color-mix(in srgb,#14b8a6 10%,transparent)}',
    '.bt-duration button:disabled{cursor:default;opacity:.68}',
    '.bt-duration small{opacity:.75;font-size:12px}',
    '.bt-480{display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;margin:5px 0 9px;font-size:12px}',
    '.bt-480 button{appearance:none;cursor:pointer;padding:5px 9px;border:1px solid color-mix(in srgb,#0d9488 40%,transparent);background:color-mix(in srgb,#14b8a6 10%,transparent);border-radius:7px;color:inherit;font:inherit;white-space:normal}',
    '.bt-480 button:hover:not(:disabled){background:color-mix(in srgb,#14b8a6 18%,transparent)}',
    '.bt-480 button:disabled{cursor:default;opacity:.72}',
    '.bt-480 [role=status]{flex-basis:100%;line-height:1.5}',
    '.bt-frame-check{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin-top:6px;color:inherit;line-height:1.55;font-size:12px}',
    '.bt-frame-check button{font:inherit;color:inherit;padding:4px 9px;border:1px solid currentColor;background:transparent;border-radius:7px;cursor:pointer}',
    '.bt-estimate[data-blocked=true]{background:color-mix(in srgb,#ed9015 17%,transparent);border-color:color-mix(in srgb,#ed9015 52%,transparent)}',
    '.canvas-node-composer-model:has([data-bt-model-name]) span[title^="第三方渠道：即梦会员 2K/720"]{display:none}',
    '.canvas-model-picker-label[data-bt-model-name] > .truncate{display:none}',
    // A portal here routes clicks to the prompt action instead of the picker.
    '.canvas-model-picker-label[data-bt-model-name]::after{content:attr(data-bt-model-name);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}',
    '.canvas-composer-model-picker:has([data-bt-model-name]) > *{pointer-events:none}',
].join('\n');

function panelColor(root) {
    let node=root;
    while (node) {
        const color = window.getComputedStyle(node).backgroundColor;
        if (color && color!=='rgba(0, 0, 0, 0)' && color!=='transparent') return color;
        node=node.parentElement;
    }
    return 'Canvas';
}

function video480Plan(model, input) {
    const source = selectedModel(model, 'video');
    if (!source || source.channel!=='jimeng-local' || input.automatic || input.unverified) return null;
    const supports480 = rule => rule?.resolutions?.some(value => resolutionId(value)==='480p');
    const same = supports480(source);
    const target = same ? model.split('::').at(-1) : 'seedance_2.6_flash';
    const key = 'jimeng-local::'+target;
    const rule = selectedModel(key, 'video');
    if (!supports480(rule)) return null;
    const seconds = rule.duration.min;
    const next = {...input,resolution:'480p',count:1,seconds};
    const price = estimate(rule,next);
    if (!Number.isSafeInteger(price.amount) || price.amount<=0 || price.pending) return null;
    const patch = {vquality:'480p',seconds:String(seconds),count:1};
    if (!same) patch.model = key;
    const active = same && input.resolution==='480p' && input.seconds===seconds && (input.count ?? 1)===1;
    const label = (same ? '' : '切到 '+rule.name.replace(/^即梦\s*/, '')+' · ')+'480P · '+seconds+' 秒 · 1 条';
    return {active,patch,label,price:price.label,model:key};
}

function flashPreset(input) {
    const model='jimeng-local::seedance_2.6_flash';
    const rule=selectedModel(model,'video');
    if (!rule || input.unverified || input.automatic || !input.resolution || !input.seconds || !input.ratio) return null;
    const price=estimate(rule,input);
    if (price.pending || price.blocked || !Number.isFinite(price.amount)) return null;
    const patch={model,vquality:resolutionId(input.resolution),seconds:String(input.seconds),
        size:input.ratio,count:input.count || 1};
    return {patch,label:'切到 2.6 Flash · 保持规格 · 声音自动',price:price.label};
}

async function configureVideo(host, canvasId, nodeId, model, patch) {
    const read = () => host.ops.call('canvas.nodes.get',{canvasId,nodeIds:[nodeId]});
    const before = await read();
    const node = before.nodes?.find(n=>n.id===nodeId);
    const m = node?.metadata;
    const key = 'jimeng-local::'+model.split('::').at(-1);
    if (before.canvasId!==canvasId || host.context.getCanvasId()!==canvasId || node?.type!=='video' ||
        !before.revision || m?.model!==key || ['running','queued'].includes(m.taskStatus) ||
        ['loading','generating'].includes(m.status)) {
        throw Error('画布参数已变化，请重新打开设置。');
    }
    await host.ops.call('canvas.node.configure',{
        canvasId,nodeId,kind:'video',expectedRevision:before.revision,patch
    });
    const after = await read();
    const saved = after.nodes?.find(n=>n.id===nodeId)?.metadata;
    if (saved?.model!==(patch.model || key) || (patch.size && saved.size!==patch.size) ||
        (patch.vquality && resolutionId(saved.vquality)!==patch.vquality) ||
        (patch.seconds && String(saved.seconds)!==patch.seconds) ||
        (patch.count && Number(saved.count ?? 1)!==patch.count)) {
        throw Error('请重新核对画布参数。');
    }
}

// The host applies prompt skills before its submit hook. Only attach a limit to
// that final prompt if a real gesture came from the matching composer.
function canvasClicks(host, registerClick) {
    const pending = new Map();
    function remember(selection) {
        const entry = {...selection, expires: Date.now()+15000};
        pending.set(selection.nodeId, entry);
        setTimeout(() => {
            if (pending.get(selection.nodeId) === entry) pending.delete(selection.nodeId);
        }, 15000);
    }
    const off = host.contribute('generation.beforeSubmit', {
        id:'jimeng-canvas-limit', nodeTypes:['image','video'], order:1000,
        async transform(ctx) {
            const entry = pending.get(ctx.nodeId);
            if (!entry) return;
            pending.delete(ctx.nodeId);
            const {expires, ...selection} = entry;
            if (expires < Date.now() || selection.kind !== ctx.nodeType) return;
            const rule = selectedModel(ctx.model,ctx.nodeType);
            if (!rule || rule.channel !== 'jimeng-local' || rule !== selectedModel(selection.model,selection.kind)) return;
            await registerClick({...selection, prompt:ctx.prompt});
        }
    });
    return {remember, dispose() {pending.clear(); off?.();}};
}

export function activate(host) {
    const {createElement:h,Fragment,useRef,useState,useLayoutEffect,useEffect}=host.React;
    const portal=host.ReactDOM?.createPortal;
    const member=memberEnabled ? createMemberUI(host) : null;
    const clicks=member && canvasClicks(host, member.registerClick);
    const stopRetryWatch=member && watchJimengRetries(host, member.registerClick);
    const stopResults=member && watchJimengResults(host);
    const stopRevisions=installRevisionControls(host);
    const stopLedger=installLedger(host);
    const style = document.createElement('style');
    style.textContent=css;
    document.head.appendChild(style);

    function VideoPreset({canvasId, nodeId, model, plan}) {
        const [busy,setBusy]=useState(false);
        const [failed,setFailed]=useState(false);
        if (!plan || plan.active || !host.ops || !canvasId) return null;
        async function apply(e) {
            e.stopPropagation();
            if (!e.isTrusted || busy) return;
            setBusy(true);
            setFailed(false);
            try {
                await configureVideo(host,canvasId,nodeId,model,plan.patch);
            } catch {
                setFailed(true);
            } finally {
                setBusy(false);
            }
        }
        return h('div',{className:'bt-480','data-canvas-no-drag':'',onPointerDown:e=>e.stopPropagation()},
            h('button',{type:'button',disabled:busy,onClick:apply,
                title:'只改本节点的下一次生成参数，点击生成后才会提交。'},
                busy ? '正在设置…' : plan.label+' · '+plan.price),
            failed && h('span',{role:'status'},'参数尚未核实，请重新打开视频设置。'));
    }

    function FrameCheck({quote,canvasId,nodeId,model}) {
        const [busy,setBusy]=useState(false);
        const [failed,setFailed]=useState(false);
        async function fit(event) {
            event.stopPropagation();
            if (!event.isTrusted || busy || !quote.fitRatio) return;
            setBusy(true);
            setFailed(false);
            try {
                await configureVideo(host,canvasId,nodeId,model,{size:quote.fitRatio});
            } catch {
                setFailed(true);
            } finally {
                setBusy(false);
            }
        }
        return h('div',{className:'bt-frame-check',role:'status',onPointerDown:e=>e.stopPropagation()},
            h('span',null,quote.frameHint),
            quote.fitRatio && h('button',{type:'button',disabled:busy,onClick:fit},'按首帧设为 '+quote.fitRatio),
            failed && h('span',null,'请重新打开设置后核对比例。'));
    }

    function Duration({popup,seconds,rule}) {
        const [draft,setDraft]=useState(null);
        const slider=popup.querySelector('input.video-duration-range[type=range]');
        if (!slider || slider.disabled || !Number.isInteger(seconds)) return null;
        const min=Number(slider.min), max=Number(slider.max), step=Number(slider.step || 1);
        // A non-uniform list uses an index on the slider instead of seconds.
        if (!(min>0 && max>min && step>0)) return null;
        if (rule.duration?.min && (rule.duration.min!==min || rule.duration.max!==max)) return null;
        const valid=n=>Number.isSafeInteger(n) && n>=min && n<=max && (n-min)%step===0;
        function apply(n) {
            if (!valid(n) || !slider.isConnected || slider.valueAsNumber===n) return;
            const setValue=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;
            setValue.call(slider,String(n));
            slider.dispatchEvent(new Event('input',{bubbles:true}));
        }
        function finish() {
            if (draft!==null) apply(Number(draft));
            setDraft(null);
        }
        return h('div',{className:'bt-duration','data-canvas-no-drag':'',onPointerDown:e=>e.stopPropagation()},
            h('label',null,'自定义时长',h('input',{
                'aria-label':'自定义视频秒数',type:'number',inputMode:'numeric',min,max,step,value:draft ?? seconds,
                onFocus:e=>e.currentTarget.select(),
                onChange:e=>{const value=e.currentTarget.value;setDraft(value);apply(Number(value));},
                onBlur:finish,
                onKeyDown:e=>{
                    e.stopPropagation();
                    if(e.key==='Enter'){e.preventDefault();e.currentTarget.blur();}
                    if(e.key==='Escape'){e.preventDefault();setDraft(null);}
                }
            }),'秒'),
            h('small',null,min+'–'+max+' 秒'),
            h('button',{type:'button',disabled:seconds===min && draft===null,
                onClick:e=>{e.stopPropagation();setDraft(null);apply(min);}},'最短 '+min+' 秒'));
    }

    function Price({quote,origin}) {
        return h(Fragment,null,
            h('div',{className:'bt-estimate-total'},h('span',null,origin),h('strong',null,quote.label)),
            h('div',{className:'bt-estimate-formula'},quote.formula));
    }

    function Balance({account,quote}) {
        if (!account) return null;
        const amount=account.credits;
        const canEstimate=amount!=null && Number.isFinite(quote.amount) && !quote.partial && !quote.pending;
        const left=canEstimate ? amount-quote.amount : null;
        const label=amount==null ? balanceLabel(account) : '可用 '+amount+' 积分';
        return h('div',{className:'bt-member-line'},
            h('span',null,label,canEstimate && (left<0 ? ' · 预计还差 '+(-left)+' 积分' : ' · 预计剩余 '+left)),
            h('button',{type:'button',disabled:Boolean(account.busy),onClick:member.refresh},'刷新'),
            h('button',{type:'button',onClick:member.open},'即梦账号'));
    }

    function balanceLabel(account) {
        if (account.credits!=null) return '可用 '+account.credits+' 积分';
        return ({loading:'同步中',offline:'即梦服务离线',login:'登录即梦',pending:'等待授权',mismatch:'请核对账号'})[account.state] || '余额待刷新';
    }

    function Details({anchor,quote,rule,account,onClose,voiceSeconds,onSeconds,override,onLimit,frameCheck,soundOptions}) {
        const inside=useRef(null);
        useLayoutEffect(()=>{
            const node=inside.current;
            const position=()=>{
                const r=anchor.getBoundingClientRect();
                const w=node.offsetWidth, height=node.offsetHeight;
                node.style.left=Math.max(12,Math.min(r.right-w,window.innerWidth-w-12))+'px';
                const top=r.top>height+16 ? r.top-height-8 : r.bottom+8;
                node.style.top=Math.max(12,Math.min(top,window.innerHeight-height-12))+'px';
            };
            function outside(event) {
                if (!node.contains(event.target) && !anchor.contains(event.target)) onClose();
            }
            function key(event) {
                if (event.key==='Escape') {
                    event.stopPropagation();
                    onClose();
                    anchor.focus();
                }
            }
            position();
            window.addEventListener('resize',position);
            window.addEventListener('scroll',position,true);
            document.addEventListener('pointerdown',outside,true);
            document.addEventListener('keydown',key,true);
            return ()=>{
                window.removeEventListener('resize',position);
                window.removeEventListener('scroll',position,true);
                document.removeEventListener('pointerdown',outside,true);
                document.removeEventListener('keydown',key,true);
            };
        },[anchor,onClose,quote.label]);
        const root=anchor.closest('.canvas-node-composer-type');
        return h('div',{className:'bt-estimate-detail',role:'dialog','aria-label':'预计费用明细',ref:inside,
            style:{background:panelColor(root),color:getComputedStyle(anchor).color},'data-canvas-no-drag':'',
            onPointerDown:e=>e.stopPropagation(),onClick:e=>e.stopPropagation()},
            h(Price,{quote,origin:rule.supplier}),
            h(Balance,{account,quote}),
            frameCheck,
            soundOptions,
            account?.perClick && !quote.blocked && h('label',{style:{display:'block',marginTop:9}},'本次积分上限',
                h('input',{type:'number',min:0,step:1,max:1000000000,value:override,
                    placeholder:String(quote.amount ?? 0),onChange:e=>onLimit(e.target.value)}),'积分',
                h('small',null,'点击生成即按此上限提交。报价超限时只保留草稿。')),
            h('small',null,[rule.name,quote.context].filter(Boolean).join(' · ')),
            rule.actualOutput && h('label',{style:{display:'block',marginTop:9}},'预计成品',
                h('input',{type:'number',min:0.1,max:86400,step:0.1,value:voiceSeconds,
                    placeholder:'秒数','aria-label':'预计成品秒数',onChange:e=>onSeconds(e.target.value)}),'秒'),
            quote.note && !quote.blocked && h('small',null,quote.note),
            rule.supplier==='APIJD' && h('small',null,'计价表构建于 '+rateDate+'，最终费用以实际结算为准。'));
    }

    function ComposerCost(props) {
        const rule=selectedModel(props.model,props.nodeType);
        if (!rule) return null;
        return h(SelectedCost,{key:props.nodeId+'|'+props.model,rule,props});
    }

    function SelectedCost({rule,props}) {
        const isMember=rule.channel==='jimeng-local';
        const snapshot=member?.useAccount(isMember);
        const account=isMember ? snapshot : null;
        const anchor=useRef(null);
        const priceButton=useRef(null);
        const selection=useRef(null);
        const [override,setOverride]=useState(null);
        const [panel,setPanel]=useState(null);
        const [saved,setSaved]=useState({key:'',nodes:new Map()});
        const [open,setOpen]=useState(false);
        const [voiceSeconds,setSeconds]=useState('');
        const [silentKey,setSilentKey]=useState('');
        const canvasId=host.context?.getCanvasId?.();
        useLayoutEffect(()=>{
            const root=anchor.current?.closest('.canvas-node-composer-type');
            if (!root) return;
            let previous;
            const read=()=>{
                if (!anchor.current) return;
                const next=readPanel(anchor.current);
                if (next && (next.key!==previous?.key || next.label!==previous?.label || next.popup!==previous?.popup || next.submit!==previous?.submit)) {
                    previous=next;
                    setPanel(next);
                }
            };
            read();
            const observer=new MutationObserver(read);
            observer.observe(root,{subtree:true,childList:true,attributes:true,
                attributeFilter:['aria-label','aria-controls','aria-pressed','data-reference-id','data-reference-video-audio-only']});
            return ()=>observer.disconnect();
        },[]);

        useLayoutEffect(()=>{
            const label=panel?.label;
            if (!label || panel.menu!==rule.menu) return;
            label.dataset.btModelName=rule.name;
            return ()=>{delete label.dataset.btModelName;};
        },[panel?.label,panel?.menu,rule.name,rule.menu]);
        const readFrames=isMember && rule.kind==='video' && !panel?.allReferences && rule.modes.first_last_frame;
        const keys=Array.from(new Set((panel?.refs || []).filter(r=>r.kind==='video' || r.kind==='unknown' || (readFrames && r.kind==='image'))
                    .map(r=>r.nodeId).filter(Boolean)));
        if (panel && !panel.summary && props.nodeType!=='audio') keys.push(props.nodeId);
        const refKey=JSON.stringify([canvasId,keys,panel?.refs.map(ref=>[ref.source,ref.title])]);
        useEffect(()=>{
            if (!keys.length || !canvasId || !host.ops) return;
            let stopped=false, timer;
            async function read(attempt) {
                const nodes=new Map();
                try {
                    const data=await host.ops.call('canvas.nodes.get',{canvasId,nodeIds:keys});
                    if (stopped) return;
                    for (const node of data?.nodes || []) {
                        const m=node.metadata || {};
                        nodes.set(node.id,{type:node.type,durationMs:Number(m.durationMs || m.video?.durationMs),
                            frameRatio:framePreset(m.naturalWidth,m.naturalHeight,rule.ratios || []),
                            model:m.model,quality:m.quality,vquality:m.vquality,seconds:m.seconds,count:m.count,size:m.size});
                    }
                    setSaved({key:refKey,nodes});
                } catch {
                    if (stopped) return;
                }
                const incomplete=keys.some(id=>!nodes.has(id) || (id!==props.nodeId && nodes.get(id).type==='video' && !nodes.get(id).durationMs));
                if (incomplete && attempt<3) timer=setTimeout(()=>read(attempt+1),900*(attempt+1));
            }
            read(0);
            // A linked source can finish a new generation without changing its node ID.
            const off=host.events?.on('generation.completed',({nodeId})=>{
                if (keys.includes(nodeId)) {
                    clearTimeout(timer);
                    timer=setTimeout(()=>read(0),600);
                }
            });
            return ()=>{stopped=true;clearTimeout(timer);off?.();};
        },[refKey]);
        useLayoutEffect(()=>{
            if (!isMember || !panel?.root || !clicks) return;
            const remember=event=>{
                if (!event.isTrusted || !selection.current || !priceButton.current?.isConnected) return;
                if (event.type==='click') {
                    const button=event.target.closest?.('.canvas-node-composer-submit');
                    if (!button || button.disabled || !panel.submit?.contains(button)) return;
                } else if (event.key!=='Enter' || event.isComposing || event.repeat || event.shiftKey ||
                           !event.target.closest?.('textarea,[contenteditable=true]')) return;
                if (selection.current.blocked) {
                    event.preventDefault();
                    event.stopImmediatePropagation();
                    setOpen(true);
                    return;
                }
                clicks.remember(selection.current);
                setSilentKey('');
                setOverride(null);
            };
            panel.root.addEventListener('click',remember,true);
            panel.root.addEventListener('keydown',remember,true);
            return ()=>{
                panel.root.removeEventListener('click',remember,true);
                panel.root.removeEventListener('keydown',remember,true);
            };
        },[isMember,panel?.root,panel?.submit]);
        const knownChannel=props.model.includes('::') || panel?.menu===rule.menu;
        selection.current=null;
        if (!panel || !knownChannel) return h('span',{ref:anchor,hidden:true});
        const input=collectInputs(props,panel,saved.key===refKey ? saved.nodes : new Map(),Number(voiceSeconds)>0 ? Number(voiceSeconds) : undefined);
        let quote=estimate(rule,input);
        if (input.unverified) quote=unavailable('待确认参考素材','正在读取本节点的参考素材类型');
        if (!panel.summary && props.nodeType!=='audio' && keys.length && saved.key!==refKey) {
            quote=unavailable('正在核价','正在读取当前节点的设置');
        }
        const limitKey=JSON.stringify([panel.key,props.prompt,account?.accountSession]);
        const custom=override?.key===limitKey ? override.value : '';
        const amount=custom==='' ? quote.amount ?? 0 : Number(custom);
        const ceiling=Number.isSafeInteger(amount) && amount>=0 && amount<=1000000000 ? amount : 0;
        const perClick=account?.perClick && account.state==='ready';
        const captionLimit=perClick ? '上限 '+ceiling+' 积分' : '';
        let buttonLabel=quote.label;
        if (captionLimit && (quote.amount!=null || custom!=='')) buttonLabel=captionLimit;
        else if (captionLimit && quote.label.endsWith('待询价')) buttonLabel='待询价 · 限 0 分';
        const video=isMember && rule.kind==='video';
        const soundKey=JSON.stringify([limitKey,canvasId,props.nodeId,props.model]);
        const allowSilent=video && (input.count ?? 1)===1 && silentKey===soundKey;
        const silentRisk=video && props.model.split('::').at(-1)==='seedance_pro_fast';
        const audioNote=silentRisk ? '1.0 Fast 按无声模型处理。需要声音请换型号。' : '';
        const invalid = isMember && (quote.blocked || input.unverified ||
            (quote.pending && !quote.label.endsWith('待询价')) ||
            (!input.pixels && (!input.ratio || !input.resolution)) ||
            (rule.kind==='video' && !input.seconds));
        if (silentRisk && !allowSilent) {
            selection.current={blocked:true};
            buttonLabel='无声 · 换模型';
        } else if (invalid) {
            selection.current={blocked:true};
            buttonLabel=quote.frameHint ? '画幅不符' : quote.pending ? quote.label : '请核对规格';
        } else if (isMember && account?.state==='ready' && account.accountSession) {
            selection.current={
                ...(allowSilent ? {allowSilent:true} : {}),
                accountSession:account.accountSession,canvasId,nodeId:props.nodeId,model:props.model,kind:rule.kind,
                mode:jimengMode(rule,input),
                resolution:input.pixels?.replace('×','x') || resolutionId(input.resolution),
                ratio:input.pixels ? null : input.ratio, seconds:rule.kind==='video' ? input.seconds : undefined,
                count:input.count ?? rule.groupCount ?? 1,images:input.images,videos:input.videos,audios:input.audios,ceiling
            };
        }
        const soundOptions=video && h('div',null,
            h('small',null,audioNote || '即梦自动决定是否出声。批量前先生成一条核验声音。'),
            silentRisk && h(VideoPreset,{canvasId,nodeId:props.nodeId,model:props.model,plan:flashPreset(input)}),
            (input.count ?? 1)===1 && h('label',{style:{display:'flex',alignItems:'center',gap:5}},
                h('input',{type:'checkbox',checked:allowSilent,onChange:e=>setSilentKey(e.target.checked ? soundKey : '')}),
                '仅本次接受无声视频'));
        const explanation=[rule.supplier+' · '+rule.name,quote.context,quote.formula,captionLimit,audioNote,quote.note].filter(Boolean).join('\n');
        const caption = [quote.context,rule.supplier].filter(Boolean).join(' · ');
        const frameCheck=quote.frameHint && h(FrameCheck,{quote,canvasId,nodeId:props.nodeId,model:props.model});
        const badge=h('button',{ref:priceButton,type:'button',className:'bt-estimate','aria-live':'polite','aria-atomic':true,
                'data-blocked':invalid || (silentRisk && !allowSilent) ? 'true' : undefined,
                'data-pending':quote.pending || quote.partial || quote.needsReview || (account && (account.state!=='ready' || (account.credits!=null && account.credits<quote.amount))) ? 'yes' : undefined,
                'aria-label':buttonLabel+(account ? '，'+balanceLabel(account) : '')+'，查看费用明细','aria-expanded':open,title:explanation,
                onClick:e=>{e.stopPropagation();setOpen(value=>!value);}},buttonLabel,
                account && h('span',{className:'bt-balance'},silentRisk && !allowSilent ? quote.label : balanceLabel(account)),
                allowSilent && h('span',{className:'bt-balance'},'本次接受无声'));
        return h(Fragment,null,
            h('span',{ref:anchor,hidden:true}),
            isMember && rule.kind==='video' && h(VideoResult,{host,canvasId,nodeId:props.nodeId,panel}),
            panel.submit && portal ? portal(badge,panel.submit) : badge,
            open && portal && priceButton.current && portal(h(Details,{anchor:priceButton.current,quote,rule,account,
                frameCheck,soundOptions,
                override:custom,onLimit:value=>setOverride({key:limitKey,value}),
                onClose:()=>setOpen(false),voiceSeconds,onSeconds:setSeconds}),document.body),
            panel.popup && portal && portal(h('div',{className:'bt-estimate-foot','aria-live':'polite',title:explanation},
                rule.kind==='video' && !input.automatic && h(Duration,{popup:panel.popup,seconds:input.seconds,rule}),
                audioNote && h('div',{className:'bt-estimate-formula'},audioNote),
                silentRisk && h(VideoPreset,{canvasId,nodeId:props.nodeId,model:props.model,plan:flashPreset(input)}),
                isMember && rule.kind==='video' && h(VideoPreset,{canvasId,nodeId:props.nodeId,model:props.model,plan:video480Plan(props.model,input)}),
                h(Price,{quote,origin:caption}),
                frameCheck,
                h(Balance,{account,quote}),
                quote.needsReview && h('div',{className:'bt-estimate-formula'},'站方说明与计费公式有差异，按公式估算。')),panel.popup)
        );
    }

    const detach=host.contribute('canvas.promptActions',{
        id:'cost-for-selection',label:'费用预估',nodeTypes:['image','video','audio'],order:-80,component:ComposerCost
    });
    return ()=>{stopLedger();stopRevisions();stopResults?.();stopRetryWatch?.();clicks?.dispose();member?.dispose();detach?.();style.remove();};
}
