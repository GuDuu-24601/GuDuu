# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Public web-node navigation only; never discover servers or forward credentials."""
from urllib.parse import urlsplit
import ipaddress
import re


def node_destination(value: str, *, signup: bool = False) -> str:
    value = value.strip()
    if not value or len(value) > 2048 or re.search(r"[\s\\]", value):
        raise ValueError("請輸入有效的 HTTPS 節點域名")
    if "://" not in value:
        value = "https://" + value
    try:
        url = urlsplit(value)
        host = (url.hostname or "").encode("idna").decode("ascii").lower()
        port = url.port
        if url.scheme != "https" or not host or url.username is not None or url.password is not None or url.query or url.fragment or url.path not in ("", "/", "/login", "/signup"):
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in host.split(".")):
                raise ValueError
        authority = f"[{host}]" if ":" in host else host
        if port is not None and port != 443:
            authority += f":{port}"
        return f"https://{authority}/" + ("signup" if signup else "login")
    except (ValueError, UnicodeError):
        raise ValueError("請輸入節點的 HTTPS 網頁域名，不要包含帳號、參數或其他路徑") from None
