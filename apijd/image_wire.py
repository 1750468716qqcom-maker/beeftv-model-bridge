"""APIJD image capabilities and synchronous JSON requests for BeefTV."""

import base64
import binascii

from fastapi import HTTPException

import mj
from apijd_config import current


_standard = 'auto 1:1 3:2 2:3 4:3 3:4 5:4 4:5 16:9 9:16 21:9'.split()
_wide = _standard + ['8:1', '4:1', '1:4', '1:8']
_transparent = {'gpt-image-2.6-flare', 'nano-banana-3', 'seedream-5.5-高速'}
UPSCALE = frozenset(f'relayvsr-图片超分-{level}K' for level in (2, 4, 8))
UPSCALE_MAX_BYTES = 50 * 1024 * 1024
_gemini = {'gemini-2.5-flash-image': 3, 'gemini-3.1-flash-lite-image': 14}
_pixel_resolution = {'seedream-5.0-pro-官转', 'seedream-5.5-官转'}


def _rules(model):
    fields = current().models.get(model, {}).get('parameters', [])
    return {field['name']: field for field in fields}


def profile(model) -> dict:
    if model not in current().ids['image']:
        raise KeyError(model)
    rules = _rules(model)
    size = rules.get('size', rules.get('aspect_ratio', {}))
    sizes = list(size.get('options', ['auto']))
    resolution = rules.get('resolution', {})
    resolutions = list(resolution.get('options', []))
    formats = list(rules.get('output_format', {}).get('options', []))
    count = rules.get('n', {})
    max_images = rules.get('images', {}).get('max_items', int('image' in rules))
    prompt_limit = int(rules.get('prompt', {}).get('max_length', 0))
    if model in UPSCALE:
        max_images = 1
        formats = ['auto', 'webp', 'jpeg', 'png']
    elif model in mj.MODELS:
        max_images = 5
        sizes = list(_standard)
        if model in mj.FIXED:
            sizes.append('9:21')
            prompt_limit = 1023
        if model == mj.SERIES_X:
            resolutions = ['1k', '2k', '4k']
        elif model in mj.HD:
            resolutions = ['1k', '2k']
    elif model in _gemini:
        max_images = _gemini[model]
        sizes = list(_standard if max_images == 3 else _wide)
    elif model.startswith('nano-banana-'):
        sizes = list(_wide)
    elif model == 'seedream-5.5-高速':
        prompt_limit = 32000
        resolutions = ['1k', '1.5k', '2k', '4k']
    elif model == 'gpt-image-2':
        max_images = 1

    image = {
        'references': {'promptMaxChars': prompt_limit, 'maxImages': max_images,
                       'maxImageBytes': UPSCALE_MAX_BYTES if model in UPSCALE else 0, 'maskSupported': False},
        'size': {'parameter': 'aspect_ratio' if any(':' in s for s in sizes) else 'size',
                 'values': sizes, 'default': size.get('default', sizes[0]),
                 'allowCustom': model in _pixel_resolution},
        'quality': {'supported': bool(resolutions), 'values': resolutions or ['auto'],
                    'default': resolution.get('default', (resolutions or ['auto'])[0])},
        'transparentBackground': {'supported': model in _transparent, 'default': False},
        'responseFormat': {'supported': False},
        'outputFormat': {'supported': bool(formats), 'values': formats,
                         'default': formats[0] if formats else ''},
        'maxOutputs': count.get('max', count.get('fixed', 1)),
    }
    return {
        'model': model, 'capability': 'image', 'capabilitySource': 'user', 'authType': 'bearer',
        'inputModalities': ['text', 'image'] if max_images else ['text'],
        'referenceMediaTransport': {'image': 'inline'},
        'capabilityConfig': {'version': 1, 'image': image},
    }


def _choice(value, options, label):
    if value in (None, '', 'auto'):
        return options['default']
    if isinstance(value, str):
        for item in options['values']:
            if item.lower() == value.strip().lower():
                return item
    raise HTTPException(400, f'当前模型不支持所选{label}')


