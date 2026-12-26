// The composer is editable even while its node still displays an earlier video.
// Use one receipt lookup for both the node heading and the open composer.
const jimengResultStores = new WeakMap();

function describeVideoResult(video) {
    if (!video || !video.model || !video.resolution) return null;
    const tier = resolutionId(video.resolution).toUpperCase();
    const duration = video.seconds > 0 ? Number(video.seconds)+' 秒' : '';
    const pixels = video.width > 0 && video.height > 0 ? video.width+'×'+video.height : '';
    const model = (video.name || video.model).replace(/^即梦\s+/, '');
    const sound = video.audioCheck==='quiet' ? '音量极低' : video.audioCheck==='audible' ? '有声'
        : video.hasAudio===true ? '有音轨' : video.hasAudio===false ? '无音轨' : '';
    const short = [tier, duration, sound].filter(Boolean).join(' · ');
    const detail = [model, short, pixels].filter(Boolean).join(' · ');
    const source = video.verified ? '已核对即梦回执' : '按原任务记录，回执待核对';
    const requested = video.requested && resolutionId(video.requested).toUpperCase();
    const hint = [detail, source, video.hasAudio===false && '即梦原件未包含音频，打开播放音量也无法恢复。',
        requested && requested!==tier ? '提交档位 '+requested : '']
        .filter(Boolean).join('\n');
    return {short, detail, hint, verified:video.verified};
}

