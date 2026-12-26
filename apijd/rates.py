"""Build BeefTV menu prices from APIJD's public media tariff snapshot."""

import re
from decimal import Decimal
from apijd_config import current


_unknown = dict(label='待询价', unit='待询价', sort=1e9, details='待询价。站方尚无可核实的公开单价。')

# These formulas include tiers not offered by the corresponding route.
_available = {
    'S-2.5-满血-线路八': {'480p'},
    'grok-imagine-video': {'480p', '720p'},
}
_notes = {
    'seedream-5.0-pro-官转': '拆层时按层计费，参考图可能另计。',
    'seedream-5.5-官转': '拆层时按层计费，参考图可能另计。',
    'nano-banana-3': '拆分图层时按交付层数计费。',
    'Midjourney全系列-X': '普通生成每次 4 张，V9 4K 或放大每次 1 张。',
    'Midjourney-全系列': '普通生成每次 4 张，放大每次 1 张。',
    'grok-imagine-video-1.5': '多图参考最高 720P。',
    'minimax_h3': '2K 和 4K 需要参考素材。',
    'relayvsr-高质量超分': '按源视频时长向上取整，最低计 3 秒。',
    'kling-4.5-preview': '480P 为样片，默认 1080P 正片。',
    'seed-audio-1.5': '按实际输出时长计费。',
    'S-2.6-官转': '带参考视频时，720P 合并计算输出和参考视频时长，1080P 和 4K 按输出时长计费。',
    'S-2.6-flash-官转': '带参考视频时，480P 合并计算输出和参考视频时长，720P 和 1080P 的公式仅计算输出时长。720P 说明另写参考时长加收，待核实。',
    'S-2.6-按秒-线路四': '带参考视频时说明写加收，公式仅按输出时长计算，待核实。',
    'happywan-线路八': '说明写带参考视频双倍计价，公式缺少倍率，带参考时费用待核实。',
    'pixverse-v7-线路七': '参考视频总时长四舍五入取整。',
    'pixverse-v7-线路十': '有参考视频时整条费用翻倍。',
    'video-recast-lite-线路七': '按原片实际秒数四舍五入计算。',
    'video-recast-线路七': '按原片实际秒数四舍五入计算，创意改写与物体替换、动作迁移费率不同。',
}
for _id in ('kling-v4.5-preview', 'kling-v4.5-preview-line-t'):
    _notes[_id] = '说明写按条，公式按秒计费，实际费用待核实。'
for _id in ('muse-video-2-稳定', 'muse-video-2.0-线路七'):
    _notes[_id] = '公式仅计参考视频时长，说明写参考视频免费。所列为公式中的参考视频费率，成片费用待核实。'
for _size in ('2K', '4K', '8K'):
    _notes['relayvsr-图片超分-' + _size] = '站内采用 $ 标价，结算币种待核实。'

# Only recognize the linear terms used by this catalog. Never execute a server expression.
_tier = re.compile(r'tier\("([^"]+)",((?:[^()]|\([^()]*\))*)\)')
_term = re.compile(r'u\("(\w+)"\)\*(\d+(?:\.\d+)?)')
_combined = '(u("seconds")+u("input_video_seconds"))'


def _terms(body, multiplier):
    fixed = re.fullmatch(r'fixed\((\d+(?:\.\d+)?)\)', body)
    if fixed:
        return {'requests': Decimal(fixed[1]) * multiplier}

    amounts = {}
    for part in body.split('+'):
        match = _term.fullmatch(part)
        if not match or match[1] in amounts:
            return {}
        amounts[match[1]] = Decimal(match[2]) * multiplier
    return {key: amount for key, amount in amounts.items() if amount > 0}


