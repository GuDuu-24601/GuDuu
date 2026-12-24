# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded local audio/video redaction. Run only in the isolated operator image.

PCM WAV supports exact sample muting. MP4 supports full-duration opaque boxes
and ALWAYS removes audio. No transcription, face detection, or send permission.
"""
import base64
import hashlib
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import wave


def intervals(value, duration):
    if type(value) is not list or not 1 <= len(value) <= 64:raise ValueError('INVALID_INTERVAL')
    for pair in value:
        if type(pair) is not list or len(pair)!=2 or any(type(n) not in (int,float) or not math.isfinite(n) for n in pair):raise ValueError('INVALID_INTERVAL')
        if not 0<=pair[0]<pair[1]<=duration:raise ValueError('INVALID_INTERVAL')
    return value


def mute(raw, spans):
    with wave.open(io.BytesIO(raw),'rb') as source:
        channels=source.getnchannels();width=source.getsampwidth();rate=source.getframerate();frames=source.getnframes()
        if channels not in (1,2) or width!=2 or not 8000<=rate<=48000 or not 0<frames<=rate*30 or source.getcomptype()!='NONE':raise ValueError('UNSUPPORTED_AUDIO')
        pcm=bytearray(source.readframes(frames))
        if len(pcm)!=frames*channels*width:raise ValueError('INVALID_AUDIO')
    for start,end in intervals(spans,frames/rate):
        first=math.floor(start*rate)*channels*width;last=min(frames,math.ceil(end*rate))*channels*width
        pcm[first:last]=bytes(last-first)
    output=io.BytesIO()
    with wave.open(output,'wb') as target:
        target.setnchannels(channels);target.setsampwidth(width);target.setframerate(rate);target.writeframes(pcm)
    return output.getvalue(),{'duration':frames/rate,'channels':channels,'sample_rate':rate,'method':'pcm_interval_silence','mime':'audio/wav'}


def probe(path):
    result=subprocess.run(['/usr/bin/ffprobe','-v','error','-protocol_whitelist','file','-show_streams','-show_format','-of','json',str(path)],capture_output=True,timeout=12,check=True)
    if len(result.stdout)>64000:raise ValueError('INVALID_VIDEO')
    return json.loads(result.stdout)


def video(raw, boxes):
    if type(boxes) is not list or not 1<=len(boxes)<=32:raise ValueError('INVALID_REGION')
    if len(raw)<12 or raw[4:8]!=b'ftyp':raise ValueError('UNSUPPORTED_VIDEO')
    with tempfile.TemporaryDirectory(prefix='private-av-') as tmp:
        source=Path(tmp)/'source.mp4';target=Path(tmp)/'result.mp4';source.write_bytes(raw)
        info=probe(source);streams=info['streams'];videos=[s for s in streams if s.get('codec_type')=='video']
        if len(videos)!=1 or any(s.get('codec_type') not in ('video','audio') for s in streams):raise ValueError('UNSUPPORTED_VIDEO')
        stream=videos[0];w=stream['width'];h=stream['height'];duration=float(info['format']['duration'])
        if stream.get('codec_name')!='h264' or stream.get('disposition',{}).get('attached_pic') or stream.get('side_data_list') or not 0<w<=1280 or not 0<h<=720 or w%2 or h%2 or not 0<duration<=30:raise ValueError('UNSUPPORTED_VIDEO')
        filters=[]
        for box in boxes:
            if type(box) is not list or len(box)!=4 or any(type(n) is not int for n in box):raise ValueError('INVALID_REGION')
            x0,y0,x1,y1=box
            if not 0<=x0<x1<=w or not 0<=y0<y1<=h:raise ValueError('INVALID_REGION')
            # Round out to chroma blocks: never leave a sensitive edge exposed.
            x0=x0//2*2;y0=y0//2*2;x1=min(w,(x1+1)//2*2);y1=min(h,(y1+1)//2*2)
            filters.append(f'drawbox=x={x0}:y={y0}:w={x1-x0}:h={y1-y0}:color=black:t=fill')
        command=['/usr/bin/ffmpeg','-v','error','-nostdin','-threads','1','-protocol_whitelist','file','-noautorotate','-i',str(source),'-map','0:v:0','-an','-sn','-dn','-map_metadata','-1','-map_chapters','-1','-vf',','.join(filters),'-c:v','libx264','-threads','1','-preset','fast','-crf','18','-pix_fmt','yuv420p','-movflags','+faststart',str(target)]
        subprocess.run(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=40,check=True)
        if not 0<target.stat().st_size<=4_000_000:raise ValueError('MEDIA_TOO_LARGE')
        checked=probe(target)
        if len(checked['streams'])!=1 or checked['streams'][0].get('codec_type')!='video':raise ValueError('INVALID_OUTPUT')
        return target.read_bytes(),{'width':w,'height':h,'duration':duration,'method':'opaque_regions_all_frames_audio_removed','mime':'video/mp4'}


def transform(body):
    if type(body) is not dict or set(body)!={'format','data','edits'} or body['format'] not in ('wav','mp4'):raise ValueError('INVALID_REQUEST')
    raw=base64.b64decode(body['data'],validate=True)
    if not 0<len(raw)<=4_000_000:raise ValueError('MEDIA_TOO_LARGE')
    output,info=mute(raw,body['edits']) if body['format']=='wav' else video(raw,body['edits'])
    if not 0<len(output)<=4_000_000:raise ValueError('MEDIA_TOO_LARGE')
    return {**info,'format':body['format'],'data':base64.b64encode(output).decode(),'size':len(output),'digest':hashlib.sha256(output).hexdigest(),'source_digest':hashlib.sha256(raw).hexdigest(),'automatic_detection':False,'external_send_permit':False}


if __name__=='__main__':
    try:
        raw=sys.stdin.buffer.read(5_500_001)
        if len(raw)>5_500_000:raise ValueError()
        print(json.dumps(transform(json.loads(raw))))
    except Exception:
        print(json.dumps({'error':'MEDIA_ISOLATED_JOB_FAILED'}));sys.exit(1)
