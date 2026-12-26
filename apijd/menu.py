"""Build the APIJD channels and the BeefTV v3 request mappings."""
import re
import audio_providers
import video_caps
import mj
from rates import rate
from apijd_config import current, PORT

BASE = f'http://127.0.0.1:{PORT}'
PRODUCT = {
    'nano-banana-3': '透明背景，适合商品抠图和合成',
    'gpt-image-2.6-flare': '透明背景，适合商品主图',
    'gpt-image-2.6-稳定': '参考图编辑，适合商品精修',
    'seedream-5.0-pro-官转': '多参考图，适合商品组合图',
    'seedream-5.5-官转': '多参考图，适合商品场景合成',
    'seedream-5.5-高速': '透明背景，适合商品主图',
}
RECAST = {'video-recast-线路七', 'video-recast-lite-线路七'}
TOOLS = {'kling-v2.6-motion-control','视频超分','动作迁移','relayvsr-高质量超分'} | RECAST
GROUPS = {
    'product': ('商品图','image'), 'image': ('通用生图','image'), 'mj': ('MJ 组图','image'),
    'upscale': ('图片超分','image'), 'seconds': ('视频按秒','video'),
    'clip': ('视频按次','video'), 'tools': ('视频处理','video'), 'voice': ('配音','audio'),
    'music': ('音乐','audio'),
}


def group_of(kind, model):
    if kind == 'image':
        if model.startswith('relayvsr-图片超分-'):
            return 'upscale'
        if model in mj.MODELS:
            return 'mj'
        return 'product' if model in PRODUCT else 'image'
    if kind == 'video':
        if model in TOOLS:
            return 'tools'
        return {'次':'clip','秒':'seconds'}[rate(model)['unit']]
    return 'music' if model in audio_providers.MUSIC + audio_providers.LYRICS else 'voice'


def menu_name(model, kind):
    name = model
    if model in RECAST:
        name = '原片物体替换' + (' Lite' if 'lite' in model else '') + '·线七'
    if kind == 'image':
        name = name.replace('gpt-image-', 'GPT ').replace('grok-imagine-image','Grok 图').replace('nano-banana-', 'Banana ').replace('seedream-', 'Seedream ').replace('gemini-', 'Gemini ').replace('-image','').replace('1k2k4k','超分').replace('Midjourney','MJ').replace('-flash',' Flash').replace('-lite',' Lite')
    if kind == 'video':
        name = name.replace('grok-imagine-video','Grok').replace('kling-v2.6-motion-control','可灵 2.6 动作控制').replace('kling-v','可灵 ').replace('kling-', '可灵 ').replace('gemini-omni-', 'Omni ').replace('relayvsr-','Relay ')
    if kind == 'audio':
        name = name.replace('gemini-3.8-flash-tts','Gemini 3.8 TTS').replace('minimax-music-', 'MiniMax ').replace('seed-audio-', 'Seed Audio ').replace('seed-tts-', 'Seed TTS ')
    name = re.sub(r'-线路([一二三四五六七八九十]+)$', r'·线\1', name)
    return f"{rate(model)['label']} {name}"


def model_profile(model, kind):
    if kind == 'image':
        import image_wire
        profile = image_wire.profile(model)
        profile['protocol'] = 'custom-apijd-image'
    elif kind == 'video':
        profile = video_caps.profile(model)
        profile['protocol'] = 'custom-apijd-video'
    else:
        profile = audio_providers.profile(model)
    hint = PRODUCT.get(model, '')
    if kind == 'video' and model not in TOOLS:
        video = profile['capabilityConfig']['video']
        if 'reference_to_video' in video['operations'] and video['references'].get('maxImages',0) >= 2:
            hint = '可用多张商品参考图制作展示视频'
        elif 'image_to_video' in video['operations']:
            hint = '可将商品图用作首帧'
    if model in RECAST:
        hint = '物体替换，原片与参考图片必填。时长和比例跟随原视频'
    if model.startswith('relayvsr-图片超分-'):
        hint = '需一张原图，支持 PNG、JPG、WebP'
    if model == audio_providers.SEED:
        hint = '配音参考素材需要可公开访问的链接'
    if model in audio_providers.LYRICS:
        hint = '提示词填写歌词，附加说明填写曲风'
    details = rate(model)['details']
    if hint:
        details += hint + '。'
    profile.update(model=model, capability=kind, displayName=menu_name(model,kind), description=details+' 型号 '+model)
    return profile


