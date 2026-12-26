// One in-memory snapshot is shared by the workspace page, canvas panel and composers.
function createMemberUI(host) {
    const {createElement: h, useState, useSyncExternalStore} = host.React;
    const path = '/p/' + encodeURIComponent(host.pluginId || 'beeftv-plugin-canvas-costs');
    const labels = {
        ready: '已连接', loading: '正在读取', offline: '服务离线', login: '待登录',
        mismatch: '账号已变更', pending: '等待授权', error: '同步异常',
    };
    const hints = {
        offline: '请启动本机即梦服务，再刷新余额。',
        login: '请登录即梦个人空间，完成后会自动更新余额。',
        mismatch: '当前登录与绑定账号不同，已暂停提交。请切换到要使用的账号。',
        pending: '请在即梦官方页面完成授权。返回后会自动同步账号和模型。',
        error: '暂时无法读取即梦账号，请刷新重试。',
    };
    const initial = {
        state: 'loading', name: '', credits: null, vip: false, images: 0, videos: 0,
        checkedAt: 0, models: [], recent: [], message: '', busy: '', accountSession: '', perClick: true,
    };
    const listeners = new Set();
    let snapshot = initial;
    let request = null;
    let timer;
    let afterTask;
    let disposed = false;
    let refreshQueued = false;

    function update(next) {
        snapshot = next;
        for (const changed of listeners) changed();
    }

    function numberOrNull(value) {
        if (value == null || value === '' || typeof value === 'boolean') return null;
        const amount = Number(value);
        return Number.isFinite(amount) && amount >= 0 ? amount : null;
    }

    function normalize(data) {
        if (!data || !Object.hasOwn(labels, data.state)) return {...initial, state: 'error'};
        const ready = data.state === 'ready';
        return {
            ...initial, state: data.state,
            name: typeof data.name === 'string' ? data.name : '',
            credits: ready ? numberOrNull(data.credits) : null,
            accountSession: ready && typeof data.accountSession === 'string' ? data.accountSession : '',
            perClick: data.perClick !== false,
            vip: ready && data.vip === true,
            checkedAt: numberOrNull(data.checkedAt) || 0,
            images: ready ? numberOrNull(data.images) || 0 : 0,
            videos: ready ? numberOrNull(data.videos) || 0 : 0,
            models: ready && Array.isArray(data.models) ? data.models : [],
            recent: ready && Array.isArray(data.recent) ? data.recent : [],
            message: typeof data.message === 'string' ? data.message : '',
        };
    }

    function schedule() {
        clearTimeout(timer);
        if (disposed || !listeners.size || document.hidden || request) return;
        const waiting = snapshot.state === 'pending' || snapshot.state === 'loading';
        const retrieving = snapshot.recent.slice(0,10).some(job => job.recoverable && !job.saved);
        timer = setTimeout(() => read('status', retrieving), waiting ? 2500 : retrieving ? 12000 : 45000);
    }

    async function read(action, force = false) {
        if (disposed) return snapshot;
        if (request) {
            if (force && action === 'status') refreshQueued = true;
            return snapshot;
        }
        clearTimeout(timer);
        const controller = new AbortController();
        request = controller;
        const timeout = setTimeout(() => controller.abort(), action === 'status' ? 16000 : 65000);
        update({...snapshot, busy: action});
        try {
            const url = 'http://127.0.0.1:17891/member/' + action + (force ? '?refresh=1' : '');
            const response = await fetch(url, {
                method: action === 'status' ? 'GET' : 'POST',
                headers: {'X-BeefTV-Member': '1'}, credentials: 'omit', cache: 'no-store',
                redirect: 'error', referrerPolicy: 'no-referrer', signal: controller.signal,
            });
            const data = await response.json();
            if (!disposed) update(normalize(data));
        } catch {
            if (!disposed) update({...initial, state: 'offline'});
        } finally {
            clearTimeout(timeout);
            request = null;
            if (refreshQueued && listeners.size && !disposed) {
                refreshQueued = false;
                void read('status', true);
            } else {
                schedule();
            }
        }
        return snapshot;
    }

    const refresh = () => read('status', true);
    const sync = () => read('sync');
    const login = () => read('login');
    const open = () => host.ui.navigate(path);
    const getAccount = () => snapshot;
    const getInactive = () => initial;
    const inactive = () => () => {};
    function subscribe(changed) {
        if (disposed) return inactive();
        listeners.add(changed);
        if (listeners.size === 1) void read('status');
        return () => {
            listeners.delete(changed);
            if (!listeners.size) {
                clearTimeout(timer);
                clearTimeout(afterTask);
                refreshQueued = false;
            }
        };
    }
    function useAccount(active = true) {
        return useSyncExternalStore(active ? subscribe : inactive, active ? getAccount : getInactive);
    }
    function focused() {
        if (document.hidden) clearTimeout(timer);
        else if (listeners.size && !request) void refresh();
    }
    function taskChanged() {
        clearTimeout(afterTask);
        if (listeners.size && !document.hidden) afterTask = setTimeout(refresh, 950);
    }

    async function registerClick(selection) {
        if (disposed || !selection || !selection.prompt?.trim()) return;
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 4500);
        const options = {
            headers: {'X-BeefTV-Member': '1', 'Content-Type': 'application/json'},
            credentials: 'omit', cache: 'no-store', redirect: 'error', referrerPolicy: 'no-referrer',
            signal: controller.signal,
        };
        try {
            const base = 'http://127.0.0.1:17891/member/';
            let account = snapshot;
            if (!account.accountSession) {
                const response = await fetch(base + 'status', options);
                account = normalize(await response.json());
            }
            const accountSession = selection.accountSession || account.accountSession;
            if (disposed || !accountSession || !account.perClick || accountSession !== account.accountSession) return;
            const model = selection.model.split('::').at(-1);
            const body = JSON.stringify({...selection, model, accountSession});
            const result = await fetch(base + 'intent', {...options, method: 'POST', body});
            if (!result.ok) void refresh();
        } catch {
            // An unmatched request is restricted to a zero-credit quote by the bridge.
            if (!disposed) void refresh();
        } finally {
            clearTimeout(timeout);
        }
    }

    const style = document.createElement('style');
    style.textContent = [
        '.bt-member{container-type:inline-size;box-sizing:border-box;height:100%;max-height:100%;min-height:0;width:100%;overflow:auto;overscroll-behavior:contain;font:inherit;color:inherit;--line:color-mix(in srgb,currentColor 13%,transparent);--soft:color-mix(in srgb,currentColor 4%,transparent);--ok:color-mix(in srgb,#11b292 72%,currentColor);--caution:color-mix(in srgb,#e08a22 70%,currentColor)}',
        '.bt-member *{box-sizing:border-box}.bt-member h1,.bt-member h2,.bt-member p{margin:0;color:inherit}',
        '.bt-member .jm-body{max-width:1100px;margin:auto;padding:clamp(14px,4cqw,44px);font-size:14px;line-height:1.55;font-variant-numeric:tabular-nums}',
        '.bt-member h1{font-weight:650;font-size:21px}.bt-member h2{font-size:15px;font-weight:650}',
        '.bt-member .jm-row{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}',
        '.bt-member .jm-actions{display:flex;flex-wrap:wrap;gap:7px;align-items:center}',
        '.bt-member button,.bt-member input{appearance:none;border:1px solid var(--line);background:transparent;color:inherit;border-radius:8px;font:inherit;font-size:13px;padding:7px 12px}',
        '.bt-member button{display:inline-flex;align-items:center;justify-content:center;gap:5px;cursor:pointer;white-space:nowrap}',
        '.bt-member button:hover:not(:disabled){background-color:var(--soft)}.bt-member button:disabled{opacity:.55;cursor:default}',
        '.bt-member button:focus-visible,.bt-member input:focus-visible{outline:2px solid var(--ok);outline-offset:2px}',
        '.bt-member button.jm-primary{background:#067460;color:#fff;border-color:transparent}.bt-member button.jm-primary:hover:not(:disabled){background:#075a4d}',
        '.bt-member .jm-hero{border-radius:16px;border:1px solid var(--line);background:color-mix(in srgb,#12a68b 7%,transparent);padding:clamp(16px,3cqw,27px);margin:18px 0 24px;display:grid;grid-template-columns:minmax(200px,1fr) auto;gap:16px;align-items:center}',
        '.bt-member .jm-amount{font-size:40px;font-weight:650;line-height:1.35;letter-spacing:-1px}.bt-member .jm-amount small{font-size:14px;font-weight:500;letter-spacing:0;margin-left:8px}',
        '.bt-member .jm-account{display:grid;gap:9px;justify-items:end;overflow-wrap:anywhere;min-width:0}',
        '.bt-member .jm-muted{font-size:12px;opacity:.72}.bt-member .jm-message{grid-column:1/-1;font-size:13px;overflow-wrap:anywhere}',
        '.bt-member .jm-status{display:inline-flex;gap:6px;align-items:center;font-size:13px}.bt-member .jm-status:before{content:"";width:8px;height:8px;border-radius:50%;background:var(--caution)}',
        '.bt-member [data-tone=ok]:before{background:var(--ok)}.bt-member .jm-warning{color:var(--caution)}',
        '.bt-member .jm-sections{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(280px,1fr);gap:clamp(18px,4cqw,38px)}',
        '.bt-member .jm-search{margin:12px 0 8px;width:100%;background:var(--soft)}',
        '.bt-member .jm-tabs{display:flex;flex-wrap:wrap;gap:4px;margin:4px 0 12px}.bt-member .jm-tabs button{padding:4px 9px;border-color:transparent;font-size:12px}',
        '.bt-member button[aria-pressed=true]{background:color-mix(in srgb,#12a68b 14%,transparent);border-color:color-mix(in srgb,#12a68b 37%,transparent)}',
        '.bt-member .jm-list{margin:0;padding:0;list-style:none}.bt-member .jm-list li{border-top:1px solid var(--line);padding:12px 0;display:grid;gap:5px;min-width:0;overflow-wrap:anywhere;font-size:13px}',
        '.bt-member .jm-name{font-weight:560}.bt-member .jm-chip{padding:2px 7px;border-radius:5px;background:var(--soft);font-size:12px}',
        '.bt-member .jm-reason{font-size:12px;overflow-wrap:anywhere}.bt-member .jm-recent>p{margin:7px 0 12px}',
        '@container (max-width:760px){.bt-member .jm-sections{grid-template-columns:1fr}.bt-member .jm-recent{order:-1}.bt-member .jm-recent ul{max-height:245px;overflow-y:auto}}',
        '@container (max-width:560px){.bt-member .jm-hero{grid-template-columns:1fr}.bt-member .jm-account{justify-items:start}.bt-member .jm-amount{font-size:33px}.bt-member h1{font-size:18px}.bt-member .jm-body{font-size:13px}}',
    ].join(String.fromCharCode(10));
    document.head.appendChild(style);

    function clock(value, date = false) {
        if (!Number(value)) return '';
        const time = new Date(Number(value) * 1000);
        if (!Number.isFinite(time.getTime())) return '';
        const options = {hour: '2-digit', minute: '2-digit', hour12: false};
        if (date) Object.assign(options, {month: '2-digit', day: '2-digit'});
        else options.second = '2-digit';
        return time.toLocaleString('zh-CN', options);
    }

    function Catalog({account}) {
        const [filter, setFilter] = useState('all');
        const [search, setSearch] = useState('');
        const supports480 = m => m.kind==='video' && m.resolutions?.some(r => resolutionId(r)==='480p');
        const choices = [
            ['all', '全部', () => true], ['image', '生图 ' + account.images, m => m.kind === 'image'],
            ['video', '视频 ' + account.videos, m => m.kind === 'video'],
            ['480p', '480P '+account.models.filter(supports480).length, supports480],
            ['clips', '可参考视频', m => m.maxVideos > 0], ['sounds', '可参考音频', m => m.maxAudios > 0],
        ];
        const include = choices.find(([id]) => id === filter)[2];
        const query = search.trim().toLowerCase();
        const models = account.models.filter(m => include(m) &&
            [m.name, m.id, ...(m.resolutions || [])].join(' ').toLowerCase().includes(query));
        return h('section', null,
            h('div', {className: 'jm-row'}, h('h2', null, '可用模型'), h('span', {className: 'jm-muted'}, '参考素材上限')),
            h('input', {type: 'search', className: 'jm-search', placeholder: '搜索名称或型号', 'aria-label': '搜索即梦模型',
                value: search, onChange: e => setSearch(e.target.value)}),
            h('div', {className: 'jm-tabs', role: 'group', 'aria-label': '筛选即梦模型'},
                choices.map(([id, label]) => h('button', {key: id, type: 'button', 'aria-pressed': id === filter,
                    onClick: () => setFilter(id)}, label))),
            models.length ? h('ul', {className: 'jm-list'}, models.map(model => {
                const limits = [['图片', model.maxImages, '张'], ['视频', model.maxVideos, '段'], ['音频', model.maxAudios, '段']];
                return h('li', {key: model.id},
                    h('div', {className: 'jm-row'}, h('span', {className: 'jm-name', title: model.id}, model.menu || model.name || model.id),
                        h('span', {className: 'jm-muted'}, model.kind === 'image' ? '生图' : '视频')),
                    model.kind==='video' && model.resolutions?.length>0 &&
                        h('div',{className:'jm-muted'},model.resolutions.map(r=>r.toUpperCase()).join(' · ')),
                    h('div', {className: 'jm-actions'}, limits.filter(([, n]) => n > 0).map(([name, n, unit]) =>
                        h('span', {key: name, className: 'jm-chip'}, name + ' ' + n + ' ' + unit))));
            })) : h('p', {className: 'jm-muted'}, account.models.length ? '没有匹配的模型' : '请同步模型目录。'));
    }

    function Recent({account}) {
        const [limit, setLimit] = useState(10);
        const [notice, setNotice] = useState({});
        const restored = {bound:'已回到画布', running:'画布处理中', requested:'正在取回', saved:'已保存到本机',
            detached:'原节点已变化，成品保存在本机', unavailable:'已保存到本机，等待连接画布', failed:'已保存到本机，画布取回待核对'};
        async function action(job, verb) {
            const {id} = job;
            setNotice({id, pending:true, text:verb==='open' ? '正在打开…' : '正在核对原任务…'});
            try {
                const reply = await fetch('http://127.0.0.1:17891/member/'+verb, {
                    method:'POST', headers:{'X-BeefTV-Member':'1','Content-Type':'application/json'},
                    credentials:'omit', redirect:'error', cache:'no-store', referrerPolicy:'no-referrer',
                    body:JSON.stringify({id,accountSession:account.accountSession})
                });
                const data = await reply.json();
                if (!reply.ok || !data.ok) {
                    setNotice({id,text:data.error?.message || '请先刷新账号。'});
                    return;
                }
                setNotice({id,text:verb==='open' ? '' : '已请求取回原件。', updated:account.checkedAt});
                if (verb==='recover') taskChanged();
            } catch {
                setNotice({id,text:'请检查本机连接后再取回。'});
            }
        }
        const names = new Map(account.models.map(m => [m.id, m.name]));
        const states = {completed: '已完成', failed: '生成失败', blocked: '提交前停止', preparing: '准备中',
            queued: '排队中', in_progress: '生成中', unknown: '待核实', cancelled: '已取消'};
        return h('section', {className: 'jm-recent'}, h('h2', null, '最近任务'),
            h('p', {className: 'jm-muted'}, '报价为积分上限，实际扣费和退回以即梦结算为准。'),
            account.recent.length ? h('ul', {className: 'jm-list'}, account.recent.slice(0,limit).map((job, index) => {
                const amount = numberOrNull(job.quoted);
                const specs = job.kind==='video' && job.resolution ? [
                    (job.verified ? '即梦成片 ' : '提交 ')+job.resolution.toUpperCase(),
                    job.seconds ? job.seconds+' 秒' : '',
                    job.width && job.height ? job.width+'×'+job.height : '',
                ].filter(Boolean).join(' · ') : '';
                const elapsed = job.finishedAt > job.created ? job.finishedAt - job.created : 0;
                const warning = ['failed', 'blocked', 'unknown'].includes(job.status);
                const result=job.downloadPending ? '等待取回' :
                    job.saved ? restored[job.restored] || '已保存到本机' : '正在取回原件';
                return h('li', {key: job.id || index},
                    h('div', {className: 'jm-row'}, h('span', {className: 'jm-name'}, names.get(job.model) || job.model),
                        h('span', {className: warning ? 'jm-warning' : ''}, states[job.status] || '待核实')),
                    specs && h('div', {className:'jm-muted'}, specs),
                    h('div', {className: 'jm-row jm-muted'}, h('span', null, clock(job.created, true),
                        elapsed ? ' · 本次 ' + (elapsed >= 60 ? Math.floor(elapsed / 60) + '分' : '') + elapsed % 60 + '秒' : ''),
                        h('span', null, amount == null ? '无报价记录' : '报价上限 ' + amount + ' 积分')),
                    job.reason && h('span', {className: 'jm-reason'}, job.reason),
                    job.recoverable && h('div', {className:'jm-actions'},
                        (job.saved || job.status==='completed') && h('small',null,result),
                        job.saved>0 && h('button',{type:'button',disabled:notice.pending,
                            onClick:()=>action(job,'open')},'打开文件夹'),
                        h('button',{type:'button',disabled:notice.pending,onClick:()=>action(job,'recover')},'取回原件')),
                    notice.id===job.id && notice.text && (!notice.updated || notice.updated===account.checkedAt)
                        && h('small', {role:'status'},notice.text));
            })) : h('p', {className: 'jm-muted'}, '暂无本机任务'),
            account.recent.length>limit && h('button',{type:'button',onClick:()=>setLimit(limit+10)},'查看更多'));
    }

    function AccountView() {
        const account = useAccount();
        const ready = account.state === 'ready';
        const pending = account.state === 'pending';
        const busy = Boolean(account.busy);
        const message = account.message || hints[account.state];
        const loginLabel = pending || account.busy === 'login' ? '等待授权' : ready || account.state === 'mismatch' ? '切换账号' : '登录即梦';
        return h('div', {className: 'bt-member'}, h('div', {className: 'jm-body'},
            h('header', {className: 'jm-row'}, h('h1', null, '即梦账号'),
                h('span', {className: 'jm-status', 'data-tone': ready ? 'ok' : 'wait', role: 'status'}, labels[account.state])),
            h('section', {className: 'jm-hero'},
                h('div', null, h('div', null, '可用积分'),
                    h('div', {className: 'jm-amount', 'aria-live': 'polite'}, account.credits ?? '—', h('small', null, '积分')),
                    h('div', {className: 'jm-muted'}, account.checkedAt ? '更新于 ' + clock(account.checkedAt) : '等待同步')),
                h('div', {className: 'jm-account'},
                    ready && h('div', {className: 'jm-actions'}, h('strong', null, account.name || '个人空间'),
                        h('span', {className: 'jm-chip'}, account.vip ? '即梦会员' : '普通账号')),
                    h('div', {className: 'jm-actions'},
                        h('button', {type: 'button', disabled: busy, onClick: refresh}, account.busy === 'status' ? '刷新中' : '刷新余额'),
                        ready && h('button', {type: 'button', className: 'jm-primary', disabled: busy, onClick: sync},
                            account.busy === 'sync' ? '同步中' : '同步模型'),
                        h('button', {type: 'button', className: ready ? '' : 'jm-primary', onClick: login,
                            disabled: busy || pending || account.state === 'offline' || account.state === 'loading'}, loginLabel))),
                message && h('p', {className: 'jm-message', role: 'status'}, message)),
            ready && h('div', {className: 'jm-sections'}, h(Recent, {account,key:account.accountSession}), h(Catalog, {account}))));
    }

    const icon = h('svg', {width: 18, height: 18, viewBox: '0 0 24 24', fill: 'none',
        stroke: 'currentColor', strokeWidth: 1.7, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true},
        h('circle', {cx: 9, cy: 8, r: 3.5}), h('path', {d: 'M2.5 20v-1a6.5 5 0 0 1 12-2.7M18 8l1.5 4.5L23 14l-3.5 1.5L18 20l-1.5-4.5L13 14l3.5-1.5Z'}));
    const detach = [
        host.contribute('app.page', {path: '', title: '即梦账号', component: AccountView}),
        host.contribute('app.sidebar', {id: 'jimeng-member', label: '即梦账号', icon, path}),
        host.contribute('canvas.sidePanel', {id: 'jimeng-member', title: '即梦账号', icon, component: AccountView}),
    ];
    for (const event of ['generation.submitted', 'generation.completed', 'generation.failed']) {
        detach.push(host.events?.on(event, taskChanged));
    }
    window.addEventListener('focus', focused);
    document.addEventListener('visibilitychange', focused);
    function dispose() {
        disposed = true;
        clearTimeout(timer);
        clearTimeout(afterTask);
        request?.abort();
        listeners.clear();
        for (const off of detach) off?.();
        window.removeEventListener('focus', focused);
        document.removeEventListener('visibilitychange', focused);
        style.remove();
    }
    return {useAccount, AccountView, dispose, refresh, sync, login, open, path, registerClick};
}
