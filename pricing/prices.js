// All estimates use the current selection. The provider's unit stays separate
// from historical Jimeng credits and from any reference fee quoted in CNY.
const round = value => Math.round((value + Number.EPSILON) * 1000000) / 1000000;
function dollars(value) {
    const amount = round(value);
    return '$' + (Math.abs(amount * 100 - Math.round(amount * 100)) < 1e-7
        ? amount.toFixed(2) : String(amount));
}

function resolutionId(input) {
    const text = String(input || '').trim().toLowerCase();
    if (text === '2k' || /^1440p?$/.test(text)) return '2k';
    if (text === '4k' || /^2160p?$/.test(text)) return '4k';
    return text.replace(/^(\d{3,4})p?$/, '$1p');
}

function summaryValues(summary, kind) {
    const text = summary.replace(/^高级设置[：:]\s*/, '');
    const parts = text.split(/\s*·\s*/);
    const resolution = parts.map(v => v.match(/^(\d+(?:\.\d+)?\s*[pPkK]|\d{3,4})(?:\s|$)/)?.[1]).filter(Boolean);
    const seconds = text.match(/(?:^|[·\s])(\d+(?:\.\d+)?)\s*(?:s|秒)(?:$|[·\s])/i);
    const count = text.match(/(?:^|[·\s])(\d+)\s*(?:张|组|次|条)(?:$|[·\s])/);
    const ratio = text.match(/(?:^|[·\s])(\d+\s*[:：]\s*\d+)(?:$|[·\s])/)?.[1];
    const pixels = text.match(/(\d{3,5})[×x](\d{3,5})/i);
    return {
        resolution: resolutionId(resolution.at(-1)?.replace(/\s/g,'')),
        seconds: seconds ? Number(seconds[1]) : undefined,
        automatic: /随原视频|自动时长/.test(text) || (kind==='video' && parts.includes('自动')),
        ratio: ratio?.replace(/\s/g,'').replace('：',':'),
        pixels: pixels && (pixels[1]+'×'+pixels[2]),
        count: count ? Number(count[1]) : undefined,
        layer: text.includes('图层拆分'),
        groupLimit: Number(text.match(/每组最多\s*(\d+)\s*张/)?.[1]) || 0
    };
}

function unavailable(label, detail) {
    return { label, formula:detail, pending:true };
}

function checkMixedReferences(limit, counts) {
    const total = counts.image + counts.video + counts.audio;
    if (total < limit.minTotal || total > limit.maxTotal) {
        return unavailable('请核对参考素材', '全能参考合计需要 '+limit.minTotal+' 至 '+limit.maxTotal+' 份素材');
    }
    const names = {image:'图片', video:'视频', audio:'音频'};
    for (const kind of Object.keys(names)) {
        const field = kind[0].toUpperCase()+kind.slice(1)+'s';
        const min = limit['min'+field] ?? 0;
        const max = limit['max'+field] ?? 0;
        if (counts[kind] < min || counts[kind] > max) {
            const detail = max ? names[kind]+'参考需要 '+min+' 至 '+max+' 份' : '当前模型不支持参考'+names[kind];
            return unavailable('请核对参考素材', detail);
        }
    }
    const required = limit.requireAnyOfTypes || [];
    if (required.length && !required.some(kind => counts[kind] > 0)) {
        return unavailable('请核对参考素材', '至少添加一份'+required.map(kind => names[kind]).join('或')+'参考');
    }
}

function frameRatio(width, height) {
    if (!Number.isSafeInteger(width) || !Number.isSafeInteger(height) || width<=0 || height<=0) return '';
    let a=width, b=height;
    while (b) [a,b]=[b,a%b];
    return width/a+':'+height/a;
}

function framePreset(width, height, ratios) {
    const exact = frameRatio(width,height);
    if (!exact) return '';
    return ratios.find(value=>{
        const [a,b]=value.split(':').map(Number);
        const difference=Math.abs(width*b-height*a);
        return difference<=2*Math.max(a,b) && difference*100<=height*a;
    }) || exact;
}

function jimengMode(rule, input) {
    if (rule.kind==='image') return input.images ? 'i2i' : 't2i';
    if (!input.images && !input.videos && !input.audios) return 't2v';
    const multi = input.videos || input.audios || input.allReferences ||
        input.images > (rule.modes.first_last_frame?.maxImages ?? 0);
    return multi ? 'm2v' : 'first_last_frame';
}

