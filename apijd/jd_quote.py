"""Export the offline APIJD menu tariffs as JSON-compatible data.

Prices use the menu's $ unit. Fields ending in Cny are separate yuan amounts.
An empty resolution or null reference accepts any value for that dimension.
Reference means a video, including for Seed Audio. Character prices are per
block, rounded up. Only bill extra images beyond freeImages, once per request.
"""

import re
from decimal import Decimal
import audio_providers
import rates
import video_caps
from apijd_config import current


_reference_fees = {'seedream-5.0-pro-官转', 'seedream-5.5-官转'}
_meter_notes = {
    'S-2.0-933-线路四': '说明与菜单标价的币种待核实。',
    'gemini-3.1-flash-lite-image': '说明写按次，公式按张。多张费用待核实，按张估算。',
    'MiniMax-H3-LH': '第 6 张起参考图片的结算币种待核实。',
    'minimax_h3': '第 6 张起参考图片的结算币种待核实。',
    'gemini-omni-1.1-flash': '参考视频结算币种待核实。',
    'gemini-omni-1.2-flash': '参考视频结算币种待核实。',
}


def _tier_conditions(name, names, video):
    if name in {'含参考视频', '无参考视频'}:
        return [{'resolution': '', 'reference': name == '含参考视频'}]
    if name in {'2-15秒', '20/30秒'}:
        allowed = video['duration']['values']
        durations = [s for s in allowed if s <= 15] if name == '2-15秒' else [20, 30]
        return [{'resolution': '', 'reference': None, 'durations': durations}]

    if name in {'base', 'image'}:
        return [{'resolution': '', 'reference': None}]
    if name == '普通':
        return [{'resolution': size, 'reference': None} for size in ('1k', '2k')]
    if name == 'v9_4k':
        return [{'resolution': '4k', 'reference': None, 'version': '9'}]

    if name.endswith(('-创意改写', '-物体替换或动作迁移')):
        size, mode = name.split('-', 1)
        return [{'resolution': size, 'reference': None, 'creativeRecast': mode == '创意改写'}]
    size = name.removesuffix('-reference').removesuffix('-ref')
    if not re.fullmatch(r'\d+[pk]?', size):
        raise ValueError(f'无法识别计费档位 {name}')
    reference = None
    if size + '-reference' in names or size + '-ref' in names:
        reference = name.endswith(('-reference', '-ref'))
    return [{'resolution': size, 'reference': reference}]


def _modifiers(expression, rows, multiplier):
    # Read the same linear terms as the menu, without parsing its display text.
    expr = re.sub(r'\s+', '', expression).replace(rates._combined, 'u("combined_seconds")')
    terms = {name: rates._terms(body, multiplier) for name, body in rates._tier.findall(expr)}
    modifiers = {}
    for name, _, _, _ in rows:
        amounts = terms[name]
        extras = {}
        if set(amounts) == {'input_video_seconds'}:
            extras['referenceOnly'] = True
        elif 'input_video_seconds' in amounts:
            extras['videoPerSecond'] = float(amounts['input_video_seconds'])
        if 'extra_input_images' in amounts:
            extras.update(extraImage=float(amounts['extra_input_images']), freeImages=5)
        if 'combined_seconds' in amounts:
            extras['combineVideo'] = True
        modifiers[name] = extras
    return modifiers


