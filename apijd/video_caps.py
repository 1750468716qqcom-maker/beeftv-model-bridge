"""Translate APIJD's local video catalog to BeefTV video capability profiles."""

from copy import deepcopy
from apijd_config import current


RECAST = {'video-recast-lite-线路七', 'video-recast-线路七'}
_frame_adaptive = {'grok-imagine-video-1.5-xai', 'Kling4.5-低并发-线路九',
                   'kling-v4.5-preview', 'kling-v4.5-preview-line-t'}
_wide = '16:9 4:3 1:1 3:4 9:16 21:9'


def _supplemental(model_id):
    # These routes have public descriptions but no structured catalog entry.
    fields = {}
    if model_id not in {'动作迁移', '视频超分'}:
        fields['prompt'] = {}

    def duration(start, stop, default=None):
        fields['duration_seconds'] = {'min': start, 'max': stop, 'step': 1}
        if default is not None:
            fields['duration_seconds']['default'] = default

    def options(name, choices, default=None):
        fields[name] = {'options': choices.split()}
        if default is not None:
            fields[name]['default'] = default

    def references(images, videos, audios):
        for kind, count in [('images', images), ('videos', videos), ('audios', audios)]:
            if count:
                fields['reference_' + kind] = {'max_items': count}

    if model_id == '动作迁移':
        duration(2, 15, 8)
        references(1, 1, 0)
    elif model_id == '视频超分':
        options('resolution', '480 720 1080', '720')
        references(0, 1, 0)
    elif model_id == 'kling-v2.6-motion-control':
        options('resolution', '720p')
        options('aspect_ratio', '16:9 9:16 1:1')
        references(1, 1, 0)
        fields['reference_videos'].update(min_item_duration_seconds=2.5, max_item_duration_seconds=13)
    elif model_id == 'Vidu-Q4-线路八':
        duration(2, 16, 5)
        options('resolution', '480p 720p 1080p', '720p')
        options('aspect_ratio', '16:9 9:16 4:3 3:4', '16:9')
        references(10, 3, 0)
        fields.update(first_frame_url={}, last_frame_url={})
    elif model_id == 'S-2.0-933-线路四':
        duration(5, 15)
        options('resolution', '720p')
        options('aspect_ratio', '16:9 9:16')
        references(9, 3, 3)
    elif model_id == 'S-2.5-flash-线路四':
        duration(4, 30, 4)
        options('resolution', '720p 1080p', '720p')
        options('aspect_ratio', '21:9 16:9 4:3 1:1 3:4 9:16')
        references(10, 5, 5)
        fields['prompt']['max_length'] = 15000
    elif model_id == 'S-2.5-满血-线路八':
        duration(4, 30, 5)
        options('resolution', '480p', '480p')
        options('aspect_ratio', '21:9 16:9 4:3 1:1 3:4 9:16')
        references(30, 10, 10)
        fields['prompt']['max_length'] = 20000
    elif model_id == 'S-2.5满血-线路十一':
        duration(4, 30, 30)
        options('resolution', '720p 1080p')
        references(30, 10, 10)
        fields['prompt']['max_length'] = 8000
    elif model_id == 'MAGI2-1080-线路八':
        duration(5, 28, 5)
        options('resolution', '1080p')
        options('aspect_ratio', '16:9 9:16 21:9 4:3 1:1 3:4')
        references(10, 5, 5)
        fields['prompt']['max_length'] = 20000
    elif model_id == 'Omni-线路8':
        duration(3, 15, 5)
        options('resolution', '1080p')
        options('aspect_ratio', '9:16 16:9', '16:9')
        references(3, 0, 0)
        fields['reference_images']['min_items'] = 1
        fields['prompt']['max_length'] = 20000
    elif model_id == 'S-2.0-1080-线路八':
        duration(4, 15, 4)
        options('resolution', '720p 1080p')
        options('aspect_ratio', _wide)
        references(9, 3, 3)
        fields['prompt']['max_length'] = 20000
    elif model_id in {'S-2.5-flash-线路七', 'S-2.5-flash-线路三'}:
        duration(4, 30, 5)
        options('resolution', '720p')
        options('aspect_ratio', _wide)
        if model_id == 'S-2.5-flash-线路七':
            fields['aspect_ratio']['options'].append('adaptive')
            fields['prompt']['max_length'] = 15000
            references(10, 5, 5)
        else:
            references(10, 0, 5)
    elif model_id in {'S-2.6-官转', 'S-2.6-flash-官转'}:
        flash = model_id == 'S-2.6-flash-官转'
        duration(4, 30, 5)
        options('resolution', '480p 720p 1080p' if flash else '720p 1080p 4k', '720p')
        options('aspect_ratio', _wide)
        if flash:
            references(10, 5, 5)
        else:
            references(30, 10, 10)
        fields.update(first_frame_url={}, last_frame_url={}, generate_audio={'default': True},
                      referenceVideoDurations={'max_items': fields['reference_videos']['max_items']})
        fields['prompt']['max_length'] = 15000
    elif model_id in {'S-2.6-官转-线路四', 'S-2.6-按秒-线路四', 'S-2.6-线路四'}:
        duration(4, 30, 5)
        options('resolution', '720p 1080p' if model_id == 'S-2.6-官转-线路四' else '720p')
        options('aspect_ratio', _wide)
        references(30, 10, 10)
        fields['prompt']['max_length'] = 15000
    elif model_id == 'kling-v4.5-preview':
        duration(16, 16, 16)
        options('resolution', '480p')
        options('aspect_ratio', '16:9 9:16 1:1')
        fields['first_frame_url'] = {}
    elif model_id == 'kling-v4.5-preview-line-t':
        duration(4, 29, 5)
        options('resolution', '480p')
        options('aspect_ratio', '16:9 9:16 1:1 4:3 3:4')
        fields.update(first_frame_url={}, last_frame_url={}, generate_audio={'default': True})
    elif model_id in {'可灵4.5-Preview-45秒-线路八', '可灵4.5-Preview-稳定-线路八'}:
        if model_id == '可灵4.5-Preview-45秒-线路八':
            duration(4, 45, 5)
            options('resolution', '480p')
            options('aspect_ratio', _wide)
        else:
            duration(30, 45, 30)
            options('resolution', '1080p')
            options('aspect_ratio', '16:9 9:16 4:3 3:4 21:9')
        fields.update(first_frame_url={}, last_frame_url={})
        fields['prompt']['max_length'] = 50000
    elif model_id in {'muse-video-2-稳定', 'muse-video-2.0-线路七'}:
        options('resolution', '720p')
        references(20, 5, 5)
        fields.update(first_frame_url={}, last_frame_url={})
        if model_id == 'muse-video-2-稳定':
            duration(4, 30, 10)
            options('aspect_ratio', _wide + ' 3:2 2:3')
            fields['generate_audio'] = {'default': True}
        else:
            duration(4, 60, 5)
            options('aspect_ratio', '16:9 4:3 1:1 3:4 9:16 3:2 2:3')
    elif model_id == 'pixverse-v7-线路十':
        duration(3, 60, 4)
        options('resolution', '480p 720p 1080p 2k', '720p')
        options('aspect_ratio', _wide + ' 3:2 2:3')
        references(30, 5, 5)
        fields['first_frame_url'] = {}
        fields['prompt']['max_length'] = 20000
    elif model_id in RECAST:
        lite = model_id == 'video-recast-lite-线路七'
        options('resolution', '720p 1080p' if lite else '480p 720p 1080p', '720p')
        references(10 if lite else 30, 1, 0)
        fields['reference_images']['min_items'] = 1
        fields['reference_videos'].update(min_items=1, min_item_duration_seconds=4,
                                          max_item_duration_seconds=15 if lite else 30)
        fields['prompt'].update(max_length=2000, required=False)
        fields['mode'] = {'default': 'object_swap', 'options': ['object_swap']}
    else:
        raise KeyError(model_id)

    if model_id in {'动作迁移', '视频超分', 'kling-v2.6-motion-control'}:
        fields['reference_videos']['min_items'] = 1
        if 'reference_images' in fields:
            fields['reference_images']['min_items'] = 1
    return fields


