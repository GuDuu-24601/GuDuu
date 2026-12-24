# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One-shot opaque pixel masking, no OCR or automatic sensitive-region claims."""
import base64
import io
import json
from pathlib import Path
import resource
import sys


def mask(raw,regions):
    from PIL import Image,ImageOps,ImageDraw
    if not 0<len(raw)<=4_000_000 or type(regions) is not list or not 1<=len(regions)<=64:raise ValueError('INVALID_MEDIA')
    with Image.open(io.BytesIO(raw)) as source:
        if source.format not in ('PNG','JPEG','WEBP') or getattr(source,'n_frames',1)!=1 or not 0<source.width*source.height<=4_000_000:raise ValueError('INVALID_MEDIA')
        rgba=ImageOps.exif_transpose(source).convert('RGBA')
        oriented=Image.alpha_composite(Image.new('RGBA',rgba.size,(255,255,255,255)),rgba).convert('RGB')
        # Copy pixels into a fresh object so EXIF/ICC/XMP/comments cannot survive.
        image=Image.frombytes('RGB',oriented.size,oriented.tobytes());draw=ImageDraw.Draw(image)
        for box in regions:
            if type(box) is not list or len(box)!=4 or any(type(n) is not int for n in box):raise ValueError('INVALID_REGION')
            x0,y0,x1,y1=box
            if not (0<=x0<x1<=image.width and 0<=y0<y1<=image.height):raise ValueError('INVALID_REGION')
            draw.rectangle((x0,y0,x1-1,y1-1),fill=(0,0,0))
        out=io.BytesIO();image.save(out,format='PNG');data=out.getvalue()
        if len(data)>4_000_000:raise ValueError('MEDIA_TOO_LARGE')
        return data,image.width,image.height

if __name__=='__main__':
    try:
        import converter_sandbox
        directory=Path(sys.argv[1]);converter_sandbox.isolate(directory)
        resource.setrlimit(resource.RLIMIT_NOFILE,(64,64));resource.setrlimit(resource.RLIMIT_CORE,(0,0))
        resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,)*2);resource.setrlimit(resource.RLIMIT_CPU,(8,8));resource.setrlimit(resource.RLIMIT_FSIZE,(6_000_000,)*2)
        request=json.loads((directory/'request.json').read_text())
        raw=base64.b64decode(request['image'],validate=True);data,w,h=mask(raw,request['regions'])
        (directory/'result.png').write_bytes(data);print(json.dumps({'width':w,'height':h}))
    except Exception:
        print(json.dumps({'error':'MEDIA_ISOLATED_CONVERSION_FAILED'}));sys.exit(1)