def _rate(model, kind, route):
    item = current().tariffs[model]
    group = item['enable_groups'][0]
    multiplier = Decimal(str(current().ratios[group]))
    variants = {v['plugin_key']: v for v in item.get('billing_plugin_variants', [])}
    expression = variants.get(route, item)['billing_expr']
    rows = rates._prices(item, expression, multiplier)
    if not rows or len({row[2] for row in rows}) != 1:
        raise ValueError(f'{model} 的公开费率无法确认')

    modifiers = _modifiers(expression, rows, multiplier)
    common = modifiers[rows[0][0]]
    uniform = all(value == common for value in modifiers.values())
    result = dict(common) if uniform else {}
    video = video_caps.profile(model)['capabilityConfig']['video'] if kind == 'video' else {}
    unit = rows[0][2]
    if unit in {'500字', '千字'}:
        result['block'] = 500 if unit == '500字' else 1000
        unit = '字符'
    tiers = []
    names = {row[0].lower() for row in rows}
    for name, price, _, _ in rows:
        for condition in _tier_conditions(name.lower(), names, video):
            if not uniform:
                condition.update(modifiers[name])
            tiers.append({**condition, 'price': float(price)})
            if condition['resolution'] == '2k' and model.startswith('seedream-'):
                tiers.append({**tiers[-1], 'resolution': '1.5k'})
    result.update(unit=unit, tiers=tiers)

    if any(tier['resolution'] for tier in tiers):
        default = video.get('defaultResolution', '2k' if model == 'seedream-5.5-3K-官转' else '1k')
        result['defaultResolution'] = default.lower()
    tiers.sort(key=lambda t: (t['resolution'] != result.get('defaultResolution', ''), t['price']))

    notes = rates._notes.get(model, '')
    if result.get('combineVideo'):
        if not video['references']['maxVideos']:
            del result['combineVideo']
        elif '参考视频不收费' in item.get('description', ''):
            result['uncertain'] = True
            notes += '说明称参考视频免费，公式合并计算参考和输出时长。带参考视频的费用按公式估算，待核实。'
    if model in _meter_notes:
        result['uncertain'] = True
        notes += _meter_notes[model]
    if '待核实' in notes:
        result['uncertain'] = True
    if model in ('S-2.6-按秒-线路四', 'happywan-线路八', 'S-2.6-flash-官转'):
        result['reviewReference'] = True
    if model == 'S-2.6-flash-官转':
        result['reviewResolution'] = '720p'
    if model.startswith('relayvsr-图片超分-'):
        result['alwaysReview'] = True
    if model.startswith('video-recast-'):
        result.update(sourceSeconds=True, roundSeconds=True)
    if model == 'pixverse-v7-线路七':
        result['roundReference'] = True
    if re.sub(r'\s+', '', expression).endswith('*(u("input_video_seconds")>0?2:1)'):
        result['videoMultiplier'] = 2
    if model == 'relayvsr-高质量超分':
        result.update(sourceSeconds=True, ceilSeconds=True, minSeconds=3)
    if model == 'minimax-h3-30s':
        notes += '2–15 秒与 20、30 秒分档，按条计费。'
    if model in _reference_fees:
        text = item.get('description', '')
        fee = re.search(r'(第\s*2\s*张起\s*(?:每张)?|每张)\s*(\d+(?:\.\d+)?)\s*元', text)
        if fee:
            result['freeImages'] = int(fee[1].startswith('第'))
            result['extraImageCny'] = float(fee[2])
        else:
            result.update(uncertain=True, alwaysReview=True)
            notes += '参考图附加费用待核实。'
    if model in _reference_fees or model == 'nano-banana-3':
        result['chargeByLayer'] = True
    if model.startswith('mj-'):
        fee = re.search(r'(\d+(?:\.\d+)?)\s*元/次', item.get('description', ''))
        if fee:
            result['actionCny'] = float(fee[1])
        notes += '每次含 4 张单图及可选的四宫格封面。放大、变体等后续操作另计。'

    if route:
        result['route'] = route
    if route in variants:
        regular = rates._prices(item, item['billing_expr'], multiplier)
        result['regularPrice'] = float(regular[0][1])
        notes += f'当前走 {variants[route]["plugin_name"]}，常规线路为 ${regular[0][1]:g}/次。每次按一个任务计费。'
    if model == audio_providers.SEED:
        result['actualOutput'] = True
        notes += '预估时长仅供参考，只有视频参考会切换单价。'
    if notes:
        result['notes'] = notes
    return result


def export_rates(authorized=None) -> dict:
    """Return one fresh rate per menu model. Only consult local public data."""
    ids = current().ids
    routes = {
        model: provider['create']['path'].strip('/').split('/')[0]
        for provider in audio_providers.providers()
        for model in provider['parameters'][0]['values']
    }
    return {
        model: _rate(model, kind, routes[model] if kind == 'audio' else None)
        for kind, models in ids.items()
        for model in models
        if authorized is None or model in authorized.get(kind, ())
    }
