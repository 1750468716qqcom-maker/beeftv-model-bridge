"""APIJD local adapter for BeefTV. Each channel is limited to its own models and routes."""
from pathlib import Path
import asyncio
import base64
import binascii
import hmac
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit
import wave

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.concurrency import run_in_threadpool
from starlette.background import BackgroundTask

import mj
import video_wire
import image_wire
from apijd_config import directory, MAIN, IMAGES, PORT

JOB = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]{0,191}')
SIZE = {'image':25, 'audio':32, 'video':64}
MEDIA = re.compile(r'data:(image|video|audio)/([a-zA-Z0-9.+_-]+);base64')


def read_accounts():
    import win32crypt
    encrypted = (directory() / 'accounts.dpapi').read_bytes()
    return json.loads(win32crypt.CryptUnprotectData(encrypted, None, None, None, 1)[1])


def read_catalog():
    return json.loads((directory() / 'groups.json').read_text('utf8'))


def safe_id(value):
    if not isinstance(value,str) or not JOB.fullmatch(value):
        raise HTTPException(400, '无法识别任务号')
    return value


def validate_response(response):
    if response.is_success:
        return
    status = response.status_code
    reason = {400:'请核对模型参数和素材',401:'请核对该组授权',403:'该组无权使用此模型',402:'站内余额不足',
              404:'任务或接口不存在',413:'参考素材超过上传上限',415:'不支持此素材格式',422:'模型参数不匹配',429:'请稍后再试'}.get(status, '请在 APIJD 查看任务记录后再操作')
    raise HTTPException(status if status>=400 else 502,f'APIJD HTTP {status}，{reason}')


class Station:
    def __init__(self,accounts,transport=None):
        self.accounts = accounts
        self.transport = transport

    def client(self):
        return httpx.AsyncClient(timeout=httpx.Timeout(900,connect=20,write=180,pool=20),
                                 follow_redirects=False,transport=self.transport)

    def headers(self,kind):
        return {'Authorization':'Bearer '+self.accounts['keys'][kind]}

    async def submit(self,kind,method,path,body=None,content=None,mime=None):
        host = IMAGES if kind=='image' and path.startswith('/v1/images/') else MAIN
        headers = self.headers(kind)
        if mime:
            headers['Content-Type'] = mime
        async with self.client() as client:
            for attempt in range(3):
                try:
                    res = await client.request(method,host+path,headers=headers,json=body,content=content)
                    if method!='GET' or res.status_code not in (502,503,504) or attempt==2:
                        break
                except (httpx.ConnectError,httpx.ConnectTimeout):
                    # A connection failure precedes sending a generation request.
                    if attempt==2:
                        raise HTTPException(503,'连接 APIJD 失败，生成请求尚未送出。请检查网络。') from None
                except (httpx.ReadError,httpx.ReadTimeout,httpx.RemoteProtocolError):
                    # Never replay a POST once the server may have received it.
                    if method!='GET' or attempt==2:
                        raise
                await asyncio.sleep(0.5 * (attempt+1))
        validate_response(res)
        try:
            result = res.json()
        except ValueError:
            raise HTTPException(502,'APIJD 返回了无法解析的响应，请先核对站内任务记录') from None
        if not isinstance(result,dict):
            raise HTTPException(502,'APIJD 返回的任务格式异常')
        if result.get('error') or result.get('success') is False:
            raise HTTPException(502,'APIJD 返回任务失败，请查看站内任务记录')
        return result

    async def image(self,method,path,body=None):
        return await self.submit('image',method,path,body)

    async def upload(self,kind,value):
        if mj._https_url(value):
            return value
        mime,data = decode_media(kind,value)
        result = await self.submit('video','POST','/video-assets/upload',content=data,mime=mime)
        url = result.get('url')
        if not mj._https_url(url) or not url.startswith(MAIN+'/video-assets/'):
            raise HTTPException(502,'站方没有返回可用的参考素材地址')
        return url

    async def binary(self,kind,path):
        client = self.client()
        headers = self.headers(kind)
        headers['Accept'] = 'audio/*' if kind=='audio' else 'video/mp4'
        try:
            res = await client.send(client.build_request('GET', MAIN+path,headers=headers),stream=True)
            if res.is_redirect:
                url = mj._https_url(res.headers.get('location'), MAIN)
                await res.aclose()
                if not url:
                    raise HTTPException(502,'站方未返回有效的下载地址')
                res = await client.send(client.build_request('GET',url,headers={'Accept':headers['Accept']}),stream=True)
            validate_response(res)
            mime = res.headers.get('content-type','').split(';')[0].lower()
            if mime in ('','application/octet-stream','binary/octet-stream'):
                mime = 'video/mp4' if kind=='video' else 'audio/mpeg'
            if not mime.startswith(kind+'/'):
                await res.aclose()
                raise HTTPException(502,'站方返回的文件类型与模型不符')
        except BaseException:
            await client.aclose()
            raise
        async def close():
            await res.aclose()
            await client.aclose()
        return StreamingResponse(res.aiter_bytes(),media_type=mime,background=BackgroundTask(close))


