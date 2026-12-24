# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded ISO-BMFF video inspection. No execution, URL resolution or media fetch."""
import base64, struct
MAX_BYTES = 4 * 1024 * 1024
MAX_SECONDS = 60

def boxes(raw, start=0, end=None):
    end = len(raw) if end is None else end
    count = 0
    while start < end:
        if end-start < 8 or count >= 4096: raise ValueError('invalid')
        size, kind = struct.unpack_from('>I4s', raw, start); header=8
        if size == 1:
            if end-start < 16: raise ValueError('invalid')
            size=struct.unpack_from('>Q',raw,start+8)[0];header=16
        if size == 0: size=end-start
        if size < header or start+size > end: raise ValueError('invalid')
        yield kind, start+header, start+size
        start+=size;count+=1

def inspect(raw):
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_BYTES: raise ValueError('invalid')
    root=list(boxes(raw)); kinds=[x[0] for x in root]
    if kinds.count(b'ftyp')!=1 or kinds.count(b'moov')!=1 or b'mdat' not in kinds or b'moof' in kinds: raise ValueError('invalid')
    ftyp=next(raw[a:b] for k,a,b in root if k==b'ftyp')
    if len(ftyp)<8 or len(ftyp)%4: raise ValueError('invalid')
    brands=[ftyp[:4]]+[ftyp[i:i+4] for i in range(8,len(ftyp),4)]
    if not set(brands)&{b'isom',b'iso2',b'mp41',b'mp42',b'avc1',b'qt  ',b'M4V '}: raise ValueError('invalid')
    moov=next((a,b) for k,a,b in root if k==b'moov');duration=None;video=False;audio=False
    for k,a,b in boxes(raw,*moov):
        if k==b'mvhd':
            if duration is not None or b-a<20: raise ValueError('invalid')
            version=raw[a]
            if version==0: scale,ticks=struct.unpack_from('>II',raw,a+12)
            elif version==1 and b-a>=32: scale,ticks=struct.unpack_from('>IQ',raw,a+20)
            else: raise ValueError('invalid')
            if not scale or not ticks: raise ValueError('invalid')
            duration=ticks/scale
        if k==b'trak':
            for mk,ma,mb in boxes(raw,a,b):
                if mk!=b'mdia': continue
                for hk,ha,hb in boxes(raw,ma,mb):
                    if hk==b'hdlr' and hb-ha>=12:
                        video |= raw[ha+8:ha+12]==b'vide'
                        audio |= raw[ha+8:ha+12]==b'soun'
    if not video or duration is None: raise ValueError('invalid')
    if not 0<duration<=MAX_SECONDS: raise ValueError('video_duration')
    return {'kind':'video','mime_type':'video/quicktime' if ftyp[:4]==b'qt  ' else 'video/mp4','duration_seconds':round(duration,3),'has_audio':audio}

def read(raw):
    result=inspect(raw)
    result['video']='data:'+result['mime_type']+';base64,'+base64.b64encode(raw).decode('ascii')
    return result
