# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Account-owned avatar images; no organization credentials or remote image URLs."""
import base64
import hashlib
import io
import secrets
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageOps


def default_image():
    # Generate once, then persist the PNG with this personal account.
    palette = ['#b8d7ff', '#f5c9b0', '#f4d86a', '#c8e6d3', '#ded2f4']
    image = Image.new('RGB', (256, 256), secrets.choice(palette))
    draw = ImageDraw.Draw(image)
    offset = secrets.randbelow(17) - 8
    for x in (86, 170):
        draw.ellipse((x - 9, 91 + offset, x + 9, 113 + offset), fill='#29364d')
    draw.arc((84, 109, 172, 177), 0, 180, fill='#29364d', width=7)
    stream = io.BytesIO()
    image.save(stream, format='PNG')
    return base64.b64encode(stream.getvalue()).decode('ascii')


def normalize(value):
    if type(value) is not str or len(value) > 2800000:
        raise ValueError('INVALID_AVATAR')
    raw = base64.b64decode(value, validate=True)
    if not raw or len(raw) > 2 * 1024 * 1024:
        raise ValueError('INVALID_AVATAR')
    with Image.open(io.BytesIO(raw)) as image:
        if image.format not in ('PNG', 'JPEG', 'WEBP') or max(image.size) > 4096 or min(image.size) < 1:
            raise ValueError('INVALID_AVATAR')
        image.load()
        result = ImageOps.fit(ImageOps.exif_transpose(image).convert('RGBA'), (512, 512))
        stream = io.BytesIO()
        result.save(stream, format='PNG')
    if len(stream.getvalue()) > 2 * 1024 * 1024:
        raise ValueError('INVALID_AVATAR')
    return base64.b64encode(stream.getvalue()).decode('ascii')


def sync(app, actor, row, http):
    """Use the dedicated bot token, never the human's Matrix profile."""
    with app.database() as c:
        profile = app.account(c, actor)
        image = profile['avatar_png']
        digest = hashlib.sha256(image.encode()).hexdigest()
        media = profile.get('avatar_media', {})
    if media.get('digest') != digest:
        response = http.post(app.MATRIX + '/_matrix/media/v3/upload', content=base64.b64decode(image),
                             headers={'Content-Type': 'image/png'})
        response.raise_for_status()
        uri = response.json().get('content_uri', '')
        if not isinstance(uri, str) or not uri.startswith('mxc://'):
            raise ValueError('INVALID_MEDIA')
        media = {'digest': digest, 'uri': uri}
        with app.database() as c:
            current = app.account(c, actor)
            if current['avatar_png'] != image:
                return
            current['avatar_media'] = media
            app.save(c, actor, current)
    endpoint = app.MATRIX + '/_matrix/client/v3/profile/' + quote(row['user_id'], safe='') + '/avatar_url'
    response = http.get(endpoint)
    response.raise_for_status()
    if response.json().get('avatar_url') != media['uri']:
        http.put(endpoint, json={'avatar_url': media['uri']}).raise_for_status()
