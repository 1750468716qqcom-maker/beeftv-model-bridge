import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const source = readFileSync(process.argv[2], 'utf8');
const code = source + '\nexport { selectedModel, summaryValues };';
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
assert.equal(quote('dreamina_vidu_q3', frame, {images:1}).amount, 195);
assert.equal(quote('dreamina_vidu_q3', frame, {images:1, allReferences:true}).amount, 120);
assert.match(quote('dreamina_vidu_q3', frame, {images:2}).note, /首尾帧/);
assert.equal(quote('dreamina_vidu_q4', frame).label, '待添加参考图');
assert.equal(quote('seedream_5.5', '9:16 · 1.5K · 3 张').amount, 12);
assert.equal(quote('jm_image_model_yc_mj82', '1:1 · 2K · 4 张').amount, 28);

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
    quote('seedance_2.5', frame, {videos:1}),
    quote('seedance_2.5', frame, {audios:1}),
    quote('unpriced', '1:1 · 2K · 1 张'),
    quote('unspecified', '1:1 · 2K · 1 张', {}, 'station'),
]) {
    assert.equal(result.pending, true, result.label);
    assert.equal(result.amount, undefined);
}

assert.equal(quote('clip', '720P · 5s · 2 条', {videos:1, refSeconds:3}, 'station').amount, 8);
assert.equal(quote('clip', '1080P · 5s', {}, 'station').amount, 6.25);
assert.equal(quote('image', '1:1 · 2K · 2 张', {images:2}, 'station').label, '预计 $0.40 + ¥0.2');