def parameters(model_id):
    """Return original parameter definitions, or documented limits without inferred wire paths."""
    catalog = current()
    if model_id not in catalog.ids['video']:
        raise KeyError(model_id)
    if model_id not in catalog.models:
        return _supplemental(model_id)
    model = catalog.models[model_id]
    if model['modality'] != 'video':
        raise ValueError(f'{model_id} 的目录类型与视频分组不一致')
    return {p['name']: deepcopy(p) for p in model['parameters']}


def _options(rule):
    if not rule:
        return [], ''
    values = rule.get('options') or [rule['fixed']]
    # BeefTV requires a concrete selection even if the service declares no default.
    default = rule.get('default', rule.get('fixed', values[0]))
    if default not in values:
        raise ValueError(f'默认值 {default} 不在可选项 {values} 中')
    return values, default


def _duration(model_id, fields):
    rule = fields.get('duration_seconds')
    if not rule or model_id == 'relayvsr-高质量超分':
        # -1 represents automatic duration in BeefTV. RelayVSR needs the actual
        # source length in its request, not an invented output duration.
        return {'selection': 'enum', 'values': [-1], 'default': -1}, False
    if 'options' in rule:
        values, default = _options(rule)
        return {'selection': 'enum', 'values': values, 'default': default}, len(values) > 1
    start, end = rule['min'], rule['max']
    if start == end:
        return {'selection': 'enum', 'values': [start], 'default': start}, False
    step = rule.get('step', 1)
    default = rule.get('default', start)
    if not start <= default <= end or (default - start) % step:
        raise ValueError(f'{model_id} 的默认时长超出可选范围')
    return {'selection': 'range', 'min': start, 'max': end, 'step': step, 'default': default}, True


