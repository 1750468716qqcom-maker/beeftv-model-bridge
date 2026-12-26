"""Convert a BeefTV video request to an APIJD /v1/videos request."""

import math
from urllib.parse import urlsplit

from fastapi import HTTPException

import video_caps


_RELAY = 'relayvsr-高质量超分'
_KLING_MOTION = 'kling-v2.6-motion-control'
_REFERENCE_TOOLS = {'动作迁移', '视频超分', _RELAY}
_FRAMES = ('first_frame', 'last_frame')
_SEPARATE_FRAMES = {'happywan-特价-线路九', 'muse-video-2.0-线路七', 'pixverse-v7-线路七', 'pixverse-v7-线路十'}
REQUIRE_LENGTHS = {'happywan-线路八', 'happywan-线路十', 'happywan-线路十一',
                    'happywan-免费参考-线路十', 'pixverse-v7-线路七',
                    'S-2.6-官转', 'S-2.6-flash-官转'} | video_caps.RECAST


def _choice(value, choices, default, label):
    if not choices:
        return None
    if value in (None, ''):
        return default
    value = str(value).strip().lower()
    for choice in choices:
        if choice.lower().removesuffix('p') == value.removesuffix('p'):
            return choice
    raise HTTPException(400, f'请将{label}设为以下选项之一：{", ".join(choices)}')


def _duration(value, rule):
    if rule['default'] == -1:
        return None
    if value in (None, '', -1, '-1'):
        return rule['default']
    if isinstance(value, str) and value.isdecimal() and len(value) <= 4:
        value = int(value)
    if type(value) is float and value.is_integer():
        value = int(value)
    if type(value) is not int:
        raise HTTPException(400, '视频时长须为整数秒')
    if rule['selection'] == 'enum':
        if value not in rule['values']:
            raise HTTPException(400, f'该模型可选时长为 {rule["values"]} 秒')
    elif not rule['min'] <= value <= rule['max'] or (value - rule['min']) % rule['step']:
        raise HTTPException(400, f'视频时长须在 {rule["min"]} 至 {rule["max"]} 秒之间')
    return value


def _items(body, kind, label, minimum, maximum):
    items = body.get(kind + 's')
    if items is None:
        items = []
    if not isinstance(items, list):
        raise HTTPException(400, f'{label}素材须为列表')
    if len(items) < minimum:
        raise HTTPException(400, f'请提供至少 {minimum} 个{label}素材')
    if len(items) > maximum:
        raise HTTPException(400, f'该模型最多支持 {maximum} 个{label}素材')
    for index, item in enumerate(items, 1):
        url = item.get('url') if isinstance(item, dict) else None
        if not isinstance(url, str) or not url.strip():
            raise HTTPException(400, f'第 {index} 个{label}素材缺少地址')
    return items


def _image_roles(model, operation, config, images):
    if not images:
        return []
    roles = [image.get('role') or 'reference' for image in images]
    if any(role not in (*_FRAMES, 'reference', 'reference_image') for role in roles):
        raise HTTPException(400, '图片用途须为首帧、尾帧或参考图')
    if model == _KLING_MOTION:
        if roles[0] == 'last_frame':
            raise HTTPException(400, '可灵动作控制需要一张角色图')
        return ['first_frame']
    if model in _REFERENCE_TOOLS:
        return ['reference'] * len(images)

    frames = config.get('operationReferences', {}).get('image_to_video')
    explicit = any(role in _FRAMES for role in roles)
    if not explicit and not (frames and (operation == 'image_to_video' or
                                         'reference_to_video' not in config['operations'])):
        return ['reference'] * len(images)
    if not frames or len(images) > frames['maxImages']:
        raise HTTPException(400, '当前模型不支持所选的首尾帧组合')
    if len(images) < frames['minImages']:
        raise HTTPException(400, '当前模型需要同时提供首帧和尾帧')
    if not explicit:
        return list(_FRAMES[:len(images)])
    if model == 'Kling4.5-低并发-线路九' and roles == ['last_frame']:
        return roles
    if sorted(roles) != sorted(_FRAMES[:len(images)]):
        raise HTTPException(400, '请提供一张首帧和可选的一张尾帧，参考图需单独使用')
    return roles


