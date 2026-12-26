"""Fetch authorized APIJD model IDs and compile local BeefTV profiles on demand."""

from decimal import InvalidOperation
import math

import httpx

import apijd_config as config
import jd_quote
import menu
import rates
from supported import BASIC_IMAGES, SUPPORTED, fallback


def _get(client, url, credential=None):
    headers = {'Authorization': 'Bearer ' + credential} if credential else {}
    try:
        response = client.get(url, headers=headers)
        if response.status_code != 200:
            raise RuntimeError(f'APIJD 读取 {url} 失败，HTTP {response.status_code}')
        result = response.json()
    except (ValueError, httpx.HTTPError) as exc:
        # Never log authorization headers or the upstream response body.
        raise RuntimeError(f'APIJD 无法读取 {url}，请检查连接和密钥') from None
    if not isinstance(result, dict) or result.get('success') is False or result.get('error'):
        raise RuntimeError(f'APIJD 返回异常，无法读取 {url}')
    return result


def _rows(payload, field):
    rows = payload.get(field)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise RuntimeError('APIJD 的模型目录格式已变化，请检查接口版本')
    return rows


def _fetch(keys):
    ids = {kind: [] for kind in config.GROUPS}
    with httpx.Client(follow_redirects=False, timeout=30) as client:
        for kind, credential in keys.items():
            host = config.IMAGES if kind == 'image' else config.MAIN
            payload = _get(client, host + '/v1/models', credential)
            models = [item.get('id') for item in _rows(payload, 'data')]
            if any(not isinstance(m, str) or not m.strip() or len(m) > 256 for m in models):
                raise RuntimeError('APIJD 返回了无效的模型名称')
            ids[kind] = sorted(set(models))
        prices = _get(client, config.MAIN + '/api/pricing')
        public = _get(client, config.MAIN + '/api/model-catalog')
    definitions = {row['id']: row for row in _rows(public, 'models') if row.get('id')}
    prices_by_name = {row['model_name']: row for row in _rows(prices, 'data') if row.get('model_name')}
    ratios = prices.get('group_ratio')
    if not isinstance(ratios, dict):
        raise RuntimeError('缺少 APIJD 的分组计价倍率')
    return ids, definitions, prices_by_name, ratios


def _definition(kind, model, row):
    if row is None:
        return fallback(model)
    if row.get('modality') != kind:
        raise ValueError('模型类型不匹配')
    if kind == 'audio':
        # These routes have explicit provider definitions and do not use model options.
        return None
    endpoint = row.get('endpoint', {})
    expected = '/v1/videos' if kind == 'video' else '/v1/images/generations'
    if endpoint.get('path', expected) != expected or endpoint.get('method', 'POST') != 'POST':
        raise ValueError('模型接口已变更')
    fields = row.get('parameters')
    if not isinstance(fields, list) or not fields:
        raise ValueError('未提供参数')
    keep = {'name', 'min', 'max', 'step', 'default', 'options', 'fixed', 'max_length',
            'min_items', 'max_items', 'aggregate_constraint', 'min_item_duration_seconds'}
    return {
        'modality': kind,
        'description': row.get('description') or '',
        'parameters': [{k: v for k, v in field.items() if k in keep} for field in fields],
        'image_edit_endpoint': bool(row.get('image_edit_endpoint')),
        'input': row.get('input') or {},
    }


def _tariff(row, group):
    if group not in row.get('enable_groups', ()) or row.get('billing_mode') != 'tiered_expr':
        raise ValueError('缺少媒体分组的有效计价公式')
    tariff = {
        'model_name': row['model_name'],
        'description': row.get('description') or '',
        'enable_groups': [group],
        'billing_mode': row['billing_mode'],
        'billing_expr': row['billing_expr'],
    }
    variants = row.get('billing_plugin_variants')
    if variants:
        tariff['billing_plugin_variants'] = [
            {field: variant[field] for field in ('plugin_key', 'plugin_name', 'billing_expr')}
            for variant in variants
        ]
    return tariff


