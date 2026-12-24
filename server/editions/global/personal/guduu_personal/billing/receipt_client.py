# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Node-side trusted receipt lookup. Kept out of receipt_evidence so the shared
protocol wheel stays free of node-only modules such as privacy_http."""
import json
from pathlib import Path
import time
import uuid

from guduu_personal.privacy import privacy_http as httpx
from platform_endpoint import approved_endpoint
from receipt_evidence import AUDIENCE, EvidenceError, digest, token, verify_receipt


class ReceiptClient:
    def __init__(self,config_path):self.config_path=Path(config_path)
    def observation(self,actor,attempt):
        try:
            if self.config_path.is_symlink() or self.config_path.stat().st_mode&0o077:raise EvidenceError('UNAVAILABLE')
            cfg=json.loads(self.config_path.read_text());endpoint=cfg['endpoint']
            if cfg.get('receipt_evidence') is not True or not approved_endpoint(endpoint):raise EvidenceError('NOT_ENABLED')
            key=bytes.fromhex(cfg['secret']);nonce=uuid.uuid4().hex
            claims={'audience':AUDIENCE,'issued':int(time.time()),'actor':actor,'attempt':attempt,'nonce':nonce}
            with httpx.Client(timeout=8,trust_env=False,follow_redirects=False) as client:
                with client.stream('POST',endpoint+'/receipt',headers={'Authorization':'Bearer '+token(key,'lookup',claims)},json={}) as response:
                    if response.status_code!=200:raise EvidenceError('RECEIPT_UNAVAILABLE')
                    raw=bytearray()
                    for chunk in response.iter_bytes():
                        raw.extend(chunk)
                        if len(raw)>16000:raise EvidenceError('INVALID_RECEIPT')
            reply=json.loads(raw)
            if type(reply) is not dict or reply.get('nonce')!=nonce:raise EvidenceError('INVALID_RECEIPT')
            doc=verify_receipt(key,reply['envelope'],actor,attempt)
            if type(doc.get("usage")) is not dict:
                raise EvidenceError("INVALID_RECEIPT")
            return doc
        except (OSError,ValueError,TypeError,KeyError,httpx.HTTPError):raise EvidenceError('TRUSTED_RECEIPT_UNAVAILABLE') from None

    def __call__(self, actor, attempt):
        doc = self.observation(actor, attempt)
        return {'usage':doc['usage'],'evidence_ref':doc['event'],'evidence_sha256':digest(doc),
                'model':doc['binding']['model'],'rate_revision':doc['binding']['rate_revision'],
                'attestation':doc['attestation']}