function jimengQuote(rule, input) {
    const {resolution, seconds, count, images, videos, audios, allReferences} = input;
    const video = rule.kind==='video';
    const hasMedia = videos>0 || audios>0;
    if (!Object.keys(rule.modes).length) {
        return unavailable('待询价', '当前模型缺少模式信息，请按当前账号询价结算');
    }
    if (!video && hasMedia) {
        return unavailable('请核对参考素材','生图只支持图片参考');
    }
    if (video && count > rule.maxCount) {
        return unavailable('请核对条数', '画布每次最多生成 '+rule.maxCount+' 条视频');
    }
    if (!video && count>rule.maxCount) {
        const limit = rule.groupCount>1 ? '每组固定 '+rule.groupCount+' 张' : '当前模型每次最多 '+rule.maxCount+' 张';
        return unavailable('请核对张数',limit);
    }
    if (video && seconds && (!Number.isInteger(seconds) || seconds<rule.duration.min ||
        seconds>rule.duration.max || (seconds-rule.duration.min)%(rule.duration.step || 1)!==0)) {
        return unavailable('请核对时长','可用时长为 '+rule.duration.min+' 至 '+rule.duration.max+' 秒');
    }
    const parts = input.ratio?.match(/^(\d+)[:：](\d+)$/);
    if (parts) {
        const width = Number(parts[1]), height = Number(parts[2]);
        const preset = rule.ratios.some(ratio=>{
            const [w,h] = ratio.split(':').map(Number);
            return h*width===w*height;
        });
        if (!preset && !rule.customSize) return unavailable('请核对画幅','可选比例为 '+rule.ratios.join('、'));
        const maxRatio = rule.customSize?.max_aspect_ratio;
        if (!width || !height || (maxRatio && Math.max(width,height)>maxRatio*Math.min(width,height))) {
            return unavailable('请核对画幅','请在模型支持的画幅范围内选择');
        }
        if (!preset) return unavailable('自定义画幅待询价','自定义比例按当前账号询价结算');
    }
    const size = rule.resolutions.find(value => resolutionId(value)===resolution);
    if (!size) return unavailable('待询价','该分辨率没有匹配的即梦报价');
    if (input.pixels && !video) return unavailable('自定义尺寸待询价','自定义像素的积分以即梦询价为准');
    if (rule.referenceRequired && !images && !hasMedia) {
        if (rule.modes.m2v?.minImages === 0) return unavailable('待添加参考素材','请选择该模型支持的参考素材');
        return unavailable('待添加参考图','该模型需要图片输入');
    }
    if (video && !seconds) return unavailable('待选时长','即梦按视频时长计算积分');
    const mode = jimengMode(rule,input);
    const limit = rule.modes[mode];
    if (mode === 'm2v') {
        if (!limit) return unavailable('请核对参考素材', '该模型不支持全能参考');
        const issue = checkMixedReferences(limit, {image:images, video:videos, audio:audios});
        if (issue) return issue;
    } else if (!limit || images<limit.minImages || images>limit.maxImages) {
        return unavailable('请核对参考图','参考图数量与所选模式不符');
    }
    const frame = {mode};
    if (mode==='first_last_frame') {
        const [first,last] = input.frameRatios || [];
        frame.aspect = first ? '随首帧 '+first : '随首帧';
        if (images===2 && first && last && first!==last) {
            frame.frameHint='首帧 '+first+'，尾帧 '+last+'。请选择相同比例的两张图。';
            return {...frame,blocked:true,...unavailable('首尾帧比例不同',frame.frameHint)};
        }
        if (first && parts && first!==input.ratio && first!==frameRatio(Number(parts[1]),Number(parts[2]))) {
            const multi = rule.modes.m2v;
            const alternative = images===1 && multi && !checkMixedReferences(multi,{image:1,video:0,audio:0});
            frame.blocked = true;
            frame.fitRatio = rule.ratios.includes(first) ? first : '';
            frame.frameHint = '首帧 '+first+' 与所选 '+input.ratio+' 不符。请换用同画幅的'+(images===1?'首帧':'首尾帧')+
                (alternative?'，或切换全能参考。':'。');
        }
    }
    const unit = rule.units[mode+'/'+size.toLowerCase()];
    if (!Number.isFinite(unit) || unit <= 0) {
        return {...frame,...unavailable('待询价','该模式和分辨率缺少参考价，请按当前账号询价结算')};
    }
    const groups = video ? count : count/rule.groupCount;
    if (!Number.isInteger(groups)) return unavailable('请核对张数','该模型每组 '+rule.groupCount+' 张');
    const total = Math.ceil(round(unit * (video ? seconds : 1) * groups));
    const basis = video ? unit+' 积分/秒 × '+seconds+' 秒' :
        rule.groupCount>1 ? unit+' 积分/组，每组 '+rule.groupCount+' 张' : unit+' 积分/张 × '+count+' 张';
    const formula = basis + (groups>1 && (video || rule.groupCount>1) ? ' × '+groups+(video ? ' 条' : ' 组') : '');
    const modeLabel = {t2i:'文生图', i2i:'参考图', t2v:'文生视频', first_last_frame:images===1?'首帧':'首尾帧', m2v:'全能参考'}[mode];
    const note = [
        modeLabel+' · '+rule.asOf+' 历史参考价，按当前账号询价结算。',
        frame.frameHint,
        hasMedia ? '参考视频和音频可能另计，实际以上传后即梦报价为准。' : '',
        images > 1 ? '多张参考图按同模式的单图价格估算。' : '',
    ];
    const label = (hasMedia ? '基础预计 ' : '预计 ')+total+' 积分';
    return {...frame, label, amount:total, currency:'credits', partial:hasMedia, formula, note:note.filter(Boolean).join(' ')};
}