function watchJimengResults(host) {
    const selector = '.node-element[data-canvas-node-type="video"][data-node-status="success"][data-task-id]';
    const cards = new Map();
    const subscribers = new Set();
    const canvas = () => host.context?.getCanvasId?.();
    let frame = 0;
    let disposed = false;
    const style = document.createElement('style');
    style.textContent = [
        '.node-element .canvas-node-external-header:has(>.jm-video-tier){width:min(400px, calc(var(--canvas-node-width) * var(--canvas-live-scale,1)))}',
        '.canvas-node-external-header[data-editing=true]>.jm-video-tier{display:none}',
        '.jm-video-tier{font-size:11px;line-height:1.5;flex:0 1 auto;max-width:63%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-variant-numeric:tabular-nums}',
        '.canvas-node-composer-footer:has(>.jm-result-line){flex-wrap:wrap}',
        '.jm-result-line{order:-100;display:flex;align-items:center;gap:8px;flex:0 0 100%;min-width:0;max-width:100%;font-size:12px;line-height:1.6;font-variant-numeric:tabular-nums;white-space:nowrap}',
        '.jm-result-line>span{overflow:hidden;text-overflow:ellipsis}',
        '.jm-result-line>strong{font-weight:600;flex-shrink:0}',
        '.jm-result-line>small{margin-left:auto;font-size:11px;opacity:.8;flex-shrink:0}',
    ].join('\n');
    document.head.appendChild(style);
    jimengResultStores.set(host, {
        lookup: (canvasId,nodeId) => {
            const row = cards.get(nodeId);
            return row?.canvasId===canvasId ? row.description ?? null : null;
        },
        subscribe(fn) { subscribers.add(fn); return ()=>subscribers.delete(fn); },
    });
    function notify() {
        for (const fn of subscribers) fn();
    }
    function current(row) {
        return !disposed && cards.get(row.nodeId)===row && row.canvasId===canvas() &&
            row.root.isConnected && row.root.dataset.taskId===row.taskId &&
            row.root.dataset.nodeId===row.nodeId && row.root.matches(selector);
    }
    function forget(row) {
        row.badge?.remove();
        row.controller?.abort();
        clearTimeout(row.timer);
        cards.delete(row.nodeId);
        if (row.description) notify();
    }
    function show(row) {
        const header = row.root.querySelector('.canvas-node-external-header');
        if (!header || !row.description || header.contains(row.badge || null)) return;
        const badge = document.createElement('span');
        badge.className = 'jm-video-tier';
        badge.textContent = (row.description.verified ? '成片 ' : '原任务 ') + row.description.short;
        badge.title = row.description.hint;
        header.appendChild(badge);
        row.badge = badge;
    }
    function retry(row) {
        if (current(row) && row.attempts<2) {
            clearTimeout(row.timer);
            row.timer = setTimeout(()=>refresh(row.nodeId),3000*++row.attempts);
        }
    }
    async function lookup(row, metadata) {
        const {canvasId,nodeId,taskId} = row;
        if (!current(row)) return;
        if (metadata?.taskId!==taskId || !metadata.assetId) return retry(row);
        row.controller?.abort();
        const controller = new AbortController();
        row.controller = controller;
        const timeout = setTimeout(()=>controller.abort(),15000);
        try {
            const response = await fetch('http://127.0.0.1:17891/member/video',{
                method:'POST',headers:{'X-BeefTV-Member':'1','Content-Type':'application/json'},
                credentials:'omit',cache:'no-store',redirect:'error',referrerPolicy:'no-referrer',
                signal:controller.signal,body:JSON.stringify({canvasId,nodeId,taskId,assetId:metadata.assetId})
            });
            if (!response.ok) throw new Error('Receipt unavailable');
            const {video} = await response.json();
            if (!current(row) || controller!==row.controller) return;
            row.description = describeVideoResult(video);
            if (row.description) {
                show(row);
                notify();
            }
        } catch {
            if (row.controller===controller) retry(row);
        } finally {
            clearTimeout(timeout);
        }
    }
    async function read(rows) {
        try {
            const data = await host.ops.call('canvas.nodes.get',{
                canvasId:rows[0].canvasId,nodeIds:rows.map(row=>row.nodeId)
            });
            const nodes = new Map(data.nodes.filter(node=>node.type==='video').map(node=>[node.id,node.metadata]));
            for (const row of rows) void lookup(row,nodes.get(row.nodeId));
        } catch {
            // Never present the editable parameters as a substitute for a missing receipt.
            for (const row of rows) retry(row);
        }
    }
    function scan() {
        frame = 0;
        for (const row of cards.values()) if (!current(row)) forget(row);
        const canvasId = canvas();
        if (disposed || !canvasId || !host.ops) return;
        const pending = [];
        for (const root of document.querySelectorAll(selector)) {
            const {nodeId,taskId} = root.dataset;
            if (!nodeId || !taskId) continue;
            const previous = cards.get(nodeId);
            if (previous) {
                show(previous);
                continue;
            }
            const row = {nodeId,taskId,canvasId,root,attempts:0};
            cards.set(nodeId,row);
            pending.push(row);
        }
        for (let i=0;i<pending.length;i+=20) void read(pending.slice(i,i+20));
    }
    function schedule() {
        if (!disposed && !frame) frame = requestAnimationFrame(scan);
    }
    function refresh(nodeId) {
        const row = cards.get(nodeId);
        if (!row || !current(row)) return schedule();
        if (row.description) forget(row);
        if (!cards.has(nodeId)) schedule();
        else void read([row]);
    }
    const observer = new MutationObserver(changes=>{
        for (const change of changes) {
            if (change.attributeName==='src') {
                if (change.target.tagName==='VIDEO') {
                    const root = change.target.closest(selector);
                    const row = root && cards.get(root.dataset.nodeId);
                    if (row?.description) {
                        forget(row);
                        schedule();
                    }
                }
                continue;
            }
            if (change.type==='attributes' && change.target.dataset.canvasNodeType==='video') return schedule();
            if ([...change.addedNodes,...change.removedNodes].some(el=>el.nodeType===Node.ELEMENT_NODE &&
                (el.matches(selector+',.canvas-node-external-header') || el.querySelector(selector)))) return schedule();
        }
    });
    observer.observe(document.body,{childList:true,subtree:true,attributes:true,
        attributeFilter:['data-node-status','data-task-id','data-node-id','data-canvas-node-type','src']});
    const off = host.events?.on('generation.completed',({nodeId})=>refresh(nodeId));
    schedule();
    return ()=>{
        disposed = true;
        off?.();
        observer.disconnect();
        cancelAnimationFrame(frame);
        jimengResultStores.delete(host);
        subscribers.clear();
        for (const row of cards.values()) forget(row);
        style.remove();
    };
}

function VideoResult({host,canvasId,nodeId,panel}) {
    const store = jimengResultStores.get(host);
    const {createElement:h,useSyncExternalStore} = host.React;
    const video = useSyncExternalStore(store?.subscribe ?? (()=>()=>{}),()=>store?.lookup(canvasId,nodeId) ?? null);
    const footer = panel?.root.querySelector('.canvas-node-composer-footer');
    if (!video || !footer || !host.ReactDOM?.createPortal) return null;
    return host.ReactDOM.createPortal(h('div',{className:'jm-result-line',title:video.hint},
        h('strong',null,video.verified ? '当前成片' : '原任务'),
        h('span',null,video.detail),
        h('small',null,'下次生成 ↓')),footer);
}