def _prices(item, expression, multiplier):
    model = item['model_name']
    expr = re.sub(r'\s+', '', expression).replace(_combined, 'u("combined_seconds")')
    tiers = _tier.findall(expr)
    if len(tiers) != expr.count('tier('):
        return []

    rows = []
    for name, body in tiers:
        if model in _available and name.lower() not in _available[model]:
            continue
        amounts = _terms(body, multiplier)
        extras = []
        if 'extra_input_images' in amounts:
            extras.append(f'第 6 张参考图起每张加收 ${amounts.pop("extra_input_images"):g}。')
        if 'input_video_seconds' in amounts and len(amounts)>1:
            extras.append(f'参考视频加收 ${amounts.pop("input_video_seconds"):g}/秒。')
        if len(amounts) != 1:
            return []

        key, value = next(iter(amounts.items()))
        if value <= 0:
            return []
        if key == 'character_blocks':
            block = re.search(r'(500|1000)字符/次', item.get('description', ''))
            if not block:
                return []
            unit = '千字' if block[1] == '1000' else '500字'
            extras.append(f'按每 {block[1]} 个输入字符一档向上取整。')
        elif key == 'requests':
            unit = '张' if '*image_count' in expr else '次'
        elif key in {'seconds', 'combined_seconds', 'input_video_seconds'}:
            unit = '秒'
            if key == 'combined_seconds' and '不支持参考视频' not in item.get('description', ''):
                extras.append('按计费公式，输出和参考视频时长合并计费。')
        else:
            return []
        rows.append((name, value, unit, tuple(extras)))
    return rows


def _tier_name(model, name):
    if name in {'base', 'image'}:
        return ''
    if name == '2k' and model.startswith('seedream-'):
        return '1.5K/2K'
    if name == 'v9_4k':
        return 'V9 4K'
    if name == '768':
        return '768P'
    if name.endswith(('-reference','-ref')):
        return name.split('-')[0].upper() + ' 带参考视频'
    return name.upper() if name[0].isdigit() else name


def rate(model_id) -> dict:
    """Return a fresh menu label, tariff explanation, numeric sort key and billing unit."""
    item = current().tariffs.get(model_id)
    if not item or item.get('billing_mode') != 'tiered_expr':
        return _unknown.copy()
    group = item['enable_groups'][0]
    multiplier = Decimal(str(current().ratios[group]))
    rows = _prices(item, item.get('billing_expr', ''), multiplier)
    if not rows:
        return _unknown.copy()
    if model_id == 'video-recast-线路七':
        # BeefTV's connector sends object_swap. Creative recast has a separate tariff.
        rows = [row for row in rows if row[0].endswith('-物体替换或动作迁移')]
        if not rows:
            return _unknown.copy()

    # Suno lists a separate Prompt Hubs price. Do not promise the lower provider rate.
    for variant in item.get('billing_plugin_variants', []):
        alt = _prices(item, variant.get('billing_expr', ''), multiplier)
        if alt and alt != rows and len(rows) == len(alt) == 1:
            rows = [('常规', *rows[0][1:]), (variant['plugin_name'], *alt[0][1:])]

    rows.sort(key=lambda row: row[1])
    _, low, unit, extras = rows[0]
    if any(row[2] != unit for row in rows):
        return _unknown.copy()
    if any(row[3] != extras for row in rows):
        if model_id not in ('S-2.6-官转','S-2.6-flash-官转'):
            return _unknown.copy()
        extras = ()
    high = rows[-1][1]
    span = f'{low:g}' if low == high else f'{low:g}–{high:g}'
    label = f'${span}/{unit}'
    if model_id in ('muse-video-2-稳定','muse-video-2.0-线路七'):
        label = '待核价'
    prices = []
    for name, value, _, _ in rows:
        title = _tier_name(model_id, name)
        prices.append(f'{title} ${value:g}/{unit}'.strip())

    note = _notes.get(model_id, '')
    if model_id.startswith('mj-'):
        note = '每次 4 张单图，含四宫格时共 5 张。放大、变体等操作按站方说明另计。'
    if any('加收' in extra or '合并计费' in extra for extra in extras) or '参考图' in note or '翻倍' in note or '合并计算' in note:
        label += '+'
    if '待核实' in note and label != '待核价':
        label += '※'
    details = '，'.join(prices) + '。' + ''.join(extras) + note
    return dict(label=label, details=details, sort=float(low), unit=unit)