def _video_lengths(videos, fields, refs):
    minimum = fields.get('reference_videos', {}).get('min_item_duration_seconds',
                                                     refs.get('minVideoDurationSeconds', 0))
    maximum = refs['maxVideoDurationSeconds']
    lengths = []
    for index, video in enumerate(videos, 1):
        milliseconds = video.get('durationMs')
        if milliseconds in (None, '', 0):
            continue
        try:
            seconds = float(milliseconds) / 1000
        except (TypeError, ValueError, OverflowError):
            seconds = 0
        if not math.isfinite(seconds) or seconds <= 0 or isinstance(milliseconds, bool):
            raise HTTPException(400, f'第 {index} 条视频的时长无效')
        if seconds < minimum or (maximum and seconds > maximum):
            raise HTTPException(400, f'第 {index} 条视频的时长须为 {minimum} 至 {maximum} 秒')
        lengths.append(seconds)
    total_limit = refs.get('maxVideoTotalDurationSeconds')
    if total_limit and math.fsum(lengths) > total_limit:
        raise HTTPException(400, f'参考视频合计不能超过 {total_limit} 秒')
    return lengths


def _options(body, fields, resolution, lengths):
    options = {'async': True, 'n': 1}
    for key in ('generate_audio', 'audio'):
        if key in fields:
            value = body.get('generate_audio')
            if value is None:
                value = fields[key].get('default')
            if value is not None:
                if not isinstance(value, bool):
                    raise HTTPException(400, '生成音频选项须为布尔值')
                options[key] = value
    for key in ('mode', 'thinking_level'):
        if key in fields:
            options[key] = fields[key]['default']
    if body['model'] == 'kling-4.5-preview' and resolution == '480p':
        options['draft'] = True
    if 'referenceVideoDurations' in fields and lengths and len(lengths) == len(body['videos']):
        options['referenceVideoDurations'] = lengths
    return options


async def _uploaded_url(upload, kind, item):
    url = await upload(kind, item['url'].strip())
    try:
        parsed = urlsplit(url) if isinstance(url, str) else None
    except ValueError:
        parsed = None
    if not parsed or parsed.scheme != 'https' or not parsed.hostname:
        raise HTTPException(502, '素材上传服务未返回有效的 HTTPS 地址')
    return url


