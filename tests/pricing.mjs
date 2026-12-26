import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const source = readFileSync(process.argv[2], 'utf8');
assert.match(source,/\.canvas-model-picker-label\[data-bt-model-name\]::after\{content:attr\(data-bt-model-name\)/);
assert.doesNotMatch(source, /portal\([^;]*,\s*panel\.label\)/);
const code = source + '\nexport { selectedModel, summaryValues, frameRatio, collectInputs, video480Plan, configureVideo, framePreset, planTargets, planSpec, revisedPlan, revisionMessage, planSummary, ledgerTotals, describeVideoResult, flashPreset };';
const client = await import('data:text/javascript;base64,' + Buffer.from(code).toString('base64'));

function quote(id, summary, options = {}, channel = 'jimeng-local') {
    const kind = id.startsWith('seedance') || id.startsWith('dreamina') || id === 'clip' ? 'video' : 'image';
    const rule = client.selectedModel(channel + '::' + id, kind);
    assert.ok(rule, id);
    return client.estimate(rule, {...client.summaryValues(summary, kind), ...options});
}

assert.equal(client.selectedModel('other::seedance_2.5', 'video'), null);
assert.equal(client.selectedModel('jimeng-local::seedance_2.5', 'image'), null);
{
    const fast='jimeng-local::seedance_pro_fast';
    const flash='jimeng-local::seedance_2.6_flash';
    const nodes=['one','two'].map(id=>({id,title:id,type:'video',metadata:{
        model:fast,seconds:5,vquality:'720',size:'16:9',videoStartFrameNodeId:'ref'
    }}));
    nodes.push({id:'three',title:'three',type:'image',metadata:{model:'jimeng-local::seedream_5.5'}});
    const specs=nodes.map(n=>client.planSpec(n));
    assert.deepEqual(client.planTargets(['one'],[...nodes,nodes[0]]),[]);
    const one=client.revisedPlan(specs,'video','two',[flash,fast,flash]);
    assert.deepEqual(one.variants.map(v=>v.model),[fast,flash,fast,specs[2].model]);
    assert.match(client.revisionMessage(one),/同级草稿/);
    assert.match(client.revisionMessage(one),/禁止沿用旧授权/);
    assert.match(client.planSummary(one),/无声/);
    assert.equal(client.revisedPlan(specs,'video','all',[fast,flash]),null);
    const batch=client.revisedPlan(specs,'video','all',[flash]);
    assert.deepEqual(batch.variants.map(v=>v.model),[flash,flash,specs[2].model]);
    assert.equal(client.flashPreset(specs[0].input).patch.seconds,'5');
    assert.equal(client.flashPreset(specs[0].input).patch.vquality,'720p');
    const result={model:fast,resolution:'720p',seconds:5,verified:true};
    assert.match(client.describeVideoResult({...result,hasAudio:false}).short,/无音轨/);
    assert.match(client.describeVideoResult({...result,hasAudio:true,audioCheck:'quiet'}).short,/音量极低/);
    const total=client.ledgerTotals([
        {kind:'image',supplier:'APIJD',qty:2,amount:0.04,status:'succeeded',source:'receipt'},
        {kind:'video',supplier:'即梦',qty:1,amount:10,status:'succeeded',source:'balance'},
        {kind:'image',supplier:'即梦',qty:0,held:7,status:'failed',source:'unknown'},
    ]);
    assert.deepEqual([total.images,total.videos,total.usd,total.points,total.unknown],[2,1,0.04,10,1]);
}
{
    const fast='jimeng-local::seedance_pro_fast';
    const flash='jimeng-local::seedance_2.6_flash';
    const draft={resolution:'720p',ratio:'16:9',seconds:5,images:1,frameRatios:['1:1'],count:1};
    const plan=client.video480Plan(fast,draft);
    assert.equal(plan.model,flash);
    assert.equal(plan.price,'预计 8 积分');
    assert.deepEqual(plan.patch,{model:flash,vquality:'480p',seconds:'4',count:1});
    assert.equal(client.video480Plan(flash,{...draft,resolution:'480p',seconds:4}).active,true);
    assert.equal(client.video480Plan('station::clip',draft),null);
    assert.equal(client.video480Plan(flash,{...draft,unverified:true}),null);
    assert.equal(client.video480Plan(flash,{...draft,images:88}),null);
    const metadata={model:fast,assetId:'old',taskId:'original',videoStartFrameNodeId:'source',status:'success'};
    const calls=[];
    const host={context:{getCanvasId:()=> 'canvas'},ops:{async call(op,params){
        calls.push(op);
        if (op==='canvas.nodes.get') return {canvasId:'canvas',revision:17,nodes:[{id:'v',type:'video',metadata}]};
        assert.equal(op,'canvas.node.configure');
        assert.equal(params.expectedRevision,17);
        Object.assign(metadata,params.patch);
    }}};
    await client.configureVideo(host,'canvas','v',fast,plan.patch);
    assert.deepEqual(calls,['canvas.nodes.get','canvas.node.configure','canvas.nodes.get']);
    assert.equal(metadata.assetId,'old');
    assert.equal(metadata.taskId,'original');
    assert.equal(metadata.videoStartFrameNodeId,'source');
    await assert.rejects(client.configureVideo(host,'canvas','v',fast,plan.patch));
    assert.equal(calls.filter(op=>op==='canvas.node.configure').length,1);
    await client.configureVideo(host,'canvas','v',flash,{size:'1:1'});
    assert.equal(metadata.size,'1:1');
    assert.equal(metadata.vquality,'480p');
}
for (const [resolution, points] of [['480P',60], ['720P',100], ['1080P',240], ['4K',495]]) {
    const result = quote('seedance_2.5', resolution + ' · 16:9 · 5s');
    assert.equal(result.amount, points);
    assert.match(result.note, /历史参考价，按当前账号询价结算/);
    assert.equal(quote('seedance_2.5', resolution + ' · 16:9 · 10s · 2 条').amount, points * 4);
}

const frame = '1080P · 16:9 · 5s';
const sourceFrames = new Map([['still', {type:'image', frameRatio:client.frameRatio(2048,2048)}]]);
const singleFrame = client.collectInputs({nodeType:'video'}, {summary:frame,refs:[{kind:'image',nodeId:'still'}]}, sourceFrames);
const square = quote('dreamina_vidu_q3', frame, singleFrame);
assert.match(square.context, /随首帧 1:1/);
assert.match(square.frameHint, /16:9.+全能参考/);
assert.equal(square.amount, 195);
assert.equal(square.blocked,true);
assert.equal(square.mode,'first_last_frame');
assert.equal(client.framePreset(854,480,['16:9','1:1']),'16:9');
assert.equal(client.framePreset(640,640,['16:9','1:1']),'1:1');
const matching = quote('seedance_2.6_flash','480P · 16:9 · 4s',{images:1,frameRatios:['16:9']});
assert.equal(matching.blocked,undefined);
const allRefs = quote('seedance_2.6_flash','480P · 16:9 · 4s',{images:1,allReferences:true,frameRatios:['1:1']});
assert.equal(allRefs.mode,'m2v');
assert.equal(allRefs.blocked,undefined);
assert.match(quote('dreamina_vidu_q3', frame, {images:1}).context, /随首帧 ·/);
assert.equal(client.frameRatio(undefined,1080), '');
const wide = client.frameRatio(1920,1080);
assert.equal(wide, '16:9');
const paired = quote('dreamina_vidu_q3', frame, {images:2,frameRatios:[wide,client.frameRatio(1280,720)]});
assert.match(paired.context, /随首帧 16:9/);
assert.equal(paired.frameHint, undefined);
const mismatch = quote('dreamina_vidu_q3', frame, {images:2,frameRatios:[wide,'1:1']});
assert.equal(mismatch.label, '首尾帧比例不同');
assert.equal(mismatch.pending, true);
assert.match(mismatch.formula, /首帧 16:9，尾帧 1:1/);
for (const result of [quote('dreamina_vidu_q3', frame, {...singleFrame,allReferences:true}),
                      quote('clip', frame, singleFrame, 'station')]) {
    assert.match(result.context, / · 16:9 · /);
    assert.equal(result.frameHint, undefined);
}
assert.equal(quote('dreamina_vidu_q3', frame, {images:1}).amount, 195);
assert.equal(quote('dreamina_vidu_q3', frame, {images:1, allReferences:true}).amount, 120);
assert.match(quote('dreamina_vidu_q3', frame, {images:2}).note, /首尾帧/);
assert.equal(quote('dreamina_vidu_q4', frame).label, '待添加参考图');
assert.equal(quote('seedream_5.5', '9:16 · 1.5K · 3 张').amount, 12);
assert.equal(quote('jm_image_model_yc_mj82', '1:1 · 2K · 4 张').amount, 28);

for (const options of [{videos:1}, {audios:1}, {images:1, audios:1}, {images:30, videos:10, audios:10}]) {
    const result = quote('seedance_2.5', frame, options);
    assert.equal(result.label, '基础预计 240 积分');
    assert.equal(result.partial, true);
    assert.match(result.note, /参考视频和音频可能另计，实际以上传后即梦报价为准/);
    if (options.audios) assert.match(result.context, /段参考音频/);
}
assert.equal(quote('dreamina_vidu_q4', frame, {images:1, audios:3}).amount, 155);
assert.equal(quote('dreamina_happywan', frame, {images:50, videos:10, audios:10}).amount, 105);
assert.equal(quote('dreamina_happywan', frame, {videos:1}).amount, 105);
assert.equal(quote('dreamina_unpriced', frame, {videos:1}).label, '待询价');
const limited = structuredClone(client.selectedModel('jimeng-local::seedance_2.5', 'video'));
limited.modes.m2v.maxTotal = 3;
limited.modes.m2v.minVideos = 2;
assert.equal(client.estimate(limited, {videos:2, audios:2}).pending, true);
assert.equal(client.estimate(limited, {videos:1, audios:1}).pending, true);
assert.equal(client.estimate(limited, {videos:2, audios:1}).amount, 100);

for (const result of [
    quote('seedream_5.0_pro', '2K · 1 张'),
    quote('seedream_5.0_pro', '2K · 1 张', {images:1}),
    quote('seedream_5.5', '2K · 9 张'),
    quote('jm_image_model_yc_mj82', '2K · 2 张'),
    quote('seedream_5.5', '1600×1100 · 2K · 2 张'),
    quote('seedream_5.5', '7:5 · 2K · 2 张'),
    quote('seedance_2.5', '720P · 16:9 · 31s'),
    quote('seedance_2.5', '720P · 1:3 · 5s'),
    quote('seedance_2.5', frame, {images:31, allReferences:true}),
    quote('seedance_2.5', frame, {videos:11}),
    quote('seedance_2.5', frame, {audios:11}),
    quote('dreamina_vidu_q3', frame, {images:1, videos:1}),
    quote('dreamina_vidu_q4', frame, {audios:1}),
    quote('dreamina_vidu_q4', frame, {images:1, videos:1}),
    quote('dreamina_happywan', frame, {audios:1}),
    quote('seedream_5.5', '2K · 1 张', {audios:1}),
    quote('unpriced', '1:1 · 2K · 1 张'),
    quote('unspecified', '1:1 · 2K · 1 张', {}, 'station'),
]) {
    assert.equal(result.pending, true, result.label);
    assert.equal(result.amount, undefined);
}

assert.equal(quote('clip', '720P · 5s · 2 条', {videos:1, refSeconds:3}, 'station').amount, 8);
assert.equal(quote('clip', '1080P · 5s', {}, 'station').amount, 6.25);
assert.equal(quote('image', '1:1 · 2K · 2 张', {images:2}, 'station').label, '预计 $0.40 + ¥0.2');

// Run the client with an isolated clock, synthetic DOM and in-memory bridge.
// No real service or timer is used, including for delayed duplicate submissions.
const {runInNewContext} = await import('node:vm');
let now = 0;
let scheduledScan;
let tick;
let session = {state:'ready', perClick:true, accountSession:'one', credits:100};
const intents = [];
const listeners = new Map();
const document = {
    head:{appendChild() {}}, body:{},
    addEventListener(name,fn) { listeners.set(name,fn); },
    removeEventListener(name) { listeners.delete(name); },
    createElement() {
        return {
            isConnected:true, style:{}, remove() { this.isConnected=false; },
            getBoundingClientRect:()=>({left:0,top:0,right:80,width:80,height:16}),
            contains(target) { return target===this; },
        };
    },
};
const browser = {
    document, window:{addEventListener() {},removeEventListener() {}},
    Node:{TEXT_NODE:3}, MutationObserver:class { observe() {} disconnect() {} },
    Date:{now:()=>now}, performance:{now:()=>now}, AbortController,
    setTimeout() {}, clearTimeout() {},
    setInterval(fn) { tick=fn; return 1; }, clearInterval() { tick=undefined; },
    requestAnimationFrame(fn) { scheduledScan=fn; return 1; }, cancelAnimationFrame() {},
    async fetch(url,options) {
        if (url.endsWith('/intent')) {
            intents.push({method:options.method, ...JSON.parse(options.body)});
            return {ok:true};
        }
        return {ok:true,json:async()=>session};
    },
};
const ui = runInNewContext(source.replaceAll('export function ', 'function ')+
    '\n({createMemberUI,canvasClicks,watchJimengRetries,activate})',browser);
const slots = new Map();
const host = {
    React:{createElement:()=>null,useSyncExternalStore:(_,get)=>get()},
    contribute(name,payload) { slots.set(name,payload); return ()=>slots.delete(name); },
    context:{getCanvasId:()=> 'fixture'},
};
const member = ui.createMemberUI(host);
const clicks = ui.canvasClicks(host,member.registerClick);
const beforeSubmit = slots.get('generation.beforeSubmit').transform;
const selection = {
    nodeId:'v', model:'jimeng-local::seedance_2.5', kind:'video', resolution:'480p',
    ratio:'16:9', seconds:4, count:1, images:1, videos:0, audios:0, ceiling:48, accountSession:'one',
};
const context = {nodeId:'v',nodeType:'video',model:selection.model,prompt:'final prompt'};
await member.refresh();
assert.equal(member.useAccount().credits,100);
await beforeSubmit(context);
assert.equal(intents.length,0);
clicks.remember(selection);
await beforeSubmit({...context,nodeId:'another'});
assert.equal(intents.length,0);
await Promise.all([beforeSubmit(context),beforeSubmit(context)]);
assert.deepEqual(intents,[{...selection,model:'seedance_2.5',method:'POST',prompt:context.prompt}]);
for (const mismatch of [{model:'jimeng-local::dreamina_vidu_q3'},{model:'station::clip'},{nodeType:'image'}]) {
    clicks.remember(selection);
    await beforeSubmit({...context,...mismatch});
    await beforeSubmit(context);
}
clicks.remember(selection);
now += 16000;
await beforeSubmit(context);
clicks.remember(selection);
session = {...session,accountSession:'two',credits:0};
await member.refresh();
assert.equal(member.useAccount().credits,0);
await beforeSubmit(context);
assert.equal(intents.length,1,'wrong channel, type, expired or switched-account limits are discarded');
clicks.dispose();
assert.equal(slots.has('generation.beforeSubmit'),false);

const clock = {
    textContent:'已用 16分21秒', dataset:{},
    removeAttribute() { delete this.dataset.jmRetryTime; },
};
const retryMetadata = {
    taskId:'same-task',model:selection.model,prompt:'retry prompt',videoEditOperation:'image_to_video',
    videoStartFrameNodeId:'still',references:['resource:still'],seconds:'4',size:'16:9',vquality:'480',count:1,
};
function failedCard(nodeId,patch) {
    const root = {
        dataset:{nodeId,canvasNodeType:'video',nodeStatus:'error',taskStatus:'failed',taskId:'same-task'},
        isConnected:true,contains:target=>target===button,
        querySelector:()=>({querySelector:()=>clock}),
    };
    const button = {
        isConnected:true, closest:()=>root, childNodes:[{nodeType:3,textContent:'重新生成'}],
        appendChild(badge) { this.badge=badge; },
    };
    const node = {id:nodeId,type:'video',metadata:{...retryMetadata,...patch}};
    return {root,button,node};
}
const cards = [failedCard('v'), failedCard('other',{model:'station::clip'}),
    failedCard('missing',{seconds:undefined}), failedCard('uncertain',{videoEditOperation:'reference_to_video'})];
const {root,button} = cards[0];
const reads = [];
document.querySelectorAll=()=>cards.map(card=>card.button);
host.ops = {async call(op,args) {
    reads.push([op,args.canvasId,...args.nodeIds]);
    return {nodes:cards.map(card=>card.node)};
}};
const stop = ui.watchJimengRetries(host,member.registerClick);
await scheduledScan();
assert.deepEqual(reads,[['canvas.nodes.get','fixture','v','other','missing','uncertain']]);
assert.equal(button.badge.textContent,'最多 48 积分');
assert.ok(cards.slice(1).every(card=>!card.button.badge));
const click = listeners.get('click');
const gesture = {button:0,isTrusted:true,target:{closest:()=>button}};
document.elementFromPoint=()=>null;
click(gesture);
document.elementFromPoint=()=>button.badge;
click({...gesture,isTrusted:false});
assert.equal(intents.length,1,'covered and untrusted clicks are ignored');
click(gesture);
assert.equal(intents.length,2);
assert.deepEqual(intents[1],{...selection,method:'POST',model:'seedance_2.5',prompt:'retry prompt',
    accountSession:'two',canvasId:'fixture',mode:'first_last_frame',retry:true});
tick();
assert.equal(clock.dataset.jmRetryTime,undefined);
Object.assign(root.dataset,{taskStatus:'queued',nodeStatus:'loading'});
tick();
assert.equal(clock.dataset.jmRetryTime,'本次已用 0秒');
root.dataset.taskStatus='running';
now+=64000;
tick();
assert.equal(clock.dataset.jmRetryTime,'本次已用 1分4秒');
assert.equal(clock.textContent,'已用 16分21秒');
assert.equal(intents.length,2,'timer updates never submit requests');
root.dataset.taskStatus='succeeded';
tick();
assert.equal(clock.dataset.jmRetryTime,undefined);
assert.equal(tick,undefined);
stop();
member.dispose();
assert.equal(button.badge.isConnected,false);
assert.equal(listeners.size,0);

// Exercise the real prompt action's trusted click/keyboard filters. Render
// twice so readPanel can publish its first committed settings to the action.
const inputHandlers = new Map();
const submit = {parentElement:{contains:element=>element===submit}};
const composer = {
    querySelector(selector) {
        if (selector==='.canvas-node-composer-submit') return submit;
        if (selector==='.canvas-generation-settings-trigger') {
            return {getAttribute:key=>key==='aria-label' ? '480P · 16:9 · 4s · 1 条' : null};
        }
        return null;
    },
    querySelectorAll:()=>[],
    addEventListener:(name,fn)=>inputHandlers.set(name,fn),
    removeEventListener:name=>inputHandlers.delete(name),
};
const state = [];
const layout = [];
let cursor = 0;
host.React = {
    createElement(type,props,...children) {
        if (props?.ref) props.ref.current={isConnected:true,closest:()=>composer};
        return {type,props,children};
    },
    useState(initial) {
        const key=cursor++;
        if (key>=state.length) state.push(initial);
        return [state[key],value=>{state[key]=value;}];
    },
    useRef:current=>({current}), useLayoutEffect:fn=>layout.push(fn), useEffect() {},
    useSyncExternalStore:()=>session,
};
const deactivate = ui.activate(host);
const promptAction = slots.get('canvas.promptActions').component(context);
for (let pass=0; pass<2; pass++) {
    cursor = 0;
    promptAction.type(promptAction.props);
    layout.splice(0).forEach(fn=>fn());
}
const transform = slots.get('generation.beforeSubmit').transform;
const submitEvent = {type:'click',target:{closest:()=>submit},isTrusted:true};
inputHandlers.get('click')({...submitEvent,isTrusted:false});
inputHandlers.get('keydown')({key:'Enter',isTrusted:true,isComposing:true,target:submitEvent.target});
await transform(context);
assert.equal(intents.length,2);
inputHandlers.get('click')(submitEvent);
await transform(context);
await transform(context);
assert.equal(intents.length,3);
assert.deepEqual(intents[2],{...selection,method:'POST',model:'seedance_2.5',images:0,canvasId:'fixture',mode:'t2v',
    prompt:context.prompt,accountSession:'two'});
const activePanel=state.find(item=>item?.root===composer);
activePanel.refs=[{kind:'image',nodeId:'square'}];
const loaded=state.find(item=>typeof item?.nodes?.set==='function');
loaded.key=JSON.stringify(['fixture',['square'],[[null,null]]]);
loaded.nodes.set('square',{type:'image',frameRatio:'1:1'});
cursor=0;
promptAction.type(promptAction.props);
layout.splice(0).forEach(fn=>fn());
let prevented=0;
const conflict={...submitEvent,preventDefault(){prevented++;},stopImmediatePropagation(){}};
inputHandlers.get('click')(conflict);
inputHandlers.get('keydown')({...conflict,type:'keydown',key:'Enter'});
assert.equal(prevented,2);
await transform(context);
assert.equal(intents.length,3,'a mismatched first frame cannot authorize a run');
deactivate();
assert.equal(slots.size,0);

// A completed 480P job stays 480P after editing the parameters for a future 720P run.
{
    let observer;
    let headerBadge;
    let resolveOld;
    const requests=[];
    const header={
        contains:badge=>Boolean(badge && badge.isConnected && badge===headerBadge),
        appendChild:badge=>{headerBadge=badge;},
    };
    const root={
        isConnected:true, dataset:{nodeId:'video',taskId:'original',nodeStatus:'success',canvasNodeType:'video'},
        matches:()=>root.dataset.nodeStatus==='success',querySelector:()=>header,
    };
    const footer={};
    const incoming={resolution:'480p',model:'seedance_2.6_flash',name:'即梦 Seedance 2.6 Flash',
        seconds:4,width:640,height:640,verified:true,requested:'480p'};
    const environment={
        ...browser,
        document:{...document,querySelectorAll:()=>root.matches() ? [root] : []},
        MutationObserver:class { constructor(fn) { observer=fn; } observe() {} disconnect() {} },
        async fetch(url,options) {
            assert.equal(url,'http://127.0.0.1:17891/member/video');
            const data=JSON.parse(options.body);
            requests.push(data);
            if (data.taskId==='slow') await new Promise(done=>{resolveOld=done;});
            const video=data.taskId==='foreign' ? null : incoming;
            return {ok:true,json:async()=>({video})};
        },
    };
    const results=runInNewContext(source.replaceAll('export function ','function ')+
        '\n({watchJimengResults, VideoResult, describeVideoResult})',environment);
    const viewer={
        context:host.context,
        React:{createElement:(type,props,...children)=>({type,props,children}),useSyncExternalStore:(_,get)=>get()},
        ReactDOM:{createPortal:(component,target)=>({component,target})},
        ops:{async call(op,args) {
            assert.equal(op,'canvas.nodes.get');
            assert.equal(args.canvasId,'fixture');
            assert.equal(args.nodeIds.join(','),'video');
            return {nodes:[{id:'video',type:'video',metadata:{
                model:'jimeng-local::next_model',vquality:'720',seconds:'5',
                taskId:root.dataset.taskId,assetId:'original-asset'
            }}]};
        }},
    };
    const compose=(canvasId='fixture')=>results.VideoResult({host:viewer,canvasId,nodeId:'video',
        panel:{root:{querySelector:selector=>selector==='.canvas-node-composer-footer' ? footer : null}}});
    const dispose=results.watchJimengResults(viewer);
    async function render() {
        observer([{type:'attributes',target:root}]);
        scheduledScan();
        await new Promise(done=>setImmediate(done));
    }
    await render();
    assert.deepEqual(requests,[{canvasId:'fixture',nodeId:'video',taskId:'original',assetId:'original-asset'}]);
    assert.equal(headerBadge.textContent,'成片 480P · 4 秒');
    assert.match(headerBadge.title,/640×640/);
    assert.match(headerBadge.title,/已核对即梦回执/);
    assert.equal(compose().target,footer);
    assert.equal(compose().component.children[1].children[0],'Seedance 2.6 Flash · 480P · 4 秒 · 640×640');
    assert.equal(compose().component.children[2].children[0],'下次生成 ↓');
    assert.equal(compose('other'),null);
    await render();
    assert.equal(requests.length,1,'unchanged node does not poll');
    root.dataset.taskId='slow';
    await render();
    assert.equal(headerBadge.isConnected,false);
    root.dataset.taskId='foreign';
    await render();
    resolveOld();
    await new Promise(done=>setImmediate(done));
    assert.equal(compose(),null,'ignore a delayed receipt after changing tasks');
    assert.equal(headerBadge.isConnected,false);
    root.dataset.taskId='latest';
    await render();
    assert.equal(headerBadge.isConnected,true);
    root.dataset.nodeStatus='loading';
    await render();
    assert.equal(headerBadge.isConnected,false);
    assert.equal(compose(),null);
    assert.match(results.describeVideoResult({...incoming,verified:false}).hint,/回执待核对/);
    assert.match(results.describeVideoResult({...incoming,requested:'720p'}).hint,/提交档位 720P/);
    dispose();
}
