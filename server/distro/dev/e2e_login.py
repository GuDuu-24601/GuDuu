#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""端到端驗證：Matrix 客戶端經 MAS 登錄（上游為 GuDuu Identity），得到 @guduu1… 用戶並收發一條消息。

只用標準庫，模擬瀏覽器跟隨跳轉與提交表單。前提：distro/dev 編排已啟動。
"""

from __future__ import annotations

import base64
import hashlib
import http.cookiejar
import json
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

SYNAPSE = "http://localhost:8008"
IDENTITY = "http://localhost:8090"
CLIENT_ID = "01JB0000000000000000000E2E"
REDIRECT_URI = "http://localhost:9999/callback"
CODES = Path(__file__).resolve().parent / ".state" / "codes.jsonl"
EMAIL = f"e2e-{secrets.token_hex(4)}@example.com"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_cookies = http.cookiejar.CookieJar()
_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_cookies), _NoRedirect())


class Response:
    def __init__(self, url: str, status: int, headers, body: bytes) -> None:
        self.url, self.status, self.headers, self.body = url, status, headers, body

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.body)


def request(method: str, url: str, *, data=None, headers=None, json_body=None) -> Response:
    body = None
    headers = dict(headers or {})
    if json_body is not None:
        body = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    elif data is not None:
        body = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with _opener.open(req, timeout=20) as resp:
            return Response(url, resp.status, resp.headers, resp.read())
    except urllib.error.HTTPError as err:
        return Response(url, err.code, err.headers, err.read())


class FormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.forms: list[dict] = []
        self.links: list[str] = []
        self._form = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self._form = {"action": a.get("action", ""), "method": (a.get("method") or "get").lower(), "fields": {}, "buttons": []}
            self.forms.append(self._form)
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif self._form is not None and tag == "input" and a.get("name"):
            kind = (a.get("type") or "text").lower()
            if kind == "submit":
                self._form["buttons"].append((a["name"], a.get("value", "")))
            elif kind not in ("checkbox", "radio") or "checked" in a:
                self._form["fields"][a["name"]] = a.get("value", "")
        elif self._form is not None and tag == "button":
            self._form["buttons"].append((a.get("name"), a.get("value", "")))

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None


def wait_ready() -> None:
    checks = [
        f"{IDENTITY}/.well-known/openid-configuration",
        "http://localhost:8080/health",
        f"{SYNAPSE}/_matrix/client/versions",
    ]
    deadline = time.time() + 180
    for url in checks:
        while True:
            try:
                if request("GET", url).status == 200:
                    break
            except OSError:
                pass
            if time.time() > deadline:
                raise SystemExit(f"服務未就緒：{url}")
            time.sleep(2)


def latest_code(email: str) -> str:
    for _ in range(20):
        lines = [json.loads(l) for l in CODES.read_text().splitlines() if l.strip()]
        codes = [l["code"] for l in lines if l["to"] == email]
        if codes:
            return codes[-1]
        time.sleep(0.5)
    raise SystemExit("未收到驗證碼")


def auth_metadata() -> dict:
    for path in ("/_matrix/client/v1/auth_metadata", "/_matrix/client/unstable/org.matrix.msc2965/auth_metadata"):
        resp = request("GET", SYNAPSE + path)
        if resp.status == 200:
            return resp.json()
    raise SystemExit("Synapse 未提供 MAS 認證元數據")


def browser_login(authorize_url: str) -> str:
    """跟隨跳轉、提交表單，直到回調到客戶端，返回授權碼。"""
    resp = request("GET", authorize_url)
    for step in range(30):
        if resp.status in (301, 302, 303, 307, 308):
            location = urllib.parse.urljoin(resp.url, resp.headers["Location"])
            if location.startswith(REDIRECT_URI):
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)
                if "code" not in query:
                    raise SystemExit(f"授權失敗：{query}")
                return query["code"][0]
            resp = request("GET", location)
            continue
        if resp.status != 200:
            raise SystemExit(f"第 {step} 步 {resp.url} 返回 {resp.status}：{resp.text[:800]}")
        path = urllib.parse.urlsplit(resp.url)
        parser = FormParser()
        parser.feed(resp.text)
        if resp.url.startswith(IDENTITY) and path.path == "/login":
            form = parser.forms[0]
            resp = request("POST", IDENTITY + "/login", data={**form["fields"], "email": EMAIL})
            continue
        if resp.url.startswith(IDENTITY) and path.path == "/login/verify":
            form = parser.forms[0]
            resp = request("POST", IDENTITY + "/login/verify", data={**form["fields"], "code": latest_code(EMAIL)})
            continue
        posts = [f for f in parser.forms if f["method"] == "post"]
        upstream = [l for l in parser.links if "/upstream/authorize/" in l]
        if not posts and upstream:
            resp = request("GET", urllib.parse.urljoin(resp.url, upstream[0]))
            continue
        if not posts:
            raise SystemExit(f"第 {step} 步 {resp.url} 無可提交的表單：{resp.text[:1500]}")
        form = next(
            (f for f in posts if not any((v or "").lower() in ("deny", "cancel") for _, v in f["buttons"])),
            posts[0],
        )
        data = dict(form["fields"])
        if path.path.endswith("/display-name") and "display_name" in data:
            data["display_name"] = "Standalone acceptance"
        for name, value in form["buttons"]:
            if name:
                data[name] = value
                break
        print(f"  提交 MAS 表單：{urllib.parse.urlsplit(resp.url).path} -> {form['action'] or '(same)'}")
        resp = request("POST", urllib.parse.urljoin(resp.url, form["action"] or resp.url), data=data)
    raise SystemExit("登錄流程步驟過多")


def main() -> int:
    wait_ready()
    meta = auth_metadata()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    device = "E2E" + secrets.token_hex(4).upper()
    scope = f"openid urn:matrix:client:api:* urn:matrix:client:device:{device}"
    authorize_url = meta["authorization_endpoint"] + "?" + urllib.parse.urlencode(
        dict(
            response_type="code",
            client_id=CLIENT_ID,
            redirect_uri=REDIRECT_URI,
            scope=scope,
            state=secrets.token_urlsafe(8),
            code_challenge=challenge,
            code_challenge_method="S256",
        )
    )
    print(f"登錄郵箱：{EMAIL}")
    code = browser_login(authorize_url)
    token = request(
        "POST",
        meta["token_endpoint"],
        data=dict(grant_type="authorization_code", code=code, redirect_uri=REDIRECT_URI, client_id=CLIENT_ID, code_verifier=verifier),
    )
    if token.status != 200:
        raise SystemExit(f"換取令牌失敗：{token.status} {token.text}")
    auth = {"Authorization": f"Bearer {token.json()['access_token']}"}

    whoami = request("GET", f"{SYNAPSE}/_matrix/client/v3/account/whoami", headers=auth).json()
    user_id = whoami.get("user_id", "")
    print(f"Matrix 用戶：{user_id}")
    localpart = user_id[1:].split(":", 1)[0]
    if not (user_id.endswith(":localhost") and localpart.startswith("guduu1") and len(localpart) == 44):
        raise SystemExit("用戶名不是 guduu 地址")

    room = request("POST", f"{SYNAPSE}/_matrix/client/v3/createRoom", headers=auth, json_body={"name": "e2e"}).json()["room_id"]
    txn = secrets.token_hex(8)
    text = f"hello from {localpart[:12]}"
    sent = request(
        "PUT",
        f"{SYNAPSE}/_matrix/client/v3/rooms/{urllib.parse.quote(room)}/send/m.room.message/{txn}",
        headers=auth,
        json_body={"msgtype": "m.text", "body": text},
    )
    if sent.status != 200:
        raise SystemExit(f"發送消息失敗：{sent.status} {sent.text}")
    messages = request(
        "GET", f"{SYNAPSE}/_matrix/client/v3/rooms/{urllib.parse.quote(room)}/messages?dir=b&limit=10", headers=auth
    ).json()
    bodies = [e.get("content", {}).get("body") for e in messages.get("chunk", [])]
    if text not in bodies:
        raise SystemExit("未讀回剛發送的消息")
    print("端到端通過：註冊/登錄 → @guduu1… 用戶 → 建房間 → 發送並讀回消息")
    return 0


if __name__ == "__main__":
    sys.exit(main())