_frame_only = {'kling-v2.1', 'kling-v2.6', 'kling-v3.0', 'grok-imagine-video-1.5-lite'}
_paired = {'magi-2-线路十', 'vidu-q4-线路十', 'wan3.0-线路七'}
_reference_only = {'muse2-线路八', 'relayvsr-高质量超分', '动作迁移', '视频超分', 'kling-v2.6-motion-control',
                   'Omni-线路8', 'MAGI2-1080-线路八'} | RECAST
_video_seconds = {
    'S-2.0-Fast': 15, 'S-2.0-Mini': 15, 'S-2.0-官转': 15,
    'S-2.5-官转': 30, 'S-2.5-Flash': 30, 'wan3.0-线路七': 15,
    'gemini-omni-1.1-flash': 15, 'gemini-omni-1.2-flash': 15,
    'MAGI2-1080-官方': 30, 'muse-video-2-180秒': 30, 'relayvsr-高质量超分': 180,
    'kling-v2.6-motion-control': 13,
    'S-2.6-官转': 30, 'S-2.6-flash-官转': 30, 'happywan-线路八': 45,
    'happywan-免费参考-线路十': 45, 'happywan-线路十': 45, 'happywan-线路十一': 30,
}


def _references(model_id, fields, frame_count):
    media = current().models.get(model_id, {}).get('input', {})
    limits = media.get('reference_media', {})
    refs = dict(promptMaxChars=int(fields.get('prompt', {}).get('max_length', 0)),
                minImages=0, maxImageBytes=0, maxVideoBytes=0, maxAudioBytes=0,
                maxVideoDurationSeconds=0, maxAudioDurationSeconds=0)
    for kind in ('images', 'videos', 'audios'):
        field = fields.get('reference_' + kind, fields.get(kind, {}))
        limit = limits.get(kind, media.get(kind, {}))
        refs['max' + kind.title()] = field.get('max_items', limit.get('max', 0))
    refs['maxImages'] = max(frame_count, refs['maxImages'])
    if model_id in {'kling-v2.1', '动作迁移', 'kling-v2.6-motion-control'}:
        refs['minImages'] = 1
    refs['minImages'] = max(refs['minImages'], fields.get('reference_images', {}).get('min_items', 0))
    description = current().models.get(model_id, {}).get('description') or current().tariffs[model_id].get('description', '')
    if '最长边≤2048' in description:
        refs.update(maxImageWidth=2048, maxImageHeight=2048)
    if model_id in _video_seconds:
        seconds = _video_seconds[model_id]
        refs.update(maxVideoDurationSeconds=seconds, maxVideoTotalDurationSeconds=seconds)
    if model_id == 'MAGI2-1080-官方':
        refs.update(maxAudioDurationSeconds=30, maxAudioTotalDurationSeconds=30)
    if model_id == 'S-2.5满血-线路三':
        refs.update(maxVideoDurationSeconds=30, maxAudioDurationSeconds=30)
    if model_id == 'muse-video-2-180秒':
        refs.update(minVideoDurationSeconds=4, maxAudioBytes=128 * 1024 * 1024)
    if model_id == 'relayvsr-高质量超分':
        refs.update(minVideoDurationSeconds=1, maxVideoBytes=1_000_000_000)
    if model_id in RECAST:
        lite = model_id == 'video-recast-lite-线路七'
        refs.update(minVideoDurationSeconds=4, maxVideoDurationSeconds=15 if lite else 30,
                    maxImageBytes=(20 if lite else 30) * 1024**2, maxVideoBytes=(100 if lite else 200) * 1024**2)
    if model_id == 'pixverse-v7-线路七':
        refs.update(minVideoDurationSeconds=3, maxVideoDurationSeconds=30, maxAudioDurationSeconds=30)
    return refs


