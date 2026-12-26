"""APIJD Midjourney image jobs. Only fixed API paths go through the authenticated caller."""

import ipaddress
import re
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import HTTPException


FIXED = frozenset({'mj-v6.1', 'mj-v7', 'mj-v8.1', 'mj-v8.2', 'mj-niji7', 'mj-niji8'})
HD = frozenset({'mj-v8.1', 'mj-v8.2', 'mj-niji8'})
SERIES = 'Midjourney-全系列'
SERIES_X = 'Midjourney全系列-X'
MODELS = FIXED | {SERIES, SERIES_X}
RATIOS = {'auto', '1:1', '3:2', '2:3', '4:3', '3:4', '5:4', '4:5', '16:9', '9:16', '21:9'}
TASK_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
IMAGE_DATA = re.compile(r'data:image/(?:png|jpe?g|webp|gif|avif);base64,(?=[A-Za-z0-9+/])', re.I)
MAIN = 'https://ai.njdcn.com'
IMAGE_HOST = 'https://ima.njdcn.com'

# A cache miss after restart only costs a fresh task status GET. No images or credentials are cached.
_awaiting_artifacts = {}


def _https_url(value, origin=None):
    """Return a media link only. Even an absolute same-site link never goes through call()."""
    if not isinstance(value, str) or not value or len(value) > 8192:
        return None
    if origin and value.startswith('/v1/'):
        value = origin + value
    if '\\' in value or any(ord(c) <= 32 or ord(c) == 127 for c in value):
        return None
    try:
        url = urlsplit(value)
        host = (url.hostname or '').rstrip('.')
        if url.scheme != 'https' or url.username is not None or url.port not in (None, 443):
            return None
        if not host or host == 'localhost' or host.endswith(('.localhost', '.local')):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            if not re.fullmatch(r'[a-z0-9.-]+\.[a-z][a-z0-9-]*', host):
                return None
    except ValueError:
        return None
    return value


def _request(body):
    model = body.get('model')
    prompt = body.get('prompt')
    if not isinstance(model, str) or model not in MODELS:
        raise HTTPException(400, '无法识别的 MJ 模型')
    if body.get('n', 1) != 1 or isinstance(body.get('n'), bool):
        raise HTTPException(400, 'MJ 按次生成多张图片，每次只能提交 1 个任务')
    if not isinstance(prompt, str) or not prompt.strip():
        raise HTTPException(400, '请填写 MJ 提示词')
    if model in FIXED and len(prompt.strip()) > 1023:
        raise HTTPException(400, '固定版 MJ 提示词最多 1023 个字符')

    size = body.get('size') or 'auto'
    if not isinstance(size, str) or (size not in RATIOS and not (model in FIXED and size == '9:21')):
        raise HTTPException(400, '当前 MJ 模型不支持这个画幅比例')
    params = {'model': model, 'prompt': prompt.strip(), 'n': 1, 'size': size}
    images = body.get('images', [])
    if not isinstance(images, list) or len(images) > 5:
        raise HTTPException(400, 'MJ 最多支持 5 张参考图')
    for image in images:
        if not isinstance(image, str) or not (IMAGE_DATA.match(image) or _https_url(image)):
            raise HTTPException(400, '参考图需要图片数据或公开 HTTPS 地址')
    if len(images) == 1:
        params['image'] = images[0]
    elif images:
        params['images'] = images

    resolution = str(body.get('resolution') or 'auto').strip().lower()
    if resolution not in {'auto', 'native', '原生', '1k', '2k', '4k'}:
        raise HTTPException(400, '无法识别的 MJ 分辨率')
    if model == SERIES_X:
        params.update(version='9' if resolution == '4k' else '8.2', response_format='url')
        if resolution in {'1k', '2k', '4k'}:
            params['resolution'] = resolution
        return '/v1/images/generations', params
    if resolution == '4k' or (resolution == '2k' and model not in HD):
        raise HTTPException(400, '所选 MJ 模型不支持这个分辨率')
    if model in HD and resolution in {'1k', '2k'}:
        params['hd'] = resolution == '2k'
    if model in FIXED:
        return '/v1/tasks/apijd-mj', params
    return '/v1/midjourney/generations', params


def _payload(response):
    data = response.get('data')
    if isinstance(data, dict):
        return {**response, **data}
    # Direct image records sometimes carry an image ID distinct from the task ID.
    if (isinstance(data, list) and data and isinstance(data[0], dict)
            and any(k in data[0] for k in ('task_id', 'taskId', 'job_id', 'jobId', 'status', 'artifacts'))):
        return {**data[0], **response}
    return response


def _task_id(payload):
    for key in ('task_id', 'taskId', 'job_id', 'jobId', 'id'):
        value = payload.get(key)
        if isinstance(value, str) and TASK_ID.fullmatch(value):
            return value
    return None


def _state(payload):
    state = str(payload.get('status') or payload.get('state') or '').lower().replace('-', '_')
    if payload.get('success') is False or payload.get('error') or state in {
        'failure', 'failed', 'error', 'canceled', 'cancelled', 'timeout', 'expired', 'rejected',
    }:
        return 'failed'
    if state in {'completed', 'complete', 'success', 'succeeded', 'done', 'finished'}:
        return 'completed'
    if state in {'queued', 'pending', 'submitted', 'created', 'not_start', 'in_queue'}:
        return 'queued'
    return 'processing' if state else None


def _failed(job, reason):
    # Upstream errors can contain request headers or signed URLs. Expose only our own summary.
    return {'id': job, 'status': 'failed', 'error': {'message': f'{reason}（任务 ID {job}）'}}


