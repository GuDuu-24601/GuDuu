# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded inline-image wire format; no external URL fetching."""
import base64,re

MAX_ATTACHMENTS = 9
# Nine bounded image parts plus prompt/history and JSON overhead.
MAX_MULTIMODAL_BYTES = 52_000_000

def vision_model(model):
 return bool(re.match(r'^(?:google/)?(?:gemini-|gpt-4o(?:-|$)|gpt-4\.1(?:-|$)|gpt-5(?:[.-]|$)|gpt-6(?:[.-]|$)|claude-)',model.lower()))

def clean_content(content,*,images_allowed):
 if type(content) is str and len(content)<=32000:return content
 if not images_allowed or type(content)!=list or not 2<=len(content)<=MAX_ATTACHMENTS+1:raise ValueError()
 first=content[0]
 if type(first)!=dict or set(first)!={'type','text'} or first['type']!='text' or type(first['text'])!=str or len(first['text'])>16000:raise ValueError()
 result=[first]
 for part in content[1:]:
  if type(part)!=dict or set(part)!={'type','image_url'} or part['type']!='image_url':raise ValueError()
  image=part['image_url']
  if type(image)!=dict or set(image)!={'url','detail'} or image['detail'] not in ('low','high') or type(image['url'])!=str or len(image['url'])>5600000:raise ValueError()
  url=image['url']
  if url.startswith('data:video/mp4;base64,') or url.startswith('data:video/quicktime;base64,'):
   from video_attachment import inspect
   data=base64.b64decode(url.split(',',1)[1],validate=True)
   meta=inspect(data)
   if not url.startswith('data:'+meta['mime_type']+';base64,'):raise ValueError()
  else:
   if not url.startswith('data:image/jpeg;base64,') or len(url)>1400000:raise ValueError()
   data=base64.b64decode(url.split(',',1)[1],validate=True)
   if not data.startswith(b'\xff\xd8') or len(data)>1024*1024:raise ValueError()
  result.append(part)
 return result


def video_model(model):
 return bool(re.fullmatch(r'(?:google/)?gemini-(?:[234][a-z0-9.-]*)',model.lower())) and not any(x in model.lower() for x in ('image','tts','embedding','live','robotics'))

def has_video(content):
 return type(content) is list and any(p.get('type')=='image_url' and p.get('image_url',{}).get('url','').startswith('data:video/') for p in content if type(p) is dict)