def decode_media(kind,value):
    header,_,raw = value.partition(',')
    match = MEDIA.fullmatch(header)
    if not match or match[1]!=kind:
        raise HTTPException(400,'请选择本地图片、视频、音频或公开 HTTPS 素材链接')
    limit = SIZE[kind] * 1024**2
    if len(raw)>4*((limit+2)//3):
        raise HTTPException(413,f'每份此类素材最多 {SIZE[kind]} MiB')
    try:
        data = base64.b64decode(raw,validate=True)
    except (ValueError,binascii.Error):
        raise HTTPException(400,'素材编码异常') from None
    if not data or len(data)>limit:
        raise HTTPException(400,'素材为空或过大')
    return header[5:-7],data


def source_duration(body):
    if body['model'] not in video_wire.REQUIRE_LENGTHS and body['model'] not in (
        '视频超分','relayvsr-高质量超分','kling-v2.6-motion-control','wan3.0-线路七'
    ):
        return
    videos = body.get('videos') or []
    if not isinstance(videos,list) or not videos or len(videos)>64:
        return
    missing = [v for v in videos if isinstance(v,dict) and not v.get('durationMs')
               and isinstance(v.get('url'),str) and v['url'].startswith('data:video/')]
    if not missing:
        return
    probe = shutil.which(os.environ.get('BTV_FFPROBE', 'ffprobe'))
    if not probe:
        return
    for video in missing:
        probe_duration(probe,video)


def probe_duration(probe,video):
    _,data = decode_media('video',video['url'])
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/'reference.mp4'
        path.write_bytes(data)
        try:
            out = subprocess.run([str(probe),'-v','error','-protocol_whitelist','file,pipe','-show_entries',
                                  'format=duration','-of','default=nw=1:nk=1',str(path)],capture_output=True,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),timeout=12)
            duration = float(out.stdout)
            if math.isfinite(duration) and duration>0:
                video['durationMs'] = round(duration*1000)
        except (ValueError,OSError,subprocess.TimeoutExpired):
            return


def video_result(result, task=None):
    data = result.get('data')
    content = {**result, **data} if isinstance(data,dict) else result
    identifier = task or content.get('task_id') or content.get('id') or content.get('taskId')
    state = str(content.get('status') or content.get('state') or '').lower()
    if state in ('fail','failed','failure','expired','error','cancelled','canceled','rejected'):
        return {'id':identifier, 'status':'failed','error':{'message':'APIJD 视频生成失败，请核对站方任务记录'}}
    records = [content,content.get('output'),content.get('result')]
    for key in ('outputs','videos','data'):
        if isinstance(content.get(key),list):
            records.extend(content[key])
    url = None
    for row in records:
        if not isinstance(row,dict) or row.get('kind',row.get('type')) in ('image','audio'):
            continue
        for key in ('content_url','video_url','videoUrl','url','r2_url'):
            url = mj._https_url(row.get(key),MAIN)
            if url:
                break
        if url:
            break
    complete = state in ('completed','success','succeeded','finished','done','successful') or (not state and url)
    if not identifier and not (url and complete):
        raise HTTPException(502,'未获得视频任务号，请先核对站方记录，避免重复扣费')
    reply = {'status':'completed' if complete else 'processing' if state in ('in_progress','processing','running') else 'queued'}
    if identifier:
        reply['id'] = safe_id(str(identifier))
    if complete and url and not (url.startswith(MAIN+'/v1/') and not urlsplit(url).query and identifier):
        reply['video_url'] = url
    return reply


def audio_result(result):
    for item in result.get('audio') or []:
        if not isinstance(item,dict) or not item.get('data_base64'):
            continue
        mime = item.get('mime_type') or item.get('mimeType') or ''
        if 'pcm' not in mime.lower() and 'l16' not in mime.lower():
            continue
        raw = base64.b64decode(item['data_base64'])
        if raw.startswith(b'RIFF'):
            continue
        rate = re.search(r'rate=(\d+)', mime)
        stream = io.BytesIO()
        with wave.open(stream,'wb') as writer:
            writer.setparams((1,2,int(rate[1]) if rate else 24000,0,'NONE','NONE'))
            writer.writeframes(raw)
        item.update(data_base64=base64.b64encode(stream.getvalue()).decode('ascii'),mime_type='audio/wav')
    return result