def _image(item, origin):
    if isinstance(item, str):
        item = {'url': item}
    if not isinstance(item, dict):
        return None
    for field in ('url', 'image_url', 'imageUrl', 'r2_url', 'content_url', 'download_url'):
        value = item.get(field)
        if not isinstance(value, str):
            continue
        if IMAGE_DATA.match(value):
            return {'b64_json': value.partition(',')[2]}
        url = _https_url(value, origin)
        if url:
            return {'url': url}
    raw = item.get('b64_json')
    if isinstance(raw, str) and raw:
        return {'b64_json': raw}
    return None


def _series_images(payload, origin):
    # Only traverse output fields, never the request's own reference inputs.
    result = payload.get('result')
    if isinstance(result, dict):
        payload = {**payload, **result}
    for key in ('image_urls', 'imageUrls', 'outputs', 'images', 'result', 'data'):
        values = payload.get(key)
        if isinstance(values, list) and values:
            images = [_image(item, origin) for item in values]
            if any(images):
                return images
    item = _image(payload, origin) or _image(payload.get('grid_image_url') or payload.get('gridImageUrl'), origin)
    return [item] if item else []


def _series_response(payload, job, origin):
    state = _state(payload)
    if state == 'failed':
        return _failed(job, 'MJ 生成失败，请查看站方任务日志')
    if state in ('queued', 'processing'):
        return {'id': job, 'status': state}
    images = _series_images(payload, origin)
    if images and all(images):
        return {'id': job, 'status': 'completed', 'data': images}
    if images or state == 'completed':
        return _failed(job, 'MJ 已完成，部分图片链接无效，请用任务号找回')
    return {'id': job, 'status': 'queued'}


async def create(call, body: dict) -> dict:
    path, params = _request(body)
    fixed = params['model'] in FIXED
    prefix = 'mjf-' if fixed else 'mjs-'
    try:
        response = await call('POST', path, params)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        task = _task_id(_payload(detail))
        job = prefix + task if task else 'mjerr-' + uuid4().hex
        return _failed(job, f'MJ 提交未获确认，HTTP {exc.status_code}，请先查看站方记录，勿重复提交')

    payload = _payload(response)
    task = _task_id(payload)
    job = prefix + task if task else 'mjdone-' + uuid4().hex
    if _state(payload) == 'failed':
        return _failed(job, 'MJ 提交失败，请查看站方任务日志')
    if not fixed:
        origin = IMAGE_HOST if params['model'] == SERIES_X else MAIN
        result = _series_response(payload, job, origin)
        if task or result['status'] in ('completed', 'failed'):
            return result
    if not task:
        return _failed(job, '未收到站方 MJ 任务号，请先查看任务记录，勿重复提交')
    _awaiting_artifacts.pop(job, None)
    return {'id': job, 'status': 'queued'}


async def _artifacts(call, job, task):
    payload = _payload(await call('GET', f'/v1/tasks/{task}/artifacts'))
    if _task_id(payload) not in (None, task):
        return _failed(job, 'MJ 图片清单的任务号不匹配')
    state = _state(payload)
    if state == 'failed':
        return _failed(job, 'MJ 图片转存失败，请核对站方记录')
    items = payload.get('artifacts')
    if not items or state in ('queued', 'processing'):
        return {'id': job, 'status': 'processing'}
    if not isinstance(items, list) or len(items) > 5:
        return _failed(job, 'MJ 图片清单格式异常')
    images = []
    for item in items:
        if not isinstance(item, dict) or item.get('type', 'image') != 'image':
            continue
        if item.get('key') not in (None, 'grid', 'image-1', 'image-2', 'image-3', 'image-4'):
            continue
        image = _image(item, MAIN)
        if not image:
            if item.get('r2_url') or item.get('content_url'):
                return _failed(job, 'MJ 图片链接无效，请用任务号找回')
            return {'id': job, 'status': 'processing'}
        images.append(image)
    if not images:
        return _failed(job, 'MJ 清单没有可识别的图片')
    _awaiting_artifacts.pop(job, None)
    return {'id': job, 'status': 'completed', 'data': images}


async def poll(call, job: str) -> dict:
    prefix, _, task = job.partition('-')
    if prefix == 'mjdone' and TASK_ID.fullmatch(task):
        return _failed(job, '图片以同步方式交付，站方未提供可查询的任务号')
    if prefix not in {'mjf', 'mjs'} or not TASK_ID.fullmatch(task):
        raise HTTPException(400, '无效的 MJ 任务号')

    fixed = prefix == 'mjf'
    try:
        if job in _awaiting_artifacts:
            return await _artifacts(call, job, task)
        try:
            response = await call('GET', f'/v1/tasks/{task}')
        except HTTPException as exc:
            if fixed or exc.status_code != 404:
                raise
            response = await call('GET', f'/v1/midjourney/{task}')
        payload = _payload(response)
        if _task_id(payload) not in (None, task):
            return _failed(job, 'MJ 返回的任务号不匹配')
        if not fixed:
            return _series_response(payload, job, MAIN)
        if payload.get('platform') not in (None, 'apijd-mj'):
            return _failed(job, '任务与所选 MJ 渠道不匹配')
        state = _state(payload)
        if state == 'failed':
            return _failed(job, 'MJ 生成失败，请查看站方任务日志')
        if state != 'completed':
            return {'id': job, 'status': state or 'processing'}
        if len(_awaiting_artifacts) >= 256:
            _awaiting_artifacts.pop(next(iter(_awaiting_artifacts)))
        _awaiting_artifacts[job] = True
        return await _artifacts(call, job, task)
    except HTTPException as exc:
        if exc.status_code in (408, 425, 429) or 500 <= exc.status_code < 600:
            return {'id': job, 'status': 'processing'}
        return _failed(job, f'MJ 查询失败，HTTP {exc.status_code}，请用原任务号找回')
