# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Export owned generated Office bytes, storing a separate encrypted PDF derivative."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
from guduu_personal.files.file_bundle import selected


def projection(doc, status):
    item = doc.get('exported_pdf') if status == 'succeeded' else None
    return {k: item[k] for k in ('name', 'format', 'size', 'digest')} if item else None


def convert(raw, kind):
    from guduu_personal.office import office_broker_client
    if office_broker_client.configured():
        return base64.b64decode(office_broker_client.convert(raw,kind)['data'],validate=True)
    # The external converter is not inside the HTTP gateway or a network sandbox.
    from guduu_personal.privacy import privacy_boundary
    privacy_boundary.deny_unreviewable()
    # Cross-worker bound; no duplicate unbounded Office processes on the service.
    with open('/tmp/guduu-office-pdf.lock', 'a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('PDF_EXPORT_BUSY') from None
        with tempfile.TemporaryDirectory(prefix='guduu-pdf-') as tmp:
            directory = Path(tmp)
            (directory / ('source.' + kind)).write_bytes(raw)
            worker = (Path(__file__).resolve().parents[2] / 'office_pdf_worker.py')
            env = {'PATH': '/usr/bin:/bin', 'HOME': tmp, 'TMPDIR': tmp, 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8', 'SAL_USE_VCLPLUGIN': 'svp'}
            proc = subprocess.Popen([sys.executable, str(worker), tmp, kind], env=env, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
            try:
                stdout, _ = proc.communicate(timeout=40)
                result = json.loads(stdout)
                if proc.returncode or 'pages' not in result:
                    raise RuntimeError(result.get('error') if result.get('error') in ('PDF_EXPORT_LAYOUT','PDF_EXPORT_FORMULA') else 'PDF_EXPORT_FAILED')
                data = (directory / 'source.pdf').read_bytes()
                if not data.startswith(b'%PDF-') or not 0 < len(data) <= 4000000:
                    raise RuntimeError('PDF_EXPORT_FAILED')
                return data
            except (subprocess.TimeoutExpired, ValueError, OSError):
                raise RuntimeError('PDF_EXPORT_FAILED') from None
            finally:
                # Also removes any converter child still running after worker exit.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()


def export(api, actor, body):
    if set(body) not in ({'action', 'revision', 'thread', 'turn'}, {'action', 'revision', 'thread', 'turn', 'file_index'}) or not all(type(body[k]) == str and re.fullmatch('[a-f0-9]{32}', body[k]) for k in ('thread', 'turn')):
        raise api.Rejected('INVALID_REQUEST')
    def owned(c):
        a = api.account(c, actor)
        if a['revision'] != body['revision'] or a['thread'] != body['thread']:
            raise api.Rejected('CHANGED', 409)
        row = c.execute('SELECT document,status FROM turns WHERE actor=? AND thread=? AND id=?', (actor, body['thread'], body['turn'])).fetchone()
        if not row or row['status'] != 'succeeded':
            raise api.Rejected('FILE_UNAVAILABLE', 404)
        doc = api.unseal(actor, body['turn'], row['document'])
        item = selected(doc, body).get('generated_file')
        if not item or item.get('format') not in ('docx', 'pptx', 'xlsx') or item.get('encoding') != 'base64':
            raise api.Rejected('FILE_UNAVAILABLE', 404)
        return doc, item
    with api.database() as c:
        doc, item = owned(c)
        if selected(doc, body).get('exported_pdf'):
            return api.snapshot(c, actor)
        try:
            raw = base64.b64decode(item['content'], validate=True)
            if not 0 < len(raw) <= 4000000 or len(raw) != item['size'] or hashlib.sha256(raw).hexdigest() != item['digest']:
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            raise api.Rejected('FILE_UNAVAILABLE', 404) from None
        digest = item['digest']
    try:
        data = convert(raw, item['format'])
    except (RuntimeError, OSError) as exc:
        raise api.Rejected(str(exc) if str(exc) in ('PDF_EXPORT_BUSY','PDF_EXPORT_LAYOUT','PDF_EXPORT_FORMULA') else 'PDF_EXPORT_FAILED', 503) from None
    if api.identify() != actor:
        raise api.Rejected('LOGIN_REQUIRED', 401)
    with api.database() as c:
        # Recheck current account/thread and merge latest document, never stale writeback.
        doc, item = owned(c)
        if item['digest'] != digest:
            raise api.Rejected('CHANGED', 409)
        target = selected(doc, body)
        if not target.get('exported_pdf'):
            target['exported_pdf'] = {'name': item['name'].rsplit('.', 1)[0] + '.pdf', 'format': 'pdf', 'encoding': 'base64', 'content': base64.b64encode(data).decode('ascii'), 'size': len(data), 'digest': hashlib.sha256(data).hexdigest()}
            c.execute('UPDATE turns SET document=? WHERE actor=? AND thread=? AND id=? AND status=?', (api.seal(actor, body['turn'], doc), actor, body['thread'], body['turn'], 'succeeded'))
        return api.snapshot(c, actor)