def create_app(accounts,groups,transport=None,ledger=None):
    api = FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    upstream = Station(accounts,transport)

    @api.middleware('http')
    async def authenticate(request:Request,call_next):
        if ledger is not None and request.url.path == '/member/ledger':
            return await call_next(request)
        if request.headers.get('host') not in ('127.0.0.1:17892','localhost:17892') or request.headers.get('origin'):
            return JSONResponse({'error':{'message':'仅接受本机 BeefTV 请求'}},403)
        if request.url.path!='/health':
            group = request.url.path.split('/')[1]
            if group not in groups or groups[group]['kind'] not in accounts['keys']:
                return JSONResponse({'error':{'message':'本地渠道未启用'}},404)
            token = accounts['tokens'].get(group)
            if not token or not hmac.compare_digest(request.headers.get('authorization','').encode(),('Bearer '+token).encode()):
                return JSONResponse({'error':{'message':'本地渠道授权无效'}},401)
        return await call_next(request)

    if ledger is not None:
        from member import desktop_routes
        desktop_routes(api, ledger=ledger)

    @api.exception_handler(HTTPException)
    async def error(request,exc):
        return JSONResponse({'error':{'message':str(exc.detail),'code':str(exc.status_code)}},exc.status_code)

    @api.exception_handler(httpx.HTTPError)
    async def disconnected(request,exc):
        return JSONResponse({'error':{'message':'连接 APIJD 中断，请先核对站内任务状态，避免重复提交'}},502)

    @api.get('/health')
    async def health():
        return {'service':'apijd-beeftv','version':2}

    def check(group,kind,body=None):
        entry = groups.get(group)
        if not entry or entry['kind']!=kind:
            raise HTTPException(404,'当前分组没有此接口')
        if body is not None and (not isinstance(body.get('model'), str) or body['model'] not in entry['models']):
            raise HTTPException(400,'请使用当前分组内的模型')

    @api.get('/{group}/v1/models')
    async def models(group:str):
        entry = groups[group]
        return {'object':'list','data':[
            {'id':model,'object':'model','type':entry['kind'],'owned_by':'APIJD',
             'display_name':spec['name'],'description':spec['description']}
            for model,spec in entry['models'].items()]}

    @api.post('/{group}/v1/images/generations')
    async def images(group:str,body:dict):
        check(group,'image',body)
        return await image_wire.create(upstream.image,body)

    @api.get('/{group}/v1/images/tasks/{task}')
    async def poll_image(group:str,task:str):
        check(group,'image')
        if group=='mj':
            return await mj.poll(upstream.image,task)
        raise HTTPException(400,'此图片模型采用同步交付')

    @api.post('/{group}/v1/videos')
    async def video(group:str,body:dict):
        check(group,'video',body)
        await run_in_threadpool(source_duration,body)
        payload = await video_wire.prepare(body,upstream.upload)
        return video_result(await upstream.submit('video','POST','/v1/videos',payload))

    @api.get('/{group}/v1/videos/{task}')
    async def poll_video(group:str,task:str):
        check(group,'video')
        return video_result(await upstream.submit('video','GET','/v1/videos/'+safe_id(task)),task)

    @api.get('/{group}/v1/videos/{task}/content')
    async def download_video(group:str,task:str):
        check(group,'video')
        return await upstream.binary('video',f'/v1/videos/{safe_id(task)}/content')

    @api.post('/{group}/v1/prompt-hubs-audio/v1/generate')
    async def audio(group:str,body:dict):
        check(group,'audio',body)
        if body['model'] in ('mureka-v8','ace-step-v1.5'):
            raise HTTPException(400,'该模型需要歌词接口')
        return audio_result(await upstream.submit('audio','POST','/prompt-hubs-audio/v1/generate',body))

    @api.post('/music/v1/responses')
    async def lyrics(body:dict):
        check('music','audio',body)
        if body['model'] not in ('mureka-v8','ace-step-v1.5'):
            raise HTTPException(400,'该模型需要音乐生成接口')
        return await upstream.submit('audio','POST','/v1/responses',body)

    @api.get('/voice/v1/prompt-hubs-audio/v1/tasks/{task}')
    async def poll_audio(task:str):
        return await upstream.submit('audio','GET','/prompt-hubs-audio/v1/tasks/'+safe_id(task))

    @api.get('/voice/v1/tasks/{task}/artifacts/audio-1/content')
    async def download_audio(task:str):
        return await upstream.binary('audio',f'/v1/tasks/{safe_id(task)}/artifacts/audio-1/content')

    return api


if __name__=='__main__':
    uvicorn.run(create_app(read_accounts(),read_catalog()),host='127.0.0.1',port=PORT,proxy_headers=False,
                log_config=None,access_log=False,log_level='critical')
