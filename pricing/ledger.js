function ledgerEntry(row) {
    const rule=Object.hasOwn(rates,row.model) ? rates[row.model] : null;
    const station=row.supplier==='APIJD';
    const identified=rule && rule.kind===row.kind && ((station && rule.supplier==='APIJD') ||
        (row.supplier==='即梦' && rule.channel==='jimeng-local'));
    const item={...row,name:identified ? rule.name : row.model || '未知型号'};
    if (!identified || row.amount!=null || row.status!=='succeeded') return item;
    const count=row.kind==='image' && row.qty ? row.qty : row.count;
    if (row.kind==='video' && !row.seconds && rule.unit!=='次') return item;
    if (!row.resolution && (rule.units || rule.tiers?.some(t=>t.resolution))) return item;
    const result=estimate(rule,{...row,resolution:resolutionId(row.resolution),count,refSeconds:null});
    if (!result.pending && !result.partial && !result.needsReview && Number.isFinite(result.amount)) {
        item.amount=result.amount;
        item.cny=result.cny || 0;
        item.source='estimate';
    }
    return item;
}

function ledgerTotals(items) {
    const total={images:0,videos:0,points:0,usd:0,cny:0,unknown:0,active:0,failed:0,estimated:0,correlated:0};
    for (const row of items) {
        if (row.status==='succeeded') total[row.kind==='video'?'videos':'images']+=row.qty || 0;
        else if (['failed','cancelled','canceled','retrievable'].includes(row.status)) total.failed++;
        else {total.active++;continue;}
        if (!Number.isFinite(row.amount)) {total.unknown++;continue;}
        if (row.source==='estimate' || row.source==='quote') total.estimated++;
        if (row.source==='correlated') total.correlated++;
        if (row.supplier==='APIJD') {
            total.usd=round(total.usd+row.amount);
            total.cny=round(total.cny+(row.cny || 0));
        } else if (row.supplier==='即梦') total.points+=row.amount;
    }
    return total;
}