def profile(model_id) -> dict:
    """Build a fresh profile. Protocol binding and price labels belong to the caller."""
    fields = parameters(model_id)
    duration, selectable = _duration(model_id, fields)
    ratios, ratio = _options(fields.get('aspect_ratio'))
    resolutions, resolution = _options(fields.get('resolution'))
    frame_count = int('first_frame_url' in fields) + int('last_frame_url' in fields)
    if model_id in {'grok-imagine-video', 'grok-imagine-video-1.5', 'grok-imagine-video-1.5-lite'}:
        frame_count = 1
    refs = _references(model_id, fields, frame_count)
    operations = []
    limits = {}
    if model_id not in _reference_only and model_id != 'kling-v2.1':
        operations.append('text_to_video')
    if frame_count:
        operations.append('image_to_video')
        limits['image_to_video'] = dict(minImages=2 if model_id in _paired else 1,
                                        maxImages=frame_count, maxVideos=0, maxAudios=0)
    if model_id not in _frame_only and any(key in fields for key in (
            'reference_images', 'reference_videos', 'reference_audios', 'images')):
        operations.append('reference_to_video')
    if not operations:
        raise ValueError(f'{model_id} 没有可用操作')

    sound = fields.get('generate_audio', fields.get('audio'))
    video = {
        'references': refs, 'duration': duration, 'durationSupported': selectable,
        'ratios': ratios, 'defaultRatio': ratio,
        'resolutions': resolutions, 'defaultResolution': resolution,
        'generateAudio': {'supported': sound is not None, 'default': bool(sound and sound.get('default'))},
        'operations': operations, 'defaultOperation': operations[0],
        'preferReferenceMode': not frame_count or model_id in _paired,
        'frameRatioAdaptive': model_id in _frame_adaptive,
    }
    if limits:
        video['operationReferences'] = limits
    for control in ('watermark', 'draft', 'returnLastFrame', 'webSearch'):
        video[control] = {'supported': False, 'default': False}

    inputs = ['text'] if 'prompt' in fields else []
    for kind in ('image', 'video', 'audio'):
        if refs['max' + kind.title() + 's']:
            inputs.append(kind)
    return {
        'model': model_id, 'capability': 'video', 'capabilitySource': 'user',
        'inputModalities': inputs, 'authType': 'bearer',
        'referenceMediaTransport': {'image': 'inline', 'video': 'inline', 'audio': 'inline'},
        'capabilityConfig': {'version': 1, 'video': video},
    }
