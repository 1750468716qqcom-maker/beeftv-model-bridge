"""Models with known request shapes. Do not infer a route from a name prefix."""

from audio_providers import GEMINI, SEED, SEED_TTS, SEED_LINE_8, MUSIC, LYRICS
from image_wire import UPSCALE
from mj import MODELS as MJ_MODELS


BASIC_IMAGES = {'gemini-3.1-flash-lite-image', 'gpt-image-2.5', 'gpt-image-2.5-flare',
                'gpt-image-2.5-sunburst'} | MJ_MODELS | UPSCALE
SUPPORTED = {
    'audio': {GEMINI, SEED, SEED_TTS, SEED_LINE_8, *MUSIC, *LYRICS},
    'image': BASIC_IMAGES | {
        'gemini-2.5-flash-image', 'gpt-image-2', 'gpt-image-2.6-1k2k4k', 'gpt-image-2.6-flare',
        'gpt-image-2.6-sunburst1k2k4k', 'gpt-image-2.6-稳定', 'grok-imagine-image',
        'grok-imagine-image-2.0', 'grok-imagine-image-2.0-特惠', 'nano-banana-2',
        'nano-banana-2.1', 'nano-banana-3', 'nano-banana-pro', 'seedream-5.0',
        'seedream-5.0-pro-官转', 'seedream-5.5-3K-官转', 'seedream-5.5-官转',
        'seedream-5.5-稳定', 'seedream-5.5-高速',
    },
    'video': {
        'Kling4.5-低并发-线路九', 'MAGI2-1080-官方', 'MAGI2-1080-线路八', 'MiniMax-H3-LH',
        'Omni-线路8', 'S-2.0-1080-线路八', 'S-2.0-903-线路四', 'S-2.0-933-线路四', 'S-2.0-Fast',
        'S-2.0-Mini', 'S-2.0-官转', 'S-2.0-官转-线路四', 'S-2.0fast-纯血', 'S-2.0fast满血-线路四',
        'S-2.5-Flash', 'S-2.5-flash-满血特价-线路二', 'S-2.5-flash-线路七', 'S-2.5-flash-线路三',
        'S-2.5-flash-线路四', 'S-2.5-官转', 'S-2.5-极速-线路三', 'S-2.5-满血-线路八',
        'S-2.5-满血s-线路五', 'S-2.5-满血特价-线路六', 'S-2.5-线路四', 'S-2.5满血-flash',
        'S-2.5满血-线路三', 'S-2.5满血-线路十一', 'S-2.5特价-线路四', 'S-2.6-flash-官转',
        'S-2.6-官转', 'S-2.6-官转-线路四', 'S-2.6-按秒-线路四', 'S-2.6-线路四', 'Vidu-Q4-线路八',
        'gemini-omni-1.1-flash', 'gemini-omni-1.2-flash', 'grok-imagine-video',
        'grok-imagine-video-1.5', 'grok-imagine-video-1.5-lite', 'grok-imagine-video-1.5-xai',
        'happywan', 'happywan-prime', 'happywan-免费参考-线路十', 'happywan-特价-线路九',
        'happywan-线路八', 'happywan-线路十', 'happywan-线路十一', 'kling-4.0-flash-线路十',
        'kling-4.0-线路十', 'kling-4.5-preview', 'kling-v2.1', 'kling-v2.6', 'kling-v2.6-motion-control',
        'kling-v3.0', 'kling-v4.0', 'kling-v4.0-flash', 'kling-v4.5-preview',
        'kling-v4.5-preview-line-t', 'magi-2-线路十', 'megi2-线路九', 'minimax-h3-30s',
        'minimax-h3-线路八', 'minimax_h3', 'muse-video-2-稳定', 'muse-video-2.0-线路七',
        'muse2-线路八', 'pixverse-v7-线路七', 'pixverse-v7-线路十', 'relayvsr-高质量超分',
        'video-recast-lite-线路七', 'video-recast-线路七', 'vidu-q4-线路十', 'wan-3.0-prime-线路十',
        'wan-3.0-线路十', 'wan3.0-线路七', '动作迁移', '可灵4.5-Preview-45秒-线路八',
        '可灵4.5-Preview-稳定-线路八', '可灵4.5-Preview-线路八', '可灵4.5-Preview-线路十一', '视频超分',
    },
}


def _options(name, choices, default=None):
    values = choices.split()
    return dict(name=name, options=values, default=default or values[0])


def fallback(model):
    """Minimal options for routes missing from the structured public catalog."""
    if model in {'magi-2-线路十', 'vidu-q4-线路十'}:
        magi = model == 'magi-2-线路十'
        fields = [
            dict(name='prompt', max_length=20000 if magi else 7000),
            dict(name='duration_seconds', min=4, max=30 if magi else 15, default=4),
            _options('aspect_ratio', '16:9 9:16 1:1 4:3 3:4' + (' 21:9' if magi else '')),
            _options('resolution', '1080p' if magi else '720p 1080p 2k 4k'),
            dict(name='reference_images', max_items=10 if magi else 15),
            dict(name='reference_audios', max_items=5 if magi else 3),
            dict(name='first_frame_url'), dict(name='last_frame_url'),
        ]
        if magi:
            fields.append(dict(name='reference_videos', max_items=5))
        return dict(modality='video', parameters=fields)

    if model not in SUPPORTED['image']:
        return None
    ratios = '1:1 3:2 2:3 4:3 3:4 16:9 9:16 21:9'
    levels = '1k 2k'
    default = None
    images, count = 10, 1
    edit = False
    fields = [dict(name='image')]
    if model in {'grok-imagine-image', 'grok-imagine-image-2.0'}:
        edit = True
        images, count = 3, 10
        fields.append(_options('aspect_ratio', ratios + ' 9:19.5 19.5:9 9:20 20:9 1:2 2:1 5:2 auto', 'auto'))
    elif model == 'grok-imagine-image-2.0-特惠':
        images, count = 5, 5
        levels = None
        fields = [_options('size', '1024x1024 1920x1080 2048x2048 720x1280 2560x1440 1080x1920 1440x2560 1536x1024 1024x1536')]
    elif model == 'seedream-5.0':
        images = 8
        fields.append(_options('size', ratios))
    elif model in {'seedream-5.0-pro-官转', 'seedream-5.5-官转'}:
        images, count = 14, 16
        levels = '1K 1.5K 2K'
    elif model == 'seedream-5.5-3K-官转':
        levels, default = '1K 1.5K 2K 3K', '2K'
        fields.append(_options('size', ratios))
    elif model == 'seedream-5.5-稳定':
        levels = '1k 1.5k 2k'
        fields.append(_options('aspect_ratio', ratios + ' 5:4 4:5 9:21 auto'))
    elif model == 'seedream-5.5-高速':
        fields.append(_options('size', ratios + ' auto', 'auto'))
    else:
        return None
    if levels:
        fields.append(_options('resolution', levels, default))
    fields.extend([dict(name='images', max_items=images), dict(name='n', max=count)])
    return dict(modality='image', parameters=fields, image_edit_endpoint=edit)
