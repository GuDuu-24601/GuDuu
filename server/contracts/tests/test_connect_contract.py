# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu Connect 短租約、公鑰、節點回報和服務斷言公共契約測試。"""

from __future__ import annotations

import base64
import json
import re
import sys
import unittest
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

CONTRACTS_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = CONTRACTS_ROOT / "guduu_contracts"
sys.path.insert(0, str(CONTRACTS_ROOT))

from guduu_contracts.connect import (  # noqa: E402
    ASSERTION_CLAIM_FIELDS,
    DISCOVERY_FIELDS,
    NODE_REPORT_FIELDS,
    SERVICE_CHECK_REQUEST_FIELDS,
    TRUST_POLICY_FIELDS,
    TRUSTED_KEY_FIELDS,
    ConnectContractError,
    build_connect_assertion_claims,
    build_connect_node_report,
    connect_discovery_from_policy,
    connect_policy_material_digest,
    normalize_connect_node_report,
    normalize_connect_policy,
    normalize_public_jwk,
    normalize_service_check_request,
    one_time_code_binding,
    rsa_jwk_fingerprint,
    verify_connect_assertion,
)

NOW_MS = 2_000_000_000_000
NOW_S = NOW_MS // 1000
CLIENT_ID = "example-app"
SCOPE = "guduu:connect:check"
PATH = "/cosmac/connect/service/check"
DOMAIN = "node.example"
JTI = "12345678-1234-4234-8234-123456789abc"


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