def channels():
    entries = []
    ids = current().ids
    for group,(name,kind) in GROUPS.items():
        models = [m for m in ids[kind] if group_of(kind, m) == group]
        if not models:
            continue
        models.sort(key=lambda m: (rate(m)['sort'], m.casefold()))
        profiles = [model_profile(m, kind) for m in models]
        if len({p['displayName'] for p in profiles}) != len(models):
            raise ValueError('同组模型显示名称重复，请检查型号')
        entries.append(dict(id='apijd-'+group, name='APIJD · '+name, apiFormat='openai', baseUrl=BASE+'/'+group+'/v1', enabled=True, models=models, modelProfiles=profiles))
    return entries


def ref(path):
    return {'$ref':path}


def optional(path):
    return {'$omitEmpty': ref(path)}


def media_array(key, value):
    return {'$omitEmpty':{'$map':{'from':{'$sortByOrder':ref('request.'+key)},'as':'media','in':value}}}


def provider(kind):
    models = current().ids[kind]
    image = kind == 'image'
    fields = {'model':'string', 'prompt':'string', 'images':'media[]', 'aspectRatio':'string'}
    body = {'model':ref('request.model'), 'prompt':ref('request.prompt')}
    response = {
        'status':ref('response.status'), 'taskId':{'$coalesce':[ref('response.id'),ref('taskId')]},
        'errorPaths':['error.code'], 'messagePaths':['error.message','message'],
        'message':{'$coalesce':[ref('response.error.message'), ref('response.message')]}, 'resultEphemeral':True,
    }
    if image:
        fields.update(imageCount='integer',quality='string',providerOptions='object')
        body.update(n={'$if':{'condition':{'$gt':[ref('request.imageCount'),0]},'then':ref('request.imageCount'),'else':1}},
                    size=optional('request.aspectRatio'),resolution=optional('request.quality'),
                    images=media_array('images',ref('media.value')),
                    transparent={'$eq':[ref('request.extra.transparentBackground'),'true']},
                    output_format={'$omitEmpty':{'$coalesce':[ref('request.providerOptions.custom-apijd-image.output_format'),ref('request.extra.outputFormat')]}})
        response['images'] = {'$map':{'from':ref('response.data'),'as':'item','in':{
            'url':optional('item.url'), 'dataUrl':{'$if':{'condition':ref('item.b64_json'),'then':{'$concat':['data:image/png;base64,',ref('item.b64_json')]},'else':None}},
        }}}
        create_path, poll_path = '/images/generations', '/images/tasks/{{taskId}}'
    else:
        fields.update(operation='string',duration='integer',resolution='string',generateAudio='boolean',videos='media[]',audios='media[]')
        body.update(operation=optional('request.operation'), duration=ref('request.duration'), ratio=optional('request.aspectRatio'),
                    resolution=optional('request.resolution'), generate_audio=ref('request.generateAudio'),
                    images=media_array('images', {'url':ref('media.value'), 'role':optional('media.role')}),
                    videos=media_array('videos', {'url':ref('media.value'), 'durationMs':optional('media.metadata.durationMs')}),
                    audios=media_array('audios', {'url':ref('media.value')}))
        response['videos'] = ref('response.video_url')
        create_path, poll_path = '/videos', '/videos/{{taskId}}'
    params = [{'name':k,'type':v,'required':k=='model' or (image and k=='prompt')} for k,v in fields.items()]
    params[0]['values'] = models
    obj = {
        'id':'custom-apijd-'+kind, 'label':'APIJD · '+('图片' if image else '视频'), 'capabilities':[kind],
        'baseUrl':BASE+'/v1', 'scopes':['user.custom-channel','canvas','creation','agent'],
        'auth':{'type':'bearer','field':'apiKey'},'mediaTransport':{k:'inline' for k in (['image'] if image else ['image','video','audio'])},
        'parameters':params, 'validations':[{'assert':{'$in':[ref('request.model'),models]},'message':'请选择本组内的 APIJD 模型。'}],
        'create':{'method':'POST','path':create_path,'contentType':'application/json','body':body},
        'poll':{'method':'GET','path':poll_path}, 'response':response,
    }
    if not image:
        obj['result'] = {'method':'GET','path':poll_path+'/content','headers':{'Accept':'video/mp4'}}
    return obj


def manifest():
    ids = current().ids
    providers = [provider(kind) for kind in ('image','video') if ids[kind]]
    providers.extend(audio_providers.providers(ids['audio']))
    return {'apiVersion':'beeftv.plugin/v3', 'id':'custom-apijd-media','name':'APIJD 图片、视频与音频', 'version':'1.1.0',
            'description':'APIJD 图片及视频参数映射、参考素材上传与音频任务查询。',
            'permissions':['generation.run'],'configuration':{'fields':[{'name':'apiKey','type':'secret','label':'本机渠道密钥','required':True}]},
            'contributes':{'providers':providers}}
