# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""完整 OIDC 授權碼流程與各類拒絕場景。"""

from __future__ import annotations

import unittest
from urllib.parse import parse_qs, urlsplit

from joserfc import jwt
from joserfc.jwk import KeySet

from guduu_editions import Capability, EditionAssembly, RegistrationRequirements
from guduu_identity import is_account_address

from helpers import CLIENT_ID, ISSUER, REDIRECT_URI, Harness, Policy


class OidcFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.h = Harness()

    def _id_token_claims(self, id_token: str) -> dict:
        keys = KeySet.import_key_set(self.h.get("/oauth2/jwks").get_json())
        return jwt.decode(id_token, keys, algorithms=["RS256"]).claims

    def test_discovery_and_jwks(self) -> None:
        doc = self.h.get("/.well-known/openid-configuration").get_json()
        self.assertEqual(doc["issuer"], ISSUER)
        self.assertEqual(doc["code_challenge_methods_supported"], ["S256"])
        self.assertEqual(doc["id_token_signing_alg_values_supported"], ["RS256"])
        jwks = self.h.get("/oauth2/jwks").get_json()
        self.assertEqual(len(jwks["keys"]), 1)
        self.assertNotIn("d", jwks["keys"][0])  # 不暴露私鑰

    def test_first_login_registers_and_second_login_reuses_identity(self) -> None:
        code, verifier, query = self.h.authorize_code("Alice@Example.com")
        self.assertEqual(query["state"], "st")
        response = self.h.exchange(code, verifier)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        body = response.get_json()
        self.assertNotIn("refresh_token", body)
        claims = self._id_token_claims(body["id_token"])
        self.assertTrue(is_account_address(claims["sub"]))
        self.assertEqual(claims["iss"], ISSUER)
        self.assertEqual(claims["aud"], [CLIENT_ID])
        self.assertEqual(claims["nonce"], "nc")
        self.assertEqual(claims["email"], "alice@example.com")
        self.assertTrue(claims["email_verified"])
        # Registration deliberately avoids deriving a public nickname from email.
        self.assertEqual(claims["name"], "")

        info = self.h.get("/oauth2/userinfo", headers={"Authorization": f"Bearer {body['access_token']}"})
        self.assertEqual(info.status_code, 200)
        self.assertEqual(info.get_json()["sub"], claims["sub"])

        second = Harness.__new__(Harness)
        second.__dict__.update(self.h.__dict__)
        second.client = self.h.app.test_client()
        code2, verifier2, _ = second.authorize_code("alice@example.com")
        claims2 = self._id_token_claims(second.exchange(code2, verifier2).get_json()["id_token"])
        self.assertEqual(claims2["sub"], claims["sub"])

    def test_signup_keeps_oidc_resume_and_requires_verified_email(self) -> None:
        verifier, challenge = self.h.pkce()
        self.assertEqual(self.h.get(self.h.authorize_url(challenge)).status_code, 302)
        token = self.h.csrf("/signup")
        denied = self.h.post("/login", data={"email": "new@example.com", "auth_mode": "signup"})
        self.assertEqual(denied.status_code, 400)
        self.assertEqual(self.h.mailbox.sent, [])
        sent = self.h.post("/login", data={"email": "new@example.com", "auth_mode": "signup", "csrf": token})
        self.assertEqual(sent.status_code, 302)
        self.assertEqual(self.h.get("/").headers["Location"], "/login")
        invalid = self.h.post("/login/verify", data={"code": "invalid", "csrf": token})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("Verify and continue", invalid.get_data(as_text=True))
        verified = self.h.post("/login/verify", data={"code": self.h.mailbox.last_code("new@example.com"), "csrf": token})
        resumed = self.h.get(verified.headers["Location"])
        query = parse_qs(urlsplit(resumed.headers["Location"]).query)
        self.assertEqual(query["state"], ["st"])
        exchanged = self.h.exchange(query["code"][0], verifier)
        self.assertEqual(exchanged.status_code, 200)
        claims = self._id_token_claims(exchanged.get_json()["id_token"])
        self.assertTrue(claims["email_verified"])
        self.assertEqual(claims["email"], "new@example.com")

    def test_existing_session_skips_login(self) -> None:
        code, verifier, _ = self.h.authorize_code("bob@example.com")
        self.h.exchange(code, verifier)
        sent = len(self.h.mailbox.sent)
        code2, verifier2, _ = self.h.authorize_code("bob@example.com")
        self.assertEqual(len(self.h.mailbox.sent), sent)
        self.assertEqual(self.h.exchange(code2, verifier2).status_code, 200)

    def test_active_session_cannot_outlive_absolute_age(self) -> None:
        code, verifier, _ = self.h.authorize_code("ivy@example.com")
        self.assertEqual(self.h.exchange(code, verifier).status_code, 200)
        # Regular use refreshes the cookie but never the original proof time.
        for _ in range(11):
            self.h.clock.advance(3600)
            self.assertEqual(self.h.get("/").status_code, 200)
        sent = len(self.h.mailbox.sent)
        code2, verifier2, _ = self.h.authorize_code("ivy@example.com")
        self.assertEqual(len(self.h.mailbox.sent), sent)
        self.assertEqual(self.h.exchange(code2, verifier2).status_code, 200)
        self.h.clock.advance(3601)
        self.assertEqual(self.h.get("/").headers["Location"], "/login")
        _, challenge = self.h.pkce()
        response = self.h.get(self.h.authorize_url(challenge))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response.headers["Location"]).path, "/login")
        self.assertNotIn("code=", response.headers["Location"])
        # A fresh sign-in starts a new window.
        code3, verifier3, _ = self.h.authorize_code("ivy@example.com")
        self.assertGreater(len(self.h.mailbox.sent), sent)
        self.assertEqual(self.h.exchange(code3, verifier3).status_code, 200)

    def test_authorization_code_is_single_use(self) -> None:
        code, verifier, _ = self.h.authorize_code("carol@example.com")
        self.assertEqual(self.h.exchange(code, verifier).status_code, 200)
        again = self.h.exchange(code, verifier)
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.get_json()["error"], "invalid_grant")

    def test_authorization_code_expires(self) -> None:
        code, verifier, _ = self.h.authorize_code("dave@example.com")
        self.h.clock.advance(121)
        self.assertEqual(self.h.exchange(code, verifier).get_json()["error"], "invalid_grant")

    def test_wrong_verifier_and_client_secret_are_rejected(self) -> None:
        code, verifier, _ = self.h.authorize_code("erin@example.com")
        bad_secret = self.h.exchange(code, verifier, secret="x" * 40)
        self.assertEqual(bad_secret.status_code, 401)
        self.assertEqual(bad_secret.get_json()["error"], "invalid_client")
        code, verifier, _ = self.h.authorize_code("erin@example.com")
        wrong = self.h.exchange(code, verifier[:-1] + ("A" if verifier[-1] != "A" else "B"))
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(wrong.get_json()["error"], "invalid_grant")

    def test_pkce_s256_is_mandatory(self) -> None:
        _, challenge = self.h.pkce()
        self.assertEqual(self.h.get(self.h.authorize_url(challenge, code_challenge_method="plain")).status_code, 400)
        self.assertEqual(self.h.get(self.h.authorize_url(None, code_challenge_method=None)).status_code, 400)

    def test_unknown_client_and_foreign_redirect_never_redirect(self) -> None:
        _, challenge = self.h.pkce()
        for extra in ({"client_id": "evil"}, {"redirect_uri": "https://evil.example/cb"}):
            with self.subTest(extra=extra):
                response = self.h.get(self.h.authorize_url(challenge, **extra))
                self.assertNotIn("evil.example", response.headers.get("Location", ""))
                self.assertGreaterEqual(response.status_code, 400)

    def test_prompt_none_without_session_returns_login_required(self) -> None:
        _, challenge = self.h.pkce()
        response = self.h.get(self.h.authorize_url(challenge, prompt="none"))
        self.assertEqual(response.status_code, 302)
        location = urlsplit(response.headers["Location"])
        self.assertTrue(response.headers["Location"].startswith(REDIRECT_URI))
        self.assertEqual(parse_qs(location.query)["error"], ["login_required"])

    def test_prompt_login_forces_fresh_login(self) -> None:
        code, verifier, _ = self.h.authorize_code("frank@example.com")
        self.h.exchange(code, verifier)
        _, challenge = self.h.pkce()
        self.h.clock.advance(61)
        response = self.h.get(self.h.authorize_url(challenge, prompt="login"))
        self.assertEqual(urlsplit(response.headers["Location"]).path, "/login")
        self.h.login("frank@example.com")
        response = self.h.get(self.h.last_redirect)
        self.assertTrue(response.headers["Location"].startswith(REDIRECT_URI))

    def test_prompt_login_without_session_completes_after_one_verification(self) -> None:
        verifier, challenge = self.h.pkce()
        url = self.h.authorize_url(challenge, prompt="login")
        self.assertEqual(urlsplit(self.h.get(url).headers["Location"]).path, "/login")
        self.h.login("fresh@example.com")
        response = self.h.get(self.h.last_redirect)
        self.assertTrue(response.headers["Location"].startswith(REDIRECT_URI))
        query = parse_qs(urlsplit(response.headers["Location"]).query)
        self.assertEqual(self.h.exchange(query["code"][0], verifier).status_code, 200)
        self.assertEqual(len(self.h.mailbox.sent), 1)
        # A later explicit login request must still require fresh verification.
        self.assertEqual(urlsplit(self.h.get(url).headers["Location"]).path, "/login")

    def test_expired_access_token_is_rejected(self) -> None:
        code, verifier, _ = self.h.authorize_code("gina@example.com")
        token = self.h.exchange(code, verifier).get_json()["access_token"]
        self.h.clock.advance(301)
        response = self.h.get("/oauth2/userinfo", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.h.get("/oauth2/userinfo", headers={"Authorization": "Bearer nope"}).status_code, 401)

    def test_security_headers(self) -> None:
        response = self.h.get("/login")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        csp = response.headers["Content-Security-Policy"]
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("form-action 'self' https://mas.node.example", csp)
        self.assertIn("script-src 'self';", csp)
        self.assertNotIn("script-src 'unsafe-inline'", csp)
        cookie = response.headers.get("Set-Cookie", "")
        self.assertIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)


class LoginPageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.h = Harness()

    def test_csrf_is_required(self) -> None:
        self.h.get("/login")
        self.assertEqual(self.h.post("/login", data={"email": "a@example.com"}).status_code, 400)
        self.assertEqual(self.h.post("/login", data={"email": "a@example.com", "csrf": "x"}).status_code, 400)
        self.assertEqual(self.h.mailbox.sent, [])

    def test_wrong_codes_exhaust_the_challenge(self) -> None:
        token = self.h.csrf()
        self.h.post("/login", data={"email": "h@example.com", "csrf": token})
        right = self.h.mailbox.last_code("h@example.com")
        wrong = f"{(int(right) + 1) % 1_000_000:06d}"
        for _ in range(5):
            self.assertEqual(self.h.post("/login/verify", data={"code": wrong, "csrf": token}).status_code, 400)
        self.assertEqual(self.h.post("/login/verify", data={"code": right, "csrf": token}).status_code, 400)

    def test_code_expires(self) -> None:
        token = self.h.csrf()
        self.h.post("/login", data={"email": "i@example.com", "csrf": token})
        code = self.h.mailbox.last_code("i@example.com")
        self.h.clock.advance(601)
        self.assertEqual(self.h.post("/login/verify", data={"code": code, "csrf": token}).status_code, 400)

    def test_resend_cooldown_does_not_send_again(self) -> None:
        token = self.h.csrf()
        self.h.post("/login", data={"email": "j@example.com", "csrf": token})
        response = self.h.post("/login", data={"email": "j@example.com", "csrf": token})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(self.h.mailbox.sent), 1)
        self.h.clock.advance(61)
        self.h.post("/login", data={"email": "j@example.com", "csrf": token})
        self.assertEqual(len(self.h.mailbox.sent), 2)

    def test_per_ip_send_rate_limit(self) -> None:
        token = self.h.csrf()
        statuses = [
            self.h.post("/login", data={"email": f"u{i}@example.com", "csrf": token}).status_code for i in range(21)
        ]
        self.assertEqual(statuses[:20], [302] * 20)
        self.assertEqual(statuses[20], 429)

    def test_delivery_failure_is_reported_and_code_discarded(self) -> None:
        self.h.mailbox.fail = True
        token = self.h.csrf()
        self.assertEqual(self.h.post("/login", data={"email": "k@example.com", "csrf": token}).status_code, 502)

    def test_invalid_email(self) -> None:
        token = self.h.csrf()
        self.assertEqual(self.h.post("/login", data={"email": "not-an-email", "csrf": token}).status_code, 400)

    def test_account_page_and_logout(self) -> None:
        self.h.login("l@example.com")
        page = self.h.get("/").get_data(as_text=True)
        self.assertIn("guduu1", page)
        token = self.h.csrf("/")
        self.assertEqual(self.h.post("/logout", data={"csrf": token}).status_code, 302)
        self.assertEqual(self.h.get("/").headers["Location"], "/login")