function stationQuote(rule, input) {
    const {seconds, count, images, videos, refSeconds, characters, layer, groupLimit} = input;
    let resolution = input.resolution;
    if (input.pixels && rule.extraImageCny) resolution='2k';
    if (rule.requiresVideo && !videos) return unavailable('待添加视频','该工具需要源视频');
    if (rule.requiresImage && !images) return unavailable('待添加参考图','该模型需要首帧或角色图');
    const tier = rule.tiers.find(t =>
        (!t.resolution || resolutionId(t.resolution)===resolution) &&
        (t.reference==null || t.reference===Boolean(videos)) &&
        (t.creativeRecast==null || t.creativeRecast===(input.recastMode==='creative_recast')) &&
        (!t.durations || t.durations.includes(seconds))
    );
    if (!tier || !Number.isFinite(tier.price) || tier.price <= 0 || !['秒','次','张','字符'].includes(rule.unit)) {
        return unavailable('待询价','当前参数缺少对应的计费档位');
    }
    const price = tier.price;
    const unit = dollars(price);
    const text = [];
    let quantity = 1;
    let partial = false;
    let variable = false;
    if (rule.referenceOnly) {
        if (!videos || !refSeconds) return unavailable('待核价', rule.notes);
        quantity = refSeconds;
        text.push('仅参考视频 '+unit+'/秒 × '+quantity+' 秒');
        partial = true;
    } else if (rule.unit==='字符') {
        if (!characters) return unavailable(unit+'/'+rule.block+'字','输入配音文本后，按每 '+rule.block+' 字符向上取整');
        quantity = Math.ceil(characters/rule.block);
        text.push(characters+' 字符 ÷ '+rule.block+'，向上取整 '+quantity+' 档 × '+unit);
    } else if (rule.unit==='秒') {
        let duration = rule.sourceSeconds ? refSeconds : seconds;
        if (rule.actualOutput) {
            duration = input.voiceSeconds || refSeconds;
            if (!duration && characters && input.chineseSpeech) {
                duration = Math.ceil(characters / 5);
                text.push('按中文约 5 字/秒估时');
            }
        }
        if (!duration) {
            const tip = rule.actualOutput ? '按成品时长结算，点此输入预估秒数' :
                rule.sourceSeconds ? '等待源视频时长' : '请选择视频时长';
            return unavailable(unit+'/秒',tip);
        }
        if (rule.ceilSeconds) duration = Math.ceil(duration);
        if (rule.roundSeconds) duration = Math.round(duration);
        quantity = Math.max(duration, rule.minSeconds || 0);
        text.push(unit+'/秒 × '+quantity+' 秒');
    } else if (rule.unit==='张') {
        if (layer && rule.chargeByLayer) {
            return unavailable(unit+'/层','按实际交付图层计价，图层数生成后确定');
        }
        quantity = count;
        if (groupLimit > 1) {
            quantity *= groupLimit;
            variable = true;
        }
        text.push(unit+'/张 × '+quantity+' 张');
    } else {
        text.push(unit+'/次');
    }
    let amount = price*quantity;
    if (videos && rule.videoMultiplier) {
        amount *= rule.videoMultiplier;
        text[0] += ' × '+rule.videoMultiplier+'（含参考视频）';
    }
    const combine = rule.combineVideo || tier.combineVideo;
    if (videos && (combine || rule.videoPerSecond || tier.videoPerSecond)) {
        const perSecond = combine ? price : rule.videoPerSecond || tier.videoPerSecond;
        if (refSeconds>0) {
            const charged = rule.roundReference ? Math.round(refSeconds) : refSeconds;
            amount += perSecond*charged;
            text.push('参考视频 '+dollars(perSecond)+'/秒 × '+charged+' 秒');
        } else {
            partial = true;
            text.push('参考视频另计 '+dollars(perSecond)+'/秒，时长待确认');
        }
    }
    const extra = Math.max(0, images-(rule.freeImages || 0));
    if (extra && rule.extraImage) {
        amount += extra*rule.extraImage;
        text.push('参考图 '+extra+' 张 × '+dollars(rule.extraImage));
    }
    // BeefTV submits one image request per selected output for these routes.
    const cny = round(extra*(rule.extraImageCny || 0)*count);
    if (cny>0) {
        const requests = count>1 ? ' × '+count+' 次' : '';
        text.push('参考图 '+extra+' 张 × ¥'+rule.extraImageCny+requests);
    }
    let formula = text.join(rule.actualOutput ? '，' : ' + ');
    if (tier.creativeRecast != null) {
        formula = (tier.creativeRecast ? '创意改写 · ' : '物体替换或动作迁移 · ')+formula;
    }
    const perTaskImage = rule.kind==='image' && rule.unit==='次';
    if ((rule.kind==='video' || perTaskImage) && count>1) {
        amount *= count;
        formula = (text.length>1 ? '('+formula+')' : formula)+' × '+count+(perTaskImage ? ' 次' : ' 条');
    }
    const label = (partial ? '已知 ' : variable ? '预估上限 ' : '预计 ')+dollars(amount)+(cny ? ' + ¥'+cny : '')+(partial ? ' 起' : '');
    let needsReview = Boolean(rule.uncertain);
    if (needsReview && !rule.alwaysReview) {
        if (rule.extraImage) needsReview = extra>0 || Boolean(videos && rule.videoPerSecond);
        else if (combine || rule.reviewReference) needsReview = videos>0 && (!rule.reviewResolution || rule.reviewResolution===resolution);
        else if (rule.kind==='image') needsReview = count>1;
    }
    return {label, amount:round(amount), cny, currency:'USD', formula, partial, needsReview, note:rule.notes};
}