def _select(ids, definitions, prices_by_name, ratios):
    catalog = config.Catalog({kind: [] for kind in config.GROUPS}, {}, {}, {})
    skipped = []
    with config.preview(catalog):
        for kind, models in ids.items():
            group = config.GROUPS[kind]
            for model in models:
                if model not in SUPPORTED[kind]:
                    skipped.append(model)
                    continue
                try:
                    ratio = float(ratios[group])
                    if not math.isfinite(ratio) or ratio <= 0:
                        raise ValueError('无有效计价倍率')
                    tariff = _tariff(prices_by_name[model], group)
                    definition = _definition(kind, model, definitions.get(model))
                    if kind == 'image' and not definition and model not in BASIC_IMAGES:
                        raise ValueError('缺少图片参数')
                    if definition:
                        catalog.models[model] = definition
                    catalog.ratios[group] = ratios[group]
                    catalog.tariffs[model] = tariff
                    catalog.ids[kind].append(model)
                    cost = rates.rate(model)
                    if cost['unit'] == '待询价' or not math.isfinite(cost['sort']):
                        raise ValueError('无法解析价格')
                    menu.group_of(kind, model)
                    menu.model_profile(model, kind)
                    jd_quote.export_rates({kind: [model]})
                except (AttributeError, IndexError, InvalidOperation, KeyError, TypeError, ValueError, OverflowError):
                    # A changed route must not invalidate unrelated, still supported models.
                    skipped.append(model)
                    catalog.models.pop(model, None)
                    catalog.tariffs.pop(model, None)
                    if model in catalog.ids[kind]:
                        catalog.ids[kind].remove(model)
    return catalog, skipped


def _rates(channels):
    result = jd_quote.export_rates()
    for channel in channels:
        for profile in channel['modelProfiles']:
            model, kind = profile['model'], profile['capability']
            spec = profile['capabilityConfig'][kind]
            rule = result[model]
            if kind == 'video':
                rule.update(defaultResolution=spec['defaultResolution'], duration=spec['duration'],
                            resolutions=spec['resolutions'], requiresVideo=model in menu.TOOLS,
                            requiresImage=bool(spec['references']['minImages']))
            elif kind == 'image':
                quality = spec['quality']
                rule.update(requiresImage=channel['id'] == 'apijd-upscale',
                            resolutions=quality['values'] if quality['supported'] else [],
                            defaultResolution=quality['default'] if quality['supported'] else '',
                            maxCount=spec['maxOutputs'])
            rule.update(kind=kind, channel=channel['id'], name=profile['displayName'].split(' ', 1)[1],
                        menu=profile['displayName'], supplier='APIJD')
    return result


def sync(keys: dict, tokens: dict) -> dict:
    """Use only the supplied image, video and/or audio keys. Store no secrets.

    Token keys are channel suffixes (e.g. 'product', 'voice'). The caller protects
    both key dictionaries with DPAPI and restarts the adapter after provisioning.
    """
    if not keys or set(keys) - config.GROUPS.keys():
        raise ValueError('请至少提供一种图片、视频或音频密钥')
    if not all(isinstance(key, str) and key.isascii() and key.isprintable() and key.strip() for key in keys.values()):
        raise ValueError('密钥格式不正确')
    catalog, skipped = _select(*_fetch(keys))
    with config.preview(catalog):
        channels = menu.channels()
        groups = {}
        for channel in channels:
            group = channel['id'].removeprefix('apijd-')
            if not tokens.get(group):
                raise ValueError(f'缺少 {group} 的本机渠道授权')
            profiles = channel['modelProfiles']
            groups[group] = {
                'kind': profiles[0]['capability'],
                'models': {p['model']: {'name': p['displayName'], 'description': p['description']}
                           for p in profiles},
            }
        result = {'channels': channels, 'manifest': menu.manifest(), 'rates': _rates(channels), 'skipped': skipped}
    if groups:
        config.publish(catalog, groups)
    return result