function installLedger(host) {
    const {createElement:h,useEffect,useState}=host.React;
    const status={succeeded:'成功',failed:'失败',canceled:'已取消',cancelled:'已取消',retrievable:'待取回'};
    const sources={balance:'余额差额与报价一致',receipt:'请求号核对',correlated:'日志匹配',
        quote:'报价上限',estimate:'费率估算',stopped:'未扣费',unknown:'待核对'};
    function amount(row) {
        if (row.amount==null) return row.held!=null ? '预留 '+row.held+' 分' : '待核对';
        if (row.source==='stopped') return '0';
        if (row.supplier==='即梦') return row.amount+' 积分';
        return dollars(row.amount)+(row.cny ? ' + ¥'+row.cny : '');
    }
    function format(row) {
        return [row.resolution && resolutionId(row.resolution).toUpperCase(),
            row.seconds && row.seconds+'秒',row.qty ? row.qty+(row.kind==='image'?'张':'条') : '',
            status[row.status] || '进行中'].filter(Boolean).join(' · ');
    }
    const style=document.createElement('style');
    style.textContent=[
        '.bt-ledger{height:100%;padding:16px;overflow:auto;font:inherit;font-size:13px;line-height:1.55;font-variant-numeric:tabular-nums;color:inherit;box-sizing:border-box}',
        '.bt-ledger header,.bt-ledger .cost-row{display:flex;align-items:center;gap:8px;justify-content:space-between;flex-wrap:wrap}',
        '.bt-ledger h2{margin:0;font-size:17px;color:inherit}.bt-ledger p{margin:6px 0;opacity:.79;font-size:12px}',
        '.bt-ledger button{font:inherit;font-size:12px;padding:4px 8px;border-radius:7px;cursor:pointer;background:transparent;border:1px solid color-mix(in srgb,currentColor 20%,transparent);color:inherit}',
        '.bt-ledger button[aria-pressed=true]{background:color-mix(in srgb,#14b8a6 16%,transparent)}',
        '.bt-ledger .bt-amounts{padding:13px 14px;background:color-mix(in srgb,#14b8a6 10%,transparent);border-radius:12px;margin:10px 0}',
        '.bt-ledger .bt-amounts strong{font-size:21px;font-weight:650}.bt-ledger .cost-row{padding:5px 0}',
        '.bt-ledger article{border-top:1px solid color-mix(in srgb,currentColor 14%,transparent);padding:8px 0;overflow-wrap:anywhere}',
        '.bt-ledger small{opacity:.75;font-size:12px}.bt-ledger .cost-row span{min-width:0;overflow-wrap:anywhere}',
        '.bt-ledger .cost-row>b{white-space:nowrap}.bt-ledger .cost-row button:disabled{opacity:.6;cursor:wait}',
    ].join('\n');
    document.head.appendChild(style);
    function Page({canvasId}) {
        const id=canvasId || host.context?.getCanvasId?.();
        const [info,setInfo]=useState(null);
        const [error,setError]=useState('');
        const [busy,setBusy]=useState(false);
        const [filter,setFilter]=useState('全部');
        const [trigger,setTrigger]=useState(0);
        useEffect(()=>{
            if (!id) return;
            let closed=false;
            let request, timer;
            async function refresh(force) {
                if (closed || request || document.hidden) return;
                setBusy(true);
                request=new AbortController();
                const timeout=setTimeout(()=>request?.abort(),35000);
                try {
                    const response=await fetch('http://127.0.0.1:'+(memberEnabled ? 17891 : 17892)+'/member/ledger',{
                        method:'POST',headers:{'X-BeefTV-Member':'1','Content-Type':'application/json'},
                        body:JSON.stringify({canvasId:id,force}),signal:request.signal,
                        redirect:'error',credentials:'omit',cache:'no-store',referrerPolicy:'no-referrer'
                    });
                    const data=await response.json();
                    if (!response.ok || !Array.isArray(data.rows)) throw Error();
                    if (!closed) {
                        setInfo({...data,id,rows:data.rows.map(ledgerEntry)});
                        setError('');
                    }
                } catch {
                    if (!closed) setError('暂时无法同步，请检查本机桥接服务后刷新。');
                } finally {
                    clearTimeout(timeout);
                    request=null;
                    if (!closed) setBusy(false);
                }
            }
            void refresh(trigger>0);
            const after=()=>{clearTimeout(timer);timer=setTimeout(()=>refresh(true),1500);};
            const events=['generation.completed','generation.failed','assistant.turnCompleted'].map(name=>host.events?.on(name,after));
            const interval=setInterval(()=>refresh(false),60000);
            return ()=>{
                closed=true;
                request?.abort();
                clearTimeout(timer);
                clearInterval(interval);
                for (const off of events) off?.();
            };
        },[id,trigger]);
        const current=info?.id===id ? info : null;
        const rows=current?.rows || [];
        const totals=ledgerTotals(rows);
        const breakdown=['全部','图片','视频','待核对'];
        const shown=rows.filter(row=>filter==='全部' || (filter==='待核对' ? row.amount==null : row.kind===(filter==='视频'?'video':'image')));
        const money=(totals.correlated || totals.estimated ? '约 ' : '')+dollars(totals.usd)+(totals.cny ? ' + ¥'+totals.cny : '');
        const points=(rows.some(r=>r.supplier==='即梦' && ['quote','estimate','balance'].includes(r.source)) ? '约 ' : '')+totals.points+' 积分';
        const short=totals.images+' 张图片 · '+totals.videos+' 条视频';
        const summary='本画布已生成 '+short+'。即梦 '+points+'，APIJD '+money+'。待核对 '+totals.unknown+' 笔。';
        const [copied,setCopied]=useState('');
        const copy=async()=>{
            try {
                await navigator.clipboard.writeText(summary+'\n'+rows.map(row=>[row.time,row.supplier,row.name,format(row),amount(row),sources[row.source]].join('  ')).join('\n'));
                setCopied('已复制');
            } catch {setCopied('请选中明细复制');}
        };
        return h('div',{className:'bt-ledger'},
            h('header',null,h('h2',null,'本画布费用'),h('button',{type:'button',disabled:busy,onClick:()=>setTrigger(x=>x+1)},busy?'核对中…':'刷新')),
            error && h('p',{role:'status'},error),
            !current && !error && h('p',null,id ? '正在读取生成记录…' : '请打开画布。'),
            current && h(host.React.Fragment,null,
                h('div',{className:'bt-amounts'},
                    h('div',null,short),
                    h('div',{className:'cost-row'},h('span',null,'即梦'),h('strong',null,points)),
                    h('div',{className:'cost-row'},h('span',null,'APIJD'),h('strong',null,money)),
                    h('small',null,'共 '+rows.length+' 笔 · 失败或取消 '+totals.failed+' · 进行中 '+totals.active+' · 待核 '+totals.unknown)),
                h('p',null,'仅统计本画布图片和视频。待核金额不计入合计。'),
                rows.some(row=>row.source==='balance') && h('p',null,'即梦按余额差额与报价核对，最终扣费和退款以积分明细为准。'),
                totals.correlated>0 && h('p',null,totals.correlated+' 笔按站内消费日志的时间、型号和出图数匹配，缺少逐笔请求号。'),
                totals.estimated>0 && h('p',null,totals.estimated+' 笔按报价或费率估算，实际结算以平台账单为准。'),
                !current.logsAvailable && h('p',null,'中转站消费日志未完整返回。'),
                current.limited && h('p',null,'较早的记录可能尚未载入。'),
                h('div',{className:'cost-row'},h('small',null,'更新于 '+new Date(current.updated*1000).toLocaleTimeString()),
                    h('button',{type:'button',onClick:copy},copied || '复制总结和明细')),
                h('div',{className:'cost-row'},breakdown.map(label=>h('button',{type:'button',key:label,
                    'aria-pressed':label===filter,onClick:()=>setFilter(label)},label))),
                !shown.length && h('p',null,'暂无记录'),
                shown.map(row=>h('article',{key:row.id},
                    h('div',{className:'cost-row'},h('span',null,row.name),h('b',null,amount(row))),
                    h('div',null,format(row)),
                    h('small',null,[new Date(row.time).toLocaleString('zh-CN'),row.supplier,
                        sources[row.source] || '待核对'].join(' · '))))));
    }
    const icon=h('svg',{width:17,height:17,viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',strokeWidth:1.7},
        h('path',{d:'M5 3h14v18l-3-2-4 2-4-2-3 2zM8 8h8M8 12h8M8 16h4'}));
    const off=host.contribute('canvas.sidePanel',{id:'canvas-cost-summary',title:'费用总结',icon,component:Page});
    return ()=>{off?.();style.remove();};
}