export function estimate(rule, input = {}) {
    if (!rule) return unavailable('待询价','请选择已配置的模型');
    const {kind}=rule;
    const count = Number(input.count ?? rule.groupCount ?? 1);
    if (!Number.isSafeInteger(count) || count < 1) {
        return unavailable('请核对数量','生成数量需要正整数');
    }
    for (const value of [input.images, input.videos, input.audios]) {
        if (value != null && (!Number.isSafeInteger(value) || value < 0)) {
            return unavailable('请核对参考素材','参考素材数量无效');
        }
    }
    const seconds = input.automatic ? undefined : (input.seconds ?? rule.duration?.default);
    const resolution = resolutionId(input.resolution || rule.defaultResolution);
    const selection = {refSeconds:0,...input,images:input.images ?? 0,videos:input.videos ?? 0,audios:input.audios ?? 0,
                       count,resolution,seconds:seconds>0 ? Number(seconds) : undefined};
    const result = rule.supplier==='即梦' ? jimengQuote(rule,selection) : stationQuote(rule,selection);
    if (result.amount != null && (!Number.isFinite(result.amount) || result.amount <= 0)) {
        return unavailable('待询价','当前参数缺少有效报价');
    }
    const context = [
        resolution.toUpperCase(), kind==='audio' ? '' : result.aspect || input.pixels || input.ratio,
        kind==='video' && seconds>0 ? seconds+'秒' : '',
        kind==='image' ? count+(rule.unit==='次' ? '次' : '张') : kind==='video' ? count+'条' : '',
        input.images ? input.images+'张参考图' : '',
        input.videos ? input.videos+'段参考视频' : '',
        input.audios ? input.audios+'段参考音频' : ''
    ].filter(Boolean).join(' · ');
    return {...result,context};
}