class PolicyTests(unittest.TestCase):
    def test_unconfigured_edition_fails_closed(self) -> None:
        h = Harness(edition=EditionAssembly("global", {}))
        token = h.csrf()
        self.assertEqual(h.post("/login", data={"email": "m@example.com", "csrf": token}).status_code, 503)

    def test_policy_requiring_phone_blocks_registration(self) -> None:
        policy = Policy(
            RegistrationRequirements(
                require_email=True,
                require_phone=True,
                require_real_name=False,
                login_factors=frozenset({"email_code"}),
                default_custody="node",
            )
        )
        h = Harness(policy=policy)
        token = h.csrf()
        h.post("/login", data={"email": "n@example.com", "csrf": token})
        response = h.post("/login/verify", data={"code": h.mailbox.last_code("n@example.com"), "csrf": token})
        self.assertEqual(response.status_code, 403)

    def test_email_code_factor_disabled(self) -> None:
        policy = Policy(
            RegistrationRequirements(
                require_email=True,
                require_phone=False,
                require_real_name=False,
                login_factors=frozenset({"passkey"}),
                default_custody="node",
            )
        )
        h = Harness(policy=policy)
        token = h.csrf()
        self.assertEqual(h.post("/login", data={"email": "o@example.com", "csrf": token}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
