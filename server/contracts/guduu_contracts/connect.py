# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu Connect 外部應用與 Community 節點之間的公開協議契約。

本模塊只規範化短期信任策略、公開 RSA JWK、節點回報、服務檢查請求和
``private_key_jwt``。應用登記/審批、JWKS 網絡抓取、私鑰、JTI 持久防重放、
Matrix 身份簽發、業務會話及產品專屬客戶端配置不屬於本契約。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import uuid
from typing import Any, Dict, List, Mapping, Optional, Sequence
from urllib.parse import urlsplit, urlunsplit

CONNECT_SCHEMA_VERSION = 1
AUTH_METHOD = "private_key_jwt"
ALGORITHM = "RS256"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
ASSERTION_MAX_SECONDS = 60
ASSERTION_CLOCK_SKEW_SECONDS = 5
ASSERTION_MAX_CHARS = 8192
POLICY_MAX_LIFETIME_MS = 300_000
MAX_APPS_PER_NODE = 32
MAX_KEYS_PER_APP = 8
MAX_SCOPES_PER_APP = 16
MAX_REDIRECT_URIS_PER_APP = 16

PUBLIC_JWK_FIELDS = ("kty", "kid", "alg", "n", "e")
TRUSTED_KEY_FIELDS = ("kid", "alg", "fingerprint_sha256", "jwk")
APPLICATION_FIELDS = (
    "client_id",
    "display_name",
    "revision",
    "method",
    "alg",
    "service_scopes",
    "redirect_uris",
    "keys",
)
TRUST_POLICY_FIELDS = (
    "schema_version",
    "revision",
    "issued_ts",
    "expires_ts",
    "instance_id",
    "canonical_domain",
    "apps",
)
NODE_REPORT_FIELDS = ("schema_version", "policy_revision", "apps")
NODE_REPORT_APP_FIELDS = (
    "client_id",
    "revision",
    "expires_ts",
    "ready",
)
SERVICE_CHECK_REQUEST_FIELDS = (
    "client_id",
    "scope",
    "client_assertion_type",
    "client_assertion",
)
ASSERTION_HEADER_FIELDS = ("alg", "typ", "kid")
ASSERTION_CLAIM_FIELDS = (
    "iss",
    "sub",
    "aud",
    "iat",
    "exp",
    "jti",
    "instance_id",
    "scope",
)
DISCOVERY_FIELDS = (
    "schema_version",
    "component",
    "phase",
    "private_key_jwt_supported",
    "service_trust_ready",
    "oidc_authorization_code_ready",
    "node_origin",
    "applications",
)

_CLIENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
_SCOPE_RE = re.compile(r"^[a-z0-9][a-z0-9:._/-]{2,95}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_KID_RE = re.compile(r"^[\x21-\x7e]{1,160}$")
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_BINDING_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_PRIVATE_JWK_FIELDS = frozenset({"d", "p", "q", "dp", "dq", "qi", "oth", "k"})


class ConnectContractError(ValueError):
    """Connect 協議對象、信任材料或服務斷言無效。"""


def canonical_connect_json(value: Mapping[str, Any]) -> bytes:
    """返回 Connect 摘要使用的規範 UTF-8 JSON。"""

    if not isinstance(value, Mapping):
        raise ConnectContractError("待規範化內容必須是 JSON 對象")
    try:
        return json.dumps(
            dict(value),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ConnectContractError("內容不是可規範化的 JSON 對象") from exc


def _integer(value: Any, field: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ConnectContractError(f"{field} 必須是不小於 {minimum} 的整數")
    return value


def _text(value: Any, field: str, *, maximum: int) -> str:
    if not isinstance(value, str):
        raise ConnectContractError(f"{field} 必須是字符串")
    normalized = value.strip()
    if not normalized or len(normalized) > maximum:
        raise ConnectContractError(f"{field} 不能為空或超出長度上限")
    return normalized


def _client_id(value: Any, field: str = "client_id") -> str:
    normalized = _text(value, field, maximum=64).lower()
    if not _CLIENT_ID_RE.fullmatch(normalized):
        raise ConnectContractError(f"{field} 格式不正確")
    return normalized


def _scope(value: Any, field: str = "scope") -> str:
    normalized = _text(value, field, maximum=96).lower()
    if not _SCOPE_RE.fullmatch(normalized):
        raise ConnectContractError(f"{field} 格式不正確")
    return normalized


def _domain(value: Any, field: str = "canonical_domain") -> str:
    normalized = _text(value, field, maximum=253).lower().rstrip(".")
    if any(character.isspace() for character in normalized):
        raise ConnectContractError(f"{field} 格式不正確")
    try:
        parsed = urlsplit("https://" + normalized)
        port = parsed.port
    except ValueError as exc:
        raise ConnectContractError(f"{field} 格式不正確") from exc
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or port is not None
        and not 1 <= port <= 65535
    ):
        raise ConnectContractError(f"{field} 格式不正確")
    return normalized


def _redirect_uri(value: Any) -> str:
    uri = _text(value, "redirect_uri", maximum=500)
    try:
        parsed = urlsplit(uri)
    except ValueError as exc:
        raise ConnectContractError("redirect_uri 格式不正確") from exc
    if (
        "*" in uri
        or parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise ConnectContractError("redirect_uri 必須是無通配符的精確 HTTPS 地址")
    return urlunsplit(
        ("https", parsed.netloc.lower(), parsed.path or "/", parsed.query, "")
    )


def _b64url_decode(value: Any, field: str) -> bytes:
    encoded = _text(value, field, maximum=2048)
    if "=" in encoded or not _B64URL_RE.fullmatch(encoded):
        raise ConnectContractError(f"{field} 必須是無填充 base64url")
    try:
        decoded = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    except (ValueError, TypeError) as exc:
        raise ConnectContractError(f"{field} 不是有效 base64url") from exc
    if not decoded or base64.urlsafe_b64encode(decoded).decode().rstrip("=") != encoded:
        raise ConnectContractError(f"{field} 不是規範 base64url")
    return decoded


def _rsa_public_key(jwk: Mapping[str, Any]) -> Any:
    try:
        from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicNumbers
    except ImportError as exc:  # pragma: no cover - exercised by minimal consumers
        raise ImportError(
            "Connect RSA validation requires guduu-contracts[connect-crypto]"
        ) from exc
    modulus = int.from_bytes(_b64url_decode(jwk.get("n"), "jwk.n"), "big")
    exponent = int.from_bytes(_b64url_decode(jwk.get("e"), "jwk.e"), "big")
    try:
        key = RSAPublicNumbers(exponent, modulus).public_key()
    except ValueError as exc:
        raise ConnectContractError("RSA JWK 無法構造公鑰") from exc
    if key.key_size < 2048:
        raise ConnectContractError("RSA JWK 必須至少為 2048 位")
    return key


def normalize_public_jwk(raw: Any) -> Dict[str, str]:
    """嚴格裁剪一把僅用於 RS256 驗簽的公開 RSA JWK。"""

    if not isinstance(raw, Mapping) or _PRIVATE_JWK_FIELDS.intersection(raw):
        raise ConnectContractError("JWK 不能包含私鑰字段")
    kid = _text(raw.get("kid"), "jwk.kid", maximum=160)
    if not _KID_RE.fullmatch(kid):
        raise ConnectContractError("jwk.kid 必須由可見 ASCII 字符組成")
    if raw.get("kty") != "RSA" or raw.get("alg", ALGORITHM) != ALGORITHM:
        raise ConnectContractError("JWK 必須是 RS256 RSA 公鑰")
    if raw.get("use") not in (None, "sig"):
        raise ConnectContractError("JWK use 必須是 sig")
    key_ops = raw.get("key_ops")
    if key_ops is not None and (
        not isinstance(key_ops, list) or "verify" not in key_ops or "sign" in key_ops
    ):
        raise ConnectContractError("JWK key_ops 只能授權 verify")
    normalized = {
        "kty": "RSA",
        "kid": kid,
        "alg": ALGORITHM,
        "n": _text(raw.get("n"), "jwk.n", maximum=2048),
        "e": _text(raw.get("e"), "jwk.e", maximum=16),
    }
    _rsa_public_key(normalized)
    return normalized


def rsa_jwk_fingerprint(raw: Any) -> str:
    """計算與現有控制面一致的 DER SubjectPublicKeyInfo SHA-256 指紋。"""

    try:
        from cryptography.hazmat.primitives import serialization
    except ImportError as exc:  # pragma: no cover - exercised by minimal consumers
        raise ImportError(
            "Connect RSA validation requires guduu-contracts[connect-crypto]"
        ) from exc
    jwk = normalize_public_jwk(raw)
    der = _rsa_public_key(jwk).public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return hashlib.sha256(der).hexdigest()


def normalize_trusted_key(raw: Any) -> Dict[str, Any]:
    """核對控制面批准的 kid、算法、指紋和完整公開 JWK。"""

    if not isinstance(raw, Mapping) or set(raw) != set(TRUSTED_KEY_FIELDS):
        raise ConnectContractError("應用信任公鑰字段不完整")
    kid = _text(raw.get("kid"), "kid", maximum=160)
    fingerprint = _text(
        raw.get("fingerprint_sha256"), "fingerprint_sha256", maximum=64
    ).lower()
    if raw.get("alg") != ALGORITHM or not _SHA256_RE.fullmatch(fingerprint):
        raise ConnectContractError("應用信任公鑰算法或指紋無效")
    jwk = normalize_public_jwk(raw.get("jwk"))
    if jwk["kid"] != kid or not hmac.compare_digest(
        rsa_jwk_fingerprint(jwk), fingerprint
    ):
        raise ConnectContractError("應用信任公鑰身份或指紋不匹配")
    return {
        "kid": kid,
        "alg": ALGORITHM,
        "fingerprint_sha256": fingerprint,
        "jwk": jwk,
    }


def normalize_connect_application(raw: Any) -> Dict[str, Any]:
    """規範化短租約內的一條外部應用信任記錄。"""

    if not isinstance(raw, Mapping) or set(raw) != set(APPLICATION_FIELDS):
        raise ConnectContractError("Connect 應用策略字段不完整")
    client_id = _client_id(raw.get("client_id"))
    display_name = " ".join(
        _text(raw.get("display_name"), "display_name", maximum=120).split()
    )
    if any(ord(character) < 32 for character in display_name):
        raise ConnectContractError("display_name 包含控制字符")
    revision = _integer(raw.get("revision"), "application.revision", minimum=1)
    if raw.get("method") != AUTH_METHOD or raw.get("alg") != ALGORITHM:
        raise ConnectContractError("Connect P1 僅支持 private_key_jwt + RS256")
    scopes = raw.get("service_scopes")
    redirects = raw.get("redirect_uris")
    keys = raw.get("keys")
    if not isinstance(scopes, list) or not 1 <= len(scopes) <= MAX_SCOPES_PER_APP:
        raise ConnectContractError("service_scopes 數量不正確")
    normalized_scopes = [_scope(item) for item in scopes]
    if len(set(normalized_scopes)) != len(normalized_scopes):
        raise ConnectContractError("service_scopes 不能重複")
    if not isinstance(redirects, list) or len(redirects) > MAX_REDIRECT_URIS_PER_APP:
        raise ConnectContractError("redirect_uris 數量不正確")
    normalized_redirects = [_redirect_uri(item) for item in redirects]
    if len(set(normalized_redirects)) != len(normalized_redirects):
        raise ConnectContractError("redirect_uris 不能重複")
    if not isinstance(keys, list) or not 1 <= len(keys) <= MAX_KEYS_PER_APP:
        raise ConnectContractError("啟用的 Connect 應用必須包含 1–8 把公鑰")
    normalized_keys = [normalize_trusted_key(item) for item in keys]
    if len({item["kid"] for item in normalized_keys}) != len(normalized_keys):
        raise ConnectContractError("應用信任公鑰 kid 不能重複")
    return {
        "client_id": client_id,
        "display_name": display_name,
        "revision": revision,
        "method": AUTH_METHOD,
        "alg": ALGORITHM,
        "service_scopes": sorted(normalized_scopes),
        "redirect_uris": sorted(normalized_redirects),
        "keys": normalized_keys,
    }


def normalize_connect_policy(
    raw: Any,
    *,
    expected_instance_id: int,
    expected_domain: str,
    now_ms: Optional[int] = None,
) -> Dict[str, Any]:
    """校驗控制面下發給一個節點的完整、最長五分鐘信任租約。"""

    if not isinstance(raw, Mapping) or set(raw) != set(TRUST_POLICY_FIELDS):
        raise ConnectContractError("Connect 節點策略字段不完整")
    if raw.get("schema_version") != CONNECT_SCHEMA_VERSION:
        raise ConnectContractError("Connect 節點策略版本不受支持")
    revision = _integer(raw.get("revision"), "revision", minimum=1)
    issued_ts = _integer(raw.get("issued_ts"), "issued_ts", minimum=1)
    expires_ts = _integer(raw.get("expires_ts"), "expires_ts", minimum=1)
    instance_id = _integer(raw.get("instance_id"), "instance_id", minimum=1)
    current = int(time.time() * 1000) if now_ms is None else _integer(now_ms, "now_ms")
    if (
        expires_ts <= issued_ts
        or expires_ts - issued_ts > POLICY_MAX_LIFETIME_MS
        or issued_ts > current + ASSERTION_CLOCK_SKEW_SECONDS * 1000
        or expires_ts <= current
    ):
        raise ConnectContractError("Connect 節點策略尚未生效、已過期或租期過長")
    if instance_id != _integer(expected_instance_id, "expected_instance_id", minimum=1):
        raise ConnectContractError("Connect 節點策略不屬於當前實例")
    domain = _domain(raw.get("canonical_domain"))
    if domain != _domain(expected_domain, "expected_domain"):
        raise ConnectContractError("Connect 節點策略規範域名不匹配")
    apps = raw.get("apps")
    if not isinstance(apps, list) or len(apps) > MAX_APPS_PER_NODE:
        raise ConnectContractError("Connect 節點應用數量不正確")
    normalized_apps = [normalize_connect_application(item) for item in apps]
    if len({item["client_id"] for item in normalized_apps}) != len(normalized_apps):
        raise ConnectContractError("Connect 節點策略 Client ID 重複")
    return {
        "schema_version": CONNECT_SCHEMA_VERSION,
        "revision": revision,
        "issued_ts": issued_ts,
        "expires_ts": expires_ts,
        "instance_id": instance_id,
        "canonical_domain": domain,
        "apps": sorted(normalized_apps, key=lambda item: item["client_id"]),
    }


def connect_policy_material_digest(policy: Any) -> str:
    """摘要不含續租時間的信任材料，用於阻止同 revision 偷換應用或公鑰。"""

    if not isinstance(policy, Mapping):
        raise ConnectContractError("Connect 節點策略必須是 JSON 對象")
    missing = {
        "schema_version",
        "revision",
        "instance_id",
        "canonical_domain",
        "apps",
    } - set(policy)
    if missing:
        raise ConnectContractError("Connect 節點策略缺少信任材料")
    material = {
        "schema_version": policy["schema_version"],
        "revision": policy["revision"],
        "instance_id": policy["instance_id"],
        "canonical_domain": policy["canonical_domain"],
        "apps": policy["apps"],
    }
    return hashlib.sha256(canonical_connect_json(material)).hexdigest()


def build_connect_node_report(
    policy: Any, *, now_ms: Optional[int] = None
) -> Dict[str, Any]:
    """從已保存策略生成不含 JWK、用戶資料或憑據的最小節點回報。"""

    current = int(time.time() * 1000) if now_ms is None else _integer(now_ms, "now_ms")
    if not isinstance(policy, Mapping):
        policy = {}
    expires_ts = policy.get("expires_ts")
    valid = (
        policy.get("schema_version") == CONNECT_SCHEMA_VERSION
        and isinstance(expires_ts, int)
        and not isinstance(expires_ts, bool)
        and expires_ts > current
    )
    apps: List[Dict[str, Any]] = []
    if valid:
        for raw_app in policy.get("apps") or []:
            app = normalize_connect_application(raw_app)
            apps.append(
                {
                    "client_id": app["client_id"],
                    "revision": app["revision"],
                    "expires_ts": expires_ts,
                    "ready": bool(app["keys"]),
                }
            )
    revision = policy.get("revision", 0)
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        revision = 0
    return {
        "schema_version": CONNECT_SCHEMA_VERSION,
        "policy_revision": revision,
        "apps": apps,
    }


def normalize_connect_node_report(
    raw: Any, *, allowed_client_ids: Optional[Sequence[str]] = None
) -> Dict[str, Any]:
    """規範化節點回報；控制面可額外限制該節點實際允許的 Client ID。"""

    if not isinstance(raw, Mapping) or set(raw) != set(NODE_REPORT_FIELDS):
        raise ConnectContractError("Connect 節點回報字段不完整")
    if raw.get("schema_version") != CONNECT_SCHEMA_VERSION:
        raise ConnectContractError("Connect 節點回報版本不受支持")
    policy_revision = _integer(raw.get("policy_revision"), "policy_revision", minimum=1)
    apps = raw.get("apps")
    if not isinstance(apps, list) or len(apps) > MAX_APPS_PER_NODE:
        raise ConnectContractError("Connect 節點回報應用數量不正確")
    allowed = (
        {_client_id(item, "allowed_client_id") for item in allowed_client_ids}
        if allowed_client_ids is not None
        else None
    )
    normalized: List[Dict[str, Any]] = []
    seen = set()
    for item in apps:
        if not isinstance(item, Mapping) or set(item) != set(NODE_REPORT_APP_FIELDS):
            raise ConnectContractError("Connect 節點應用回報字段不完整")
        client_id = _client_id(item.get("client_id"))
        if client_id in seen or allowed is not None and client_id not in allowed:
            raise ConnectContractError("Connect 節點回報包含重複或未授權應用")
        ready = item.get("ready")
        if not isinstance(ready, bool):
            raise ConnectContractError("Connect 節點應用 ready 必須是布爾值")
        seen.add(client_id)
        normalized.append(
            {
                "client_id": client_id,
                "revision": _integer(item.get("revision"), "revision", minimum=1),
                "expires_ts": _integer(item.get("expires_ts"), "expires_ts", minimum=1),
                "ready": ready,
            }
        )
    return {
        "schema_version": CONNECT_SCHEMA_VERSION,
        "policy_revision": policy_revision,
        "apps": sorted(normalized, key=lambda item: item["client_id"]),
    }


def normalize_service_check_request(raw: Any) -> Dict[str, str]:
    """規範化服務端發給節點的 P1 信任檢查請求。"""

    if not isinstance(raw, Mapping) or set(raw) != set(SERVICE_CHECK_REQUEST_FIELDS):
        raise ConnectContractError("Connect 服務檢查請求字段不完整")
    assertion = _text(
        raw.get("client_assertion"), "client_assertion", maximum=ASSERTION_MAX_CHARS
    )
    if assertion.count(".") != 2:
        raise ConnectContractError("client_assertion 必須是 JWT compact serialization")
    if raw.get("client_assertion_type") != ASSERTION_TYPE:
        raise ConnectContractError("client_assertion_type 不受支持")
    return {
        "client_id": _client_id(raw.get("client_id")),
        "scope": _scope(raw.get("scope")),
        "client_assertion_type": ASSERTION_TYPE,
        "client_assertion": assertion,
    }


def one_time_code_binding(value: str) -> str:
    """生成可放入服務斷言的 base64url-no-padding SHA-256 單次碼綁定。"""

    clean = _text(value, "one_time_code", maximum=4096)
    digest = hashlib.sha256(clean.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def build_connect_assertion_claims(
    *,
    client_id: str,
    instance_id: int,
    canonical_domain: str,
    path: str,
    scope: str,
    issued_at: int,
    expires_at: int,
    jti: str,
    bound_claims: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """為外部應用後端生成需要簽名的嚴格 claims；本函數不接觸私鑰。"""

    client = _client_id(client_id)
    wanted_scope = _scope(scope)
    node_id = _integer(instance_id, "instance_id", minimum=1)
    issued = _integer(issued_at, "issued_at")
    expires = _integer(expires_at, "expires_at", minimum=1)
    if not 0 < expires - issued <= ASSERTION_MAX_SECONDS:
        raise ConnectContractError("服務斷言壽命必須在 1–60 秒之間")
    token_id = _text(jti, "jti", maximum=36).lower()
    try:
        parsed_jti = uuid.UUID(token_id)
    except (ValueError, AttributeError) as exc:
        raise ConnectContractError("jti 必須是規範 UUID") from exc
    if str(parsed_jti) != token_id:
        raise ConnectContractError("jti 必須是小寫規範 UUID")
    clean_path = _assertion_path(path)
    bindings = _normalize_bindings(bound_claims)
    return {
        "iss": client,
        "sub": client,
        "aud": f"https://{_domain(canonical_domain)}{clean_path}",
        "iat": issued,
        "exp": expires,
        "jti": token_id,
        "instance_id": node_id,
        "scope": wanted_scope,
        **bindings,
    }


def _assertion_path(value: Any) -> str:
    path = _text(value, "path", maximum=512)
    if not path.startswith("/") or "?" in path or "#" in path or "\\" in path:
        raise ConnectContractError("服務斷言 path 必須是固定絕對路徑")
    return path


def _normalize_bindings(raw: Optional[Mapping[str, str]]) -> Dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping) or len(raw) > 8:
        raise ConnectContractError("bound_claims 必須是至多 8 項的對象")
    output: Dict[str, str] = {}
    for name, value in raw.items():
        if (
            not isinstance(name, str)
            or not _BINDING_NAME_RE.fullmatch(name)
            or name in ASSERTION_CLAIM_FIELDS
        ):
            raise ConnectContractError("bound_claims 名稱不合法或與標準 claim 衝突")
        output[name] = _text(value, f"bound_claims.{name}", maximum=256)
    return output


def _decode_jwt_part(encoded: str, field: str) -> Any:
    raw = _b64url_decode(encoded, field)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ConnectContractError(f"{field} 不是 UTF-8 JSON") from exc


def verify_connect_assertion(
    assertion: str,
    *,
    application: Any,
    expected_instance_id: int,
    canonical_domain: str,
    path: str,
    scope: str,
    now_s: Optional[int] = None,
    bound_claims: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """驗證 RS256 簽名、嚴格 header/claims、節點、路徑、scope 和摘要綁定。

    返回成功後，調用方仍必須在執行任何業務動作前原子登記 ``client_id + jti``；
    本契約不包含數據庫，因此不會把結構/密碼學驗證誤稱為已完成防重放。
    """

    token = _text(assertion, "assertion", maximum=ASSERTION_MAX_CHARS)
    parts = token.split(".")
    if len(parts) != 3:
        raise ConnectContractError("服務斷言必須是三段 JWT")
    app = normalize_connect_application(application)
    expected_scope = _scope(scope)
    if expected_scope not in app["service_scopes"]:
        raise ConnectContractError("應用未獲請求 scope")
    header = _decode_jwt_part(parts[0], "jwt.header")
    if not isinstance(header, Mapping) or set(header) != set(ASSERTION_HEADER_FIELDS):
        raise ConnectContractError("JWT header 必須且只能包含 alg、typ、kid")
    if header.get("alg") != ALGORITHM or header.get("typ") != "JWT":
        raise ConnectContractError("JWT header 算法或類型不正確")
    kid = _text(header.get("kid"), "jwt.header.kid", maximum=160)
    trusted = next((item for item in app["keys"] if item["kid"] == kid), None)
    if trusted is None:
        raise ConnectContractError("JWT kid 未獲授權")
    signature = _b64url_decode(parts[2], "jwt.signature")
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding
    except ImportError as exc:  # pragma: no cover - exercised by minimal consumers
        raise ImportError(
            "Connect assertion validation requires guduu-contracts[connect-crypto]"
        ) from exc
    try:
        _rsa_public_key(trusted["jwk"]).verify(
            signature,
            (parts[0] + "." + parts[1]).encode("ascii"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
    except (InvalidSignature, UnicodeEncodeError) as exc:
        raise ConnectContractError("服務斷言 RS256 簽名無效") from exc
    claims = _decode_jwt_part(parts[1], "jwt.claims")
    bindings = _normalize_bindings(bound_claims)
    expected_fields = set(ASSERTION_CLAIM_FIELDS) | set(bindings)
    if not isinstance(claims, Mapping) or set(claims) != expected_fields:
        raise ConnectContractError("JWT claims 字段不完整或包含未授權字段")
    client_id = app["client_id"]
    if claims.get("iss") != client_id or claims.get("sub") != client_id:
        raise ConnectContractError("服務斷言 iss/sub 與 Client ID 不匹配")
    expected_audience = f"https://{_domain(canonical_domain)}{_assertion_path(path)}"
    if claims.get("aud") != expected_audience:
        raise ConnectContractError("服務斷言 audience 不匹配")
    issued = _integer(claims.get("iat"), "iat")
    expires = _integer(claims.get("exp"), "exp", minimum=1)
    current = int(time.time()) if now_s is None else _integer(now_s, "now_s")
    if expires <= current - ASSERTION_CLOCK_SKEW_SECONDS:
        raise ConnectContractError("服務斷言已過期")
    if (
        issued > current + ASSERTION_CLOCK_SKEW_SECONDS
        or not 0 < expires - issued <= ASSERTION_MAX_SECONDS
    ):
        raise ConnectContractError("服務斷言簽發時間或壽命不正確")
    claimed_instance = _integer(claims.get("instance_id"), "instance_id", minimum=1)
    if (
        claimed_instance
        != _integer(expected_instance_id, "expected_instance_id", minimum=1)
        or claims.get("scope") != expected_scope
    ):
        raise ConnectContractError("服務斷言節點或 scope 不匹配")
    token_id = _text(claims.get("jti"), "jti", maximum=36).lower()
    try:
        parsed_jti = uuid.UUID(token_id)
    except (ValueError, AttributeError) as exc:
        raise ConnectContractError("服務斷言 jti 無效") from exc
    if str(parsed_jti) != token_id:
        raise ConnectContractError("服務斷言 jti 不是規範小寫 UUID")
    for name, expected in bindings.items():
        if not hmac.compare_digest(expected, str(claims.get(name) or "")):
            raise ConnectContractError(f"服務斷言 {name} 綁定摘要不匹配")
    return dict(claims)


def connect_discovery_from_policy(
    policy: Any, *, now_ms: Optional[int] = None
) -> Dict[str, Any]:
    """生成 P1 公開發現資料，並明確標準 OIDC Authorization Code 尚未就緒。"""

    current = int(time.time() * 1000) if now_ms is None else _integer(now_ms, "now_ms")
    valid = bool(
        isinstance(policy, Mapping)
        and policy.get("schema_version") == CONNECT_SCHEMA_VERSION
        and isinstance(policy.get("expires_ts"), int)
        and not isinstance(policy.get("expires_ts"), bool)
        and policy["expires_ts"] > current
    )
    applications = []
    domain = ""
    if valid:
        try:
            domain = _domain(policy.get("canonical_domain"))
            applications = [
                {
                    "client_id": app["client_id"],
                    "display_name": app["display_name"],
                    "ready": bool(app["keys"]),
                    "mode": "service_trust",
                }
                for app in (
                    normalize_connect_application(item)
                    for item in policy.get("apps") or []
                )
            ]
        except ConnectContractError:
            applications = []
            domain = ""
    return {
        "schema_version": CONNECT_SCHEMA_VERSION,
        "component": "guduu-connect",
        "phase": "service_trust",
        "private_key_jwt_supported": True,
        "service_trust_ready": bool(applications),
        "oidc_authorization_code_ready": False,
        "node_origin": f"https://{domain}" if domain else "",
        "applications": applications,
    }


__all__ = [
    "ALGORITHM",
    "APPLICATION_FIELDS",
    "ASSERTION_CLAIM_FIELDS",
    "ASSERTION_HEADER_FIELDS",
    "ASSERTION_TYPE",
    "AUTH_METHOD",
    "CONNECT_SCHEMA_VERSION",
    "ConnectContractError",
    "DISCOVERY_FIELDS",
    "NODE_REPORT_APP_FIELDS",
    "NODE_REPORT_FIELDS",
    "PUBLIC_JWK_FIELDS",
    "SERVICE_CHECK_REQUEST_FIELDS",
    "TRUSTED_KEY_FIELDS",
    "TRUST_POLICY_FIELDS",
    "build_connect_assertion_claims",
    "build_connect_node_report",
    "canonical_connect_json",
    "connect_discovery_from_policy",
    "connect_policy_material_digest",
    "normalize_connect_application",
    "normalize_connect_node_report",
    "normalize_connect_policy",
    "normalize_public_jwk",
    "normalize_service_check_request",
    "normalize_trusted_key",
    "one_time_code_binding",
    "rsa_jwk_fingerprint",
    "verify_connect_assertion",
]