async def prepare(body, upload):
    """Validate the complete request before uploading any of its references."""
    model = body.get('model') if isinstance(body, dict) else None
    if not isinstance(model, str) or not model:
        raise HTTPException(400, '请选择视频模型')
    try:
        fields = video_caps.parameters(model)
        config = video_caps.profile(model)['capabilityConfig']['video']
    except KeyError:
        raise HTTPException(400, f'未知的视频模型：{model}') from None
    refs = config['references']
    images = _items(body, 'image', '图片', refs['minImages'], refs['maxImages'])
    min_videos = fields.get('reference_videos', {}).get('min_items', 0)
    videos = _items(body, 'video', '视频', min_videos, refs['maxVideos'])
    audios = _items(body, 'audio', '音频', 0, refs['maxAudios'])
    roles = _image_roles(model, body.get('operation'), config, images)
    lengths = _video_lengths(videos, fields, refs)
    if model in REQUIRE_LENGTHS and len(lengths) != len(videos):
        raise HTTPException(400, '当前模型需要每段参考视频的时长，请提供带时长的素材')
    duration = _duration(body.get('duration'), config['duration'])
    resolution = _choice(body.get('resolution'), config['resolutions'], config['defaultResolution'], '分辨率')

    # The two H3 tools and RelayVSR consume top-level reference arrays.
    if model in _REFERENCE_TOOLS:
        result = {'model': model}
        if model == '动作迁移':
            result['duration_seconds'] = duration
            result['reference_images'] = [await _uploaded_url(upload, 'image', images[0])]
        elif model == '视频超分':
            if resolution == '1080' and (not lengths or lengths[0] >= 12):
                raise HTTPException(400, '1080P 仅支持时长明确且不足 12 秒的源视频，请改选 720P 或 480P')
            result['resolution'] = resolution + 'p'
        else:
            if not lengths:
                raise HTTPException(400, 'RelayVSR 需要源视频时长，请提供视频的 durationMs')
            result.update(duration_seconds=math.ceil(lengths[0]), resolution=resolution)
        result['reference_videos'] = [await _uploaded_url(upload, 'video', videos[0])]
        return result

    prompt = body.get('prompt')
    if model in video_caps.RECAST:
        if body.get('mode', 'object_swap') != 'object_swap':
            raise HTTPException(400, '此渠道当前按物体替换模式计价，请选择物体替换')
        if not prompt:
            prompt = '按参考图片替换原片中的对应物体。'
    if not isinstance(prompt, str) or not prompt.strip():
        raise HTTPException(400, '请填写视频提示词')
    prompt = prompt.strip()
    max_chars = refs['promptMaxChars'] or 100_000
    if len(prompt) > max_chars:
        raise HTTPException(400, f'提示词不能超过 {max_chars} 字')
    if model == 'S-2.5-满血特价-线路六' and len(prompt) < 5:
        raise HTTPException(400, '提示词至少需要 5 个字')
    ratio = _choice(body.get('ratio'), config['ratios'], config['defaultRatio'], '画幅比例')
    count = len(images) + len(videos) + len(audios)
    # APIJD video.v1 permits at most 64 media_inputs, even for models advertising 70.
    aggregate = fields.get('reference_images', {}).get('aggregate_constraint', {})
    total_limit = min(64, aggregate.get('max_total_items', 64))
    if count > total_limit:
        raise HTTPException(400, f'参考素材总数不能超过 {total_limit} 个')
    if not count and 'text_to_video' not in config['operations']:
        raise HTTPException(400, '该模型至少需要一份参考素材')
    if model in _SEPARATE_FRAMES and any(role in _FRAMES for role in roles) and (videos or audios):
        raise HTTPException(400, '首尾帧不能与参考视频或音频混用')
    if model in {'happywan-特价-线路九', 'pixverse-v7-线路七'} and audios and not (images or videos):
        raise HTTPException(400, '此模型的音频参考需要配合图片或视频使用')
    if model == 'happywan-线路八' and math.fsum(lengths) > duration:
        raise HTTPException(400, '参考视频合计时长不能超过生成时长')
    if model == 'S-2.5满血-线路三' and len(videos) + len(audios) > 10:
        raise HTTPException(400, '参考视频与音频合计不能超过 10 个')
    if model == 'S-2.5-Flash' and videos and (len(images) > 10 or len(audios) > 5):
        raise HTTPException(400, '带参考视频时最多支持 10 张图片和 5 条音频')
    if model == 'wan3.0-线路七' and math.fsum(lengths) + duration > 30:
        raise HTTPException(400, '参考视频与生成视频总时长不能超过 30 秒')
    if model == 'minimax_h3' and not count and resolution in ('2K', '4K'):
        raise HTTPException(400, '2K 和 4K 生成需要参考素材')
    if model == 'grok-imagine-video-1.5' and 'reference' in roles and resolution == '1080p':
        raise HTTPException(400, '带参考图时最高支持 720P')
    if model in ('kling-v4.0', 'kling-v4.0-flash'):
        reference_seconds = 6 if model == 'kling-v4.0' else 11
        if 'reference' in roles:
            duration = reference_seconds
        elif duration == reference_seconds:
            raise HTTPException(400, f'{duration} 秒仅供参考图模式使用')

    operation = 'video_to_video' if videos else 'image_to_video' if images else 'text_to_video'
    result = {'version': 'video.v1', 'model': model, 'operation': operation, 'prompt': prompt,
              'options': _options(body, fields, resolution, lengths)}
    if model in video_caps.RECAST:
        # Recast prices use the source length. The output follows the source automatically.
        result['options']['referenceVideoDurations'] = lengths
    if duration is not None:
        result['duration_seconds'] = duration
    if resolution:
        result['resolution'] = resolution
    if ratio and not (config['frameRatioAdaptive'] and any(role in _FRAMES for role in roles)):
        result['aspect_ratio'] = ratio

    # Motion control uses the character as its first frame and follows the driving video.
    video_role = 'source_video' if model == _KLING_MOTION or model in video_caps.RECAST else 'reference'
    media = [('image', role, item) for role, item in zip(roles, images)]
    media.extend(('video', video_role, item) for item in videos)
    media.extend(('audio', 'audio_reference', item) for item in audios)
    if media:
        result['media_inputs'] = [
            {'kind': kind, 'role': role, 'url': await _uploaded_url(upload, kind, item)}
            for kind, role, item in media
        ]
    return result
