// BeefTV can requeue a failed video under the same task ID. Its normal
// generation.submitted event is skipped and the card retains the old createdAt.
function watchJimengRetries(host, registerClick) {
    const cards = new Map();
    const attempts = new Map();
    const buttonSelector = '.canvas-node-error-content .generation-failure-actions button.generation-failure-button';
    const canvas = () => host.context?.getCanvasId?.();
    let disposed = false;
    let frame = 0;
    let timer = 0;

    function quoteRetry(node) {
        const {id:nodeId, type:kind, metadata:m} = node;
        const model = m.model;
        const rule = selectedModel(model,kind);
        const prompt = m.prompt?.trim();
        const ratio = m.size;
        const resolution = resolutionId(kind==='video' ? m.vquality : m.quality);
        const seconds = kind==='video' ? Number(m.seconds) : undefined;
        const count = Number(m.count);
        if (!rule || !prompt || !resolution || !/^[1-9]\d*:[1-9]\d*$/.test(ratio) ||
            !Number.isSafeInteger(count) || count<1 || m.maskEdit || m.emotionEdit || m.batchRootId ||
            m.isBatchRoot || m.videoMiddleFrameNodeId || m.videoAudioOnlyNodeIds?.length) return;
        // Only persisted references are usable here. A generic resource key
        // carries no media type unless a frame slot or image-only input proves it.
        const refs = m.references;
        if (!Array.isArray(refs) || refs.some(ref=>typeof ref!=='string' || !ref.trim())) return;
        const operation = m.videoEditOperation;
        const allReferences = operation==='reference_to_video';
        if (kind==='video') {
            if (!Number.isSafeInteger(seconds) || seconds<1 || count!==1) return;
            const frames = Number(Boolean(m.videoStartFrameNodeId)) + Number(Boolean(m.videoEndFrameNodeId));
            if (operation==='image_to_video') {
                if (!m.videoStartFrameNodeId || frames!==refs.length) return;
            } else if (allReferences) {
                if (!refs.length || refs.some(ref=>!/^image:|^data:image\/|\.(png|jpe?g|webp|avif)(?:[?#]|$)/i.test(ref))) return;
            } else if (operation!=='text_to_video' || refs.length || frames) return;
        }
        const input = {resolution,ratio,seconds,count,images:refs.length,videos:0,audios:0};
        const quote = estimate(rule,{...input,allReferences});
        if (quote.pending || quote.partial || quote.needsReview || quote.currency!=='credits' ||
            !Number.isSafeInteger(quote.amount) || quote.amount<1) return;
        return {nodeId,model,kind,prompt,mode:quote.mode,...input,ceiling:quote.amount};
    }

    function eligible(button) {
        return !button.disabled && Array.from(button.childNodes).some(
            child=>child.nodeType===Node.TEXT_NODE && child.textContent.trim()==='重新生成'
        );
    }

    function current(card) {
        const {root,button,canvasId,nodeId,taskId} = card;
        return !disposed && canvasId===canvas() && button.isConnected && root.contains(button) &&
            root.dataset.nodeId===nodeId && root.dataset.taskId===taskId &&
            root.dataset.nodeStatus==='error' && eligible(button);
    }

    async function scan() {
        frame = 0;
        const canvasId = canvas();
        for (const [button,card] of cards) {
            if (!current(card)) {
                card.badge?.remove();
                cards.delete(button);
            }
        }
        if (!canvasId || !host.ops) return;
        const pending = [];
        for (const button of document.querySelectorAll(buttonSelector)) {
            if (cards.has(button) || !eligible(button)) continue;
            const root = button.closest('[data-node-id][data-node-status="error"]');
            if (!root || !['image','video'].includes(root.dataset.canvasNodeType)) continue;
            const {nodeId,taskId} = root.dataset;
            const card = {root,button,canvasId,nodeId,taskId};
            cards.set(button,card);
            pending.push(card);
        }
        if (!pending.length) return;
        try {
            const nodeIds = [...new Set(pending.map(card=>card.nodeId))];
            const data = await host.ops.call('canvas.nodes.get',{canvasId,nodeIds});
            const nodes = new Map(data.nodes.map(node=>[node.id,node]));
            for (const card of pending) {
                const node = nodes.get(card.nodeId);
                const m = node?.metadata;
                if (cards.get(card.button)!==card || !current(card) || !m?.model?.startsWith('jimeng-local::') ||
                    m.taskId!==card.taskId || node.type!==card.root.dataset.canvasNodeType) continue;
                card.member = true;
                card.request = quoteRetry(node);
                if (!card.request) continue;
                const badge = document.createElement('span');
                badge.textContent = '最多 '+card.request.ceiling+' 积分';
                badge.style.whiteSpace = 'nowrap';
                card.button.appendChild(badge);
                card.badge = badge;
            }
        } catch {
            // A missing snapshot cannot authorize a retry.
        }
    }

    function visible(badge) {
        if (!badge?.isConnected || document.hidden) return false;
        if (badge.checkVisibility && !badge.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})) return false;
        const r = badge.getBoundingClientRect();
        if (!(r.width>0 && r.height>0)) return false;
        return [r.left+1,r.right-1].every(x=>badge.contains(document.elementFromPoint(x,r.top+r.height/2)));
    }

    function restore(attempt) {
        attempt.clock?.removeAttribute('data-jm-retry-time');
        attempt.clock = null;
    }

    function tick() {
        const now = performance.now();
        for (const [root,attempt] of attempts) {
            const {taskStatus,taskId,nodeId,nodeStatus} = root.dataset;
            const active = taskStatus==='queued' || taskStatus==='running';
            if (!root.isConnected || attempt.canvasId!==canvas() || taskId!==attempt.taskId || nodeId!==attempt.nodeId ||
                nodeStatus==='success' || (!active && (attempt.start!=null || now-attempt.click>60000))) {
                restore(attempt);
                attempts.delete(root);
                continue;
            }
            if (!active) continue;
            attempt.start ??= now;
            const progress = root.querySelector('[data-canvas-generation-progress][role="status"]');
            const clock = progress?.querySelector('.tabular-nums > span.inline-flex:last-child > span:last-child');
            if (attempt.clock!==clock) restore(attempt);
            if (!clock || !/^已(?:用|等待)\s/.test(clock.textContent)) {
                restore(attempt);
                continue;
            }
            const seconds = Math.floor((now-attempt.start)/1000);
            const minutes = Math.floor(seconds/60);
            attempt.clock = clock;
            clock.dataset.jmRetryTime = '本次已用 '+(minutes ? minutes+'分' : '')+(seconds%60)+'秒';
        }
        if (!attempts.size) {
            clearInterval(timer);
            timer = 0;
        }
    }

    function clicked(event) {
        if (!event.isTrusted || event.defaultPrevented || event.button!==0) return;
        const card = cards.get(event.target.closest?.(buttonSelector));
        if (!card?.member || !current(card)) return;
        const {root,nodeId,canvasId,taskId,request,badge} = card;
        if (taskId && ['failed','cancelled','canceled'].includes(root.dataset.taskStatus)) {
            attempts.set(root,{canvasId,nodeId,taskId,click:performance.now()});
            if (!timer) timer = setInterval(tick,1000);
        }
        if (request && badge.textContent==='最多 '+request.ceiling+' 积分' && visible(badge)) {
            registerClick({...request,canvasId,retry:true});
        }
    }

    // Leave React's original text node intact. Removing the attribute restores it.
    const style = document.createElement('style');
    style.textContent = '[data-jm-retry-time]{font-size:0}[data-jm-retry-time]::after{content:attr(data-jm-retry-time);font-size:var(--fs-label,12px)}';
    document.head.appendChild(style);
    const observer = new MutationObserver(changes=>{
        if (frame) return;
        for (const change of changes) {
            const relevant = change.type==='attributes' || [...change.addedNodes,...change.removedNodes].some(
                el=>el.nodeType===Node.ELEMENT_NODE &&
                    (el.matches('.generation-failure-button') || el.querySelector('.generation-failure-button'))
            );
            if (relevant) {
                if (attempts.size) tick();
                frame = requestAnimationFrame(scan);
                break;
            }
        }
    });
    observer.observe(document.body,{childList:true,subtree:true,attributeFilter:['data-node-status','data-task-id','data-task-status']});
    document.addEventListener('click',clicked,true);
    frame = requestAnimationFrame(scan);
    return ()=>{
        disposed = true;
        observer.disconnect();
        document.removeEventListener('click',clicked,true);
        cancelAnimationFrame(frame);
        clearInterval(timer);
        for (const card of cards.values()) card.badge?.remove();
        for (const attempt of attempts.values()) restore(attempt);
        style.remove();
        cards.clear();
        attempts.clear();
    };
}