def _check_upscale_source(images):
    if len(images) != 1:
        raise HTTPException(400, '图片超分需要连接一张 PNG、JPG 或 WebP 原图')
    source = images[0]
    if not source.lower().startswith('data:'):
        return
    header, _, encoded = source.partition(',')
    mime = header[5:].split(';')[0].lower()
    if mime not in {'image/jpeg', 'image/jpg', 'image/png', 'image/webp'}:
        raise HTTPException(400, '图片超分只接受 PNG、JPG 或 WebP 原图')
    if len(encoded) > 4 * ((UPSCALE_MAX_BYTES + 2) // 3):
        raise HTTPException(413, '图片超分原图不能超过 50 MB')
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(400, '原图数据不完整，请重新选择图片') from None
    if len(raw) > UPSCALE_MAX_BYTES:
        raise HTTPException(413, '图片超分原图不能超过 50 MB')
    if not (raw.startswith((b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff')) or
            (raw.startswith(b'RIFF') and raw[8:12] == b'WEBP')):
        raise HTTPException(400, '图片超分只接受 PNG、JPG 或 WebP 原图')


def _params(body):
    model = body['model']
    rules = _rules(model)
    caps = profile(model)['capabilityConfig']['image']
    limits = caps['references']
    prompt = body.get('prompt')
    if not isinstance(prompt, str) or not prompt.strip():
        raise HTTPException(400, '请填写图片提示词')
    if limits['promptMaxChars'] and len(prompt.strip()) > limits['promptMaxChars']:
        raise HTTPException(400, '提示词长度超出模型限制')
    n = body.get('n', 1)
    if type(n) is not int or not 1 <= n <= caps['maxOutputs']:
        raise HTTPException(400, f'当前模型每次可生成 1 至 {caps["maxOutputs"]} 张图片')
    params = {'model': model, 'prompt': prompt.strip()}
    if 'n' in rules or n > 1:
        params['n'] = n
    images = body.get('images', [])
    if not isinstance(images, list) or len(images) > limits['maxImages']:
        raise HTTPException(400, f'当前模型最多支持 {limits["maxImages"]} 张参考图')
    for image in images:
        if not isinstance(image, str) or not (mj.IMAGE_DATA.match(image) or mj._https_url(image)):
            raise HTTPException(400, '参考图需要图片数据或公开 HTTPS 地址')
    if model in UPSCALE:
        # APIJD Canvas uses its generic single-output image route for uncatalogued IDs.
        _check_upscale_source(images)
        params['images'] = images
        fmt = _choice(body.get('output_format'), caps['outputFormat'], '图片格式')
        if fmt != 'auto':
            params['output_format'] = fmt
        return '/v1/images/generations', params
    path = '/v1/images/generations'
    if images:
        if current().models.get(model, {}).get('image_edit_endpoint') or model in _gemini or model == 'gpt-image-2':
            path = '/v1/images/edits'
        if len(images) == 1 and ('image' in rules or model in _gemini or model == 'gpt-image-2'):
            params['image'] = images[0]
        else:
            params['images'] = images
    if caps['quality']['supported']:
        params['resolution'] = _choice(body.get('resolution'), caps['quality'], '分辨率')
    size = body.get('size')
    if model in _pixel_resolution and size not in (None, '', 'auto'):
        width, sep, height = str(size).lower().partition('x')
        if not (sep and width.isdecimal() and height.isdecimal() and len(width) <= 7 and len(height) <= 7
                and 921600 <= int(width) * int(height) <= 4624220):
            raise HTTPException(400, '当前模型需要宽x高格式，总像素须在 921600 至 4624220 之间')
        params['resolution'] = f'{width}x{height}'
    elif len(caps['size']['values']) > 1:
        key = 'aspect_ratio' if 'aspect_ratio' in rules else 'size'
        params[key] = _choice(size, caps['size'], '画幅')
    if model == 'seedream-5.5-高速' and params.get('resolution') == '4k':
        if params['size'] == 'auto':
            params['size'] = '1:1'
        if params['size'] not in {'1:1', '4:3', '3:4', '16:9', '9:16'}:
            raise HTTPException(400, '此模型的 4K 档支持 1:1、4:3、3:4、16:9 和 9:16')
    if caps['outputFormat']['supported']:
        fmt = _choice(body.get('output_format'), caps['outputFormat'], '图片格式')
        if model == 'gpt-image-2.6-稳定' and fmt in ('gif', 'svg'):
            if images or (fmt == 'gif' and params['size'] != 'auto'):
                raise HTTPException(400, 'SVG 和 GIF 仅支持文生图，GIF 需要自动画幅')
        params['output_format'] = fmt
    if body.get('transparent'):
        if model not in _transparent or params.get('output_format', 'png') not in ('png', 'webp'):
            raise HTTPException(400, '当前模型或图片格式不支持透明背景')
        params['background'] = 'transparent'
    return path, params


async def create(call, body) -> dict:
    model = body.get('model')
    if not isinstance(model, str) or model not in current().ids['image']:
        raise HTTPException(400, '无法识别的图片模型')
    if model in mj.MODELS:
        return await mj.create(call, body)
    path, params = _params(body)
    response = await call('POST', path, params)
    if not isinstance(response, dict) or mj._state(response) == 'failed':
        raise HTTPException(502, '图片生成失败，请查看站方任务记录')
    data = response.get('data') or response.get('outputs') or response.get('images')
    if not isinstance(data, list) or not data:
        raise HTTPException(502, '站方未返回图片，请先核对生成记录，勿重复提交')
    outputs = [mj._image(item, mj.IMAGE_HOST) for item in data]
    if not all(outputs):
        raise HTTPException(502, '站方返回的图片数据格式异常，请查看生成记录')
    return {'status': 'completed', 'data': outputs}