class ConnectContractTests(unittest.TestCase):
    """凍結 GuDuu Connect P1 的產品無關協議邊界。"""

    def setUp(self) -> None:
        self.private_key = rsa.generate_private_key(
            public_exponent=65537, key_size=2048
        )
        numbers = self.private_key.public_key().public_numbers()
        self.public_jwk = {
            "kty": "RSA",
            "kid": "example-2026",
            "alg": "RS256",
            "n": _b64url(numbers.n.to_bytes((numbers.n.bit_length() + 7) // 8, "big")),
            "e": _b64url(numbers.e.to_bytes((numbers.e.bit_length() + 7) // 8, "big")),
        }
        self.trusted_key = {
            "kid": self.public_jwk["kid"],
            "alg": "RS256",
            "fingerprint_sha256": rsa_jwk_fingerprint(self.public_jwk),
            "jwk": self.public_jwk,
        }
        self.application = {
            "client_id": CLIENT_ID,
            "display_name": "Example Project",
            "revision": 501,
            "method": "private_key_jwt",
            "alg": "RS256",
            "service_scopes": [SCOPE],
            "redirect_uris": ["https://app.example/auth/callback"],
            "keys": [self.trusted_key],
        }
        self.policy = {
            "schema_version": 1,
            "revision": 502,
            "issued_ts": NOW_MS - 1_000,
            "expires_ts": NOW_MS + 299_000,
            "instance_id": 37,
            "canonical_domain": DOMAIN,
            "apps": [self.application],
        }

    def _jwt(self, claims: dict, *, header: Optional[dict] = None) -> str:
        protected = header or {
            "alg": "RS256",
            "typ": "JWT",
            "kid": self.public_jwk["kid"],
        }
        encoded_header = _b64url(json.dumps(protected, separators=(",", ":")).encode())
        encoded_claims = _b64url(json.dumps(claims, separators=(",", ":")).encode())
        signing_input = f"{encoded_header}.{encoded_claims}".encode("ascii")
        signature = self.private_key.sign(
            signing_input, padding.PKCS1v15(), hashes.SHA256()
        )
        return f"{encoded_header}.{encoded_claims}.{_b64url(signature)}"

    def test_policy_normalization_and_material_digest_match_renewal(self) -> None:
        normalized = normalize_connect_policy(
            self.policy,
            expected_instance_id=37,
            expected_domain=DOMAIN,
            now_ms=NOW_MS,
        )
        self.assertEqual(tuple(normalized), TRUST_POLICY_FIELDS)
        self.assertEqual(tuple(normalized["apps"][0]["keys"][0]), TRUSTED_KEY_FIELDS)
        self.assertEqual(
            tuple(normalized["apps"][0]["keys"][0]["jwk"]),
            ("kty", "kid", "alg", "n", "e"),
        )

        renewed = dict(normalized)
        renewed["issued_ts"] += 1_000
        renewed["expires_ts"] += 1_000
        self.assertEqual(
            connect_policy_material_digest(normalized),
            connect_policy_material_digest(renewed),
        )
        changed = json.loads(json.dumps(normalized))
        changed["apps"][0]["display_name"] = "Changed Project"
        self.assertNotEqual(
            connect_policy_material_digest(normalized),
            connect_policy_material_digest(changed),
        )

    def test_private_jwk_fingerprint_and_keyless_policy_fail_closed(self) -> None:
        private = dict(self.public_jwk)
        private["d"] = "not-public"
        with self.assertRaisesRegex(ConnectContractError, "私鑰"):
            normalize_public_jwk(private)

        bad_fingerprint = json.loads(json.dumps(self.policy))
        bad_fingerprint["apps"][0]["keys"][0]["fingerprint_sha256"] = "0" * 64
        with self.assertRaisesRegex(ConnectContractError, "指紋"):
            normalize_connect_policy(
                bad_fingerprint,
                expected_instance_id=37,
                expected_domain=DOMAIN,
                now_ms=NOW_MS,
            )

        keyless = json.loads(json.dumps(self.policy))
        keyless["apps"][0]["keys"] = []
        with self.assertRaisesRegex(ConnectContractError, "1–8"):
            normalize_connect_policy(
                keyless,
                expected_instance_id=37,
                expected_domain=DOMAIN,
                now_ms=NOW_MS,
            )

    def test_node_report_contains_no_jwk_or_user_identity(self) -> None:
        normalized = normalize_connect_policy(
            self.policy,
            expected_instance_id=37,
            expected_domain=DOMAIN,
            now_ms=NOW_MS,
        )
        report = build_connect_node_report(normalized, now_ms=NOW_MS)
        self.assertEqual(tuple(report), NODE_REPORT_FIELDS)
        self.assertNotIn("jwk", json.dumps(report))
        self.assertEqual(
            normalize_connect_node_report(report, allowed_client_ids=[CLIENT_ID]),
            report,
        )
        with self.assertRaisesRegex(ConnectContractError, "未授權"):
            normalize_connect_node_report(report, allowed_client_ids=["another-app"])

    def test_service_assertion_verifies_signature_scope_and_code_binding(self) -> None:
        binding = one_time_code_binding("temporary-code")
        self.assertEqual(
            binding,
            "cW_gfr853JNe4GLOTQMInarFKWoyzj32CELeysoDFCw",
        )
        claims = build_connect_assertion_claims(
            client_id=CLIENT_ID,
            instance_id=37,
            canonical_domain=DOMAIN,
            path=PATH,
            scope=SCOPE,
            issued_at=NOW_S,
            expires_at=NOW_S + 55,
            jti=JTI,
            bound_claims={"code_hash": binding},
        )
        self.assertEqual(
            tuple(claims)[: len(ASSERTION_CLAIM_FIELDS)], ASSERTION_CLAIM_FIELDS
        )
        assertion = self._jwt(claims)
        request = normalize_service_check_request(
            {
                "client_id": CLIENT_ID,
                "scope": SCOPE,
                "client_assertion_type": (
                    "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
                ),
                "client_assertion": assertion,
            }
        )
        self.assertEqual(tuple(request), SERVICE_CHECK_REQUEST_FIELDS)
        verified = verify_connect_assertion(
            request["client_assertion"],
            application=self.application,
            expected_instance_id=37,
            canonical_domain=DOMAIN,
            path=PATH,
            scope=SCOPE,
            now_s=NOW_S,
            bound_claims={"code_hash": binding},
        )
        self.assertEqual(verified["jti"], JTI)

        parts = assertion.split(".")
        parts[2] = ("A" if parts[2][0] != "A" else "B") + parts[2][1:]
        tampered = ".".join(parts)
        with self.assertRaisesRegex(ConnectContractError, "簽名"):
            verify_connect_assertion(
                tampered,
                application=self.application,
                expected_instance_id=37,
                canonical_domain=DOMAIN,
                path=PATH,
                scope=SCOPE,
                now_s=NOW_S,
                bound_claims={"code_hash": binding},
            )

        invalid_claims = dict(claims)
        invalid_claims["instance_id"] = True
        with self.assertRaisesRegex(ConnectContractError, "instance_id"):
            verify_connect_assertion(
                self._jwt(invalid_claims),
                application=self.application,
                expected_instance_id=1,
                canonical_domain=DOMAIN,
                path=PATH,
                scope=SCOPE,
                now_s=NOW_S,
                bound_claims={"code_hash": binding},
            )

        extra_header = {
            "alg": "RS256",
            "typ": "JWT",
            "kid": self.public_jwk["kid"],
            "jwk": self.public_jwk,
        }
        with self.assertRaisesRegex(ConnectContractError, "header"):
            verify_connect_assertion(
                self._jwt(claims, header=extra_header),
                application=self.application,
                expected_instance_id=37,
                canonical_domain=DOMAIN,
                path=PATH,
                scope=SCOPE,
                now_s=NOW_S,
                bound_claims={"code_hash": binding},
            )

    def test_discovery_does_not_claim_unimplemented_oidc(self) -> None:
        discovery = connect_discovery_from_policy(self.policy, now_ms=NOW_MS)
        self.assertEqual(tuple(discovery), DISCOVERY_FIELDS)
        self.assertTrue(discovery["service_trust_ready"])
        self.assertFalse(discovery["oidc_authorization_code_ready"])
        self.assertEqual(discovery["applications"][0]["client_id"], CLIENT_ID)
        self.assertNotIn("keys", discovery["applications"][0])

        expired = dict(self.policy)
        expired["expires_ts"] = NOW_MS
        closed = connect_discovery_from_policy(expired, now_ms=NOW_MS)
        self.assertFalse(closed["service_trust_ready"])
        self.assertEqual(closed["applications"], [])

    def test_json_schemas_match_normalized_top_level_fields(self) -> None:
        cases = (
            ("connect-trusted-key.schema.json", TRUSTED_KEY_FIELDS),
            ("connect-trust-policy.schema.json", TRUST_POLICY_FIELDS),
            ("connect-node-report.schema.json", NODE_REPORT_FIELDS),
            ("connect-service-check-request.schema.json", SERVICE_CHECK_REQUEST_FIELDS),
            ("connect-service-assertion-claims.schema.json", ASSERTION_CLAIM_FIELDS),
            ("connect-discovery.schema.json", DISCOVERY_FIELDS),
        )
        for filename, fields in cases:
            with self.subTest(filename=filename):
                schema = json.loads(
                    (PACKAGE_ROOT / filename).read_text(encoding="utf-8")
                )
                self.assertEqual(tuple(schema["required"]), fields)
                self.assertEqual(set(schema["properties"]), set(fields))
                self.assertFalse(schema["additionalProperties"])

    def test_assertion_schema_allows_endpoint_specific_binding_claims(self) -> None:
        schema = json.loads(
            (PACKAGE_ROOT / "connect-service-assertion-claims.schema.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(len(schema["patternProperties"]), 1)
        binding_pattern, binding_schema = next(
            iter(schema["patternProperties"].items())
        )
        self.assertIsNotNone(re.fullmatch(binding_pattern, "app_code_hash"))
        self.assertIsNotNone(re.fullmatch(binding_pattern, "code_hash"))
        self.assertIsNone(re.fullmatch(binding_pattern, "scope"))
        self.assertEqual(binding_schema["type"], "string")
        self.assertEqual(binding_schema["maxLength"], 256)


if __name__ == "__main__":
    unittest.main()
