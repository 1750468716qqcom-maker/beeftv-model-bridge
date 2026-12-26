import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const source = readFileSync(process.argv[2], 'utf8');
const code = source + '\nexport { selectedModel, summaryValues, frameRatio, collectInputs };';
const client = await import('data:text/javascript;base64,' + Buffer.from(code).toString('base64'));

function quote(id, summary, options = {}, channel = 'jimeng-local') {
    const kind = id.startsWith('seedance') || id.startsWith('dreamina') || id === 'clip' ? 'video' : 'image';
    const rule = client.selectedModel(channel + '::' + id, kind);
    assert.ok(rule, id);
    return client.estimate(rule, {...client.summaryValues(summary, kind), ...options});
}

assert.equal(client.selectedModel('other::seedance_2.5', 'video'), null);
assert.equal(client.selectedModel('jimeng-local::seedance_2.5', 'image'), null);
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
    accountSession:'two',canvasId:'fixture',retry:true});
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
assert.deepEqual(intents[2],{...selection,method:'POST',model:'seedance_2.5',images:0,canvasId:'fixture',
    prompt:context.prompt,accountSession:'two'});
deactivate();
assert.equal(slots.size,0);
