# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Explicit operator opt-in for verified email on selected confidential clients.

The separate file preserves the existing federation worker configuration. All
ordinary peer clients remain profile-only. No browser parameter enables email.
"""
from dataclasses import dataclass,replace
import json
import os
from guduu_editions.files import read_operator_file
from .settings import ClientRegistration,SettingsError


@dataclass(frozen=True,repr=False)
class EmailScopeClient(ClientRegistration):
    allow_email_scope: bool = True


def apply_email_scope(federation, config_path):
    if not config_path or not os.path.lexists(config_path+'.email-scopes'):
        return federation
    try:
        value=json.loads(read_operator_file(config_path+'.email-scopes',max_bytes=4096))
        if type(value) is not list or len(value)>16: raise ValueError()
        selected=set()
        for item in value:
            if type(item) is not dict or set(item)!={'client_id','redirect_uri'}: raise ValueError()
            matches=[c for c in federation.clients if c.client_id==item['client_id'] and c.redirect_uris==(item['redirect_uri'],)]
            if len(matches)!=1 or item['client_id'] in selected: raise ValueError()
            selected.add(item['client_id'])
        return replace(federation,clients=tuple(EmailScopeClient(c.client_id,c.client_secret_sha256,c.redirect_uris) if c.client_id in selected else c for c in federation.clients))
    except (ValueError,TypeError,KeyError):
        raise SettingsError('Invalid explicit OIDC email scope configuration') from None
