# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Real software WebAuthn assertions; no production accounts or authenticators."""
import hashlib
import json
import secrets
import pytest
import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import create_engine
from webauthn.helpers import bytes_to_base64url as b64
from guduu_node_identity.passkeys import Passkeys, install_schema
from guduu_node_identity.service import IdentityError
from helpers import Harness, ISSUER
from guduu_node_identity.web import create_app
from guduu_editions import Capability, EditionAssembly

class Authenticator:
    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.identifier = secrets.token_bytes(32)
    def registration(self, options, origin=ISSUER, uv=True):
        public = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1:2, 3:-7, -1:1, -2:public.x.to_bytes(32,"big"), -3:public.y.to_bytes(32,"big")})
        data = hashlib.sha256(options["publicKey"]["rp"]["id"].encode()).digest() + bytes([0x45 if uv else 0x41]) + bytes(4) + bytes(16) + len(self.identifier).to_bytes(2,"big") + self.identifier + cose
        client = json.dumps({"type":"webauthn.create","challenge":options["publicKey"]["challenge"],"origin":origin}).encode()
        return {"id":b64(self.identifier),"rawId":b64(self.identifier),"type":"public-key","response":{"clientDataJSON":b64(client),"attestationObject":b64(cbor2.dumps({"fmt":"none","attStmt":{},"authData":data}))}}
    def assertion(self, options, handle, origin=ISSUER, uv=True, count=1):
        client = json.dumps({"type":"webauthn.get","challenge":options["publicKey"]["challenge"],"origin":origin}).encode()
        data = hashlib.sha256(options["publicKey"]["rpId"].encode()).digest() + bytes([5 if uv else 1]) + count.to_bytes(4,"big")
        signature = self.key.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id":b64(self.identifier),"rawId":b64(self.identifier),"type":"public-key","response":{"clientDataJSON":b64(client),"authenticatorData":b64(data),"signature":b64(signature),"userHandle":b64(handle)}}

@pytest.fixture
def service():
    engine = create_engine("sqlite://")
    install_schema(engine)
    return Passkeys(engine, ISSUER, b"fixture-secret")

def register(service):
    device = Authenticator()
    options = service.begin("register","browser",100,address="owner")
    service.finish(options["challenge_id"],"browser","register",device.registration(options),101,address="owner")
    return device

def test_registration_login_and_replay(service):
    device = register(service)
    options = service.begin("login","browser",102,context={"resume":"bound-oidc"})
    response = device.assertion(options,service.handle("owner"))
    assert service.finish(options["challenge_id"],"browser","login",response,103) == ("owner",{"resume":"bound-oidc"})
    with pytest.raises(IdentityError):
        service.finish(options["challenge_id"],"browser","login",response,104)
    assert not service.remove("other", b64(device.identifier))
    assert service.remove("owner", b64(device.identifier))
    assert not service.list("owner")

@pytest.mark.parametrize("change",["origin","uv","binding","expired","handle","signature"])
def test_assertion_rejections(service, change):
    device = register(service)
    options = service.begin("login","browser",102)
    response = device.assertion(options,service.handle("other" if change == "handle" else "owner"),
        origin="https://evil.example" if change == "origin" else ISSUER, uv=change != "uv")
    if change == "signature": response["response"]["signature"] = b64(b"invalid")
    with pytest.raises(IdentityError):
        service.finish(options["challenge_id"],"other" if change == "binding" else "browser","login",response,999 if change == "expired" else 103)

@pytest.mark.parametrize("change",["origin","uv","actor"])
def test_registration_rejections(service, change):
    device = Authenticator()
    options = service.begin("register","browser",100,address="owner")
    with pytest.raises(IdentityError):
        service.finish(options["challenge_id"],"browser","register",
            device.registration(options,origin="https://evil.example" if change == "origin" else ISSUER,uv=change != "uv"),
            101,address="other" if change == "actor" else "owner")
    assert not service.list("owner")

def test_web_routes_keep_email_and_require_recent_owner_and_origin():
    h = Harness()
    install_schema(h.engine)
    edition = EditionAssembly("global",{Capability.IDENTITY_POLICY:h.policy,Capability.MESSAGE_DELIVERY:h.mailbox})
    h.app = create_app(h.settings,h.engine,edition,clock=h.clock,passkey_origin=ISSUER)
    h.client = h.app.test_client()
    assert h.get("/passkeys/capabilities").json == {"enabled":True}
    h.login("owner@example.com")
    csrf = h.csrf("/account/passkeys")
    options = h.post("/passkeys/register/options",headers={"Origin":ISSUER},data={"csrf":csrf}).json
    device = Authenticator()
    result = h.post("/passkeys/register/finish",headers={"Origin":ISSUER},data={"csrf":csrf,"challenge_id":options["challenge_id"],"credential":json.dumps(device.registration(options))})
    assert result.status_code == 303
    assert h.post("/passkeys/register/options",headers={"Origin":"https://evil.example"},data={"csrf":csrf}).status_code == 403
    h.clock.advance(301)
    assert h.post("/passkeys/register/options",headers={"Origin":ISSUER},data={"csrf":csrf}).status_code == 403
    assert 'name="email"' in h.get("/login").text

def test_passkey_login_completes_existing_oidc_flow_without_email():
    from guduu_node_identity.store import IdentityStore
    from urllib.parse import urlsplit, parse_qs
    h = Harness()
    install_schema(h.engine)
    edition = EditionAssembly("global",{Capability.IDENTITY_POLICY:h.policy,Capability.MESSAGE_DELIVERY:h.mailbox})
    h.app = create_app(h.settings,h.engine,edition,clock=h.clock,passkey_origin=ISSUER)
    h.client = h.app.test_client()
    h.login("owner@example.com")
    account = IdentityStore(h.engine).account_by_email("owner@example.com")
    keys = Passkeys(h.engine,ISSUER,h.settings.session_secret)
    device = Authenticator()
    opts = keys.begin("register","fixture",int(h.clock()),address=account.address)
    keys.finish(opts["challenge_id"],"fixture","register",device.registration(opts),int(h.clock()),address=account.address)
    sent = len(h.mailbox.sent)
    h.client = h.app.test_client()
    verifier, challenge = h.pkce()
    response = h.get(h.authorize_url(challenge,state="passkey-state"))
    login = h.get(response.location)
    import re
    csrf = re.search(r'name="csrf" value="([^"]+)"',login.text).group(1)
    flow = re.search(r'name="flow" value="([^"]+)"',login.text).group(1)
    options = h.post("/passkeys/login/options",headers={"Origin":ISSUER},data={"csrf":csrf,"flow":flow}).json
    response = h.post("/passkeys/login/finish",headers={"Origin":ISSUER},data={"csrf":csrf,"challenge_id":options["challenge_id"],"credential":json.dumps(device.assertion(options,keys.handle(account.address)))})
    assert response.status_code == 302
    response = h.get(response.location)
    query = parse_qs(urlsplit(response.location).query)
    assert query["state"] == ["passkey-state"]
    assert h.exchange(query["code"][0],verifier).status_code == 200
    assert len(h.mailbox.sent) == sent

def test_passkey_login_does_not_bypass_existing_mfa():
    from test_mfa import setup, enroll
    from guduu_node_identity.store import IdentityStore
    h,mfa,address,edition = setup()
    enroll(h)
    install_schema(h.engine)
    keys = Passkeys(h.engine,ISSUER,h.settings.session_secret)
    device = Authenticator()
    opts = keys.begin("register","fixture",int(h.clock()),address=address)
    keys.finish(opts["challenge_id"],"fixture","register",device.registration(opts),int(h.clock()),address=address)
    h.app = create_app(h.settings,h.engine,edition,clock=h.clock,passkey_origin=ISSUER,mfa_enrollment=True)
    h.client = h.app.test_client()
    csrf = h.csrf()
    options = h.post("/passkeys/login/options",headers={"Origin":ISSUER},data={"csrf":csrf}).json
    response = h.post("/passkeys/login/finish",headers={"Origin":ISSUER},data={"csrf":csrf,"challenge_id":options["challenge_id"],"credential":json.dumps(device.assertion(options,keys.handle(address)))})
    assert response.status_code == 303
    assert response.location == "/login/mfa"

def test_native_binding_requires_current_account_number():
    from guduu_node_identity.people import metadata, people
    from guduu_node_identity.store import IdentityStore
    h = Harness(); install_schema(h.engine)
    edition = EditionAssembly("global", {Capability.IDENTITY_POLICY:h.policy, Capability.MESSAGE_DELIVERY:h.mailbox})
    h.app = create_app(h.settings,h.engine,edition,clock=h.clock,passkey_origin=ISSUER)
    h.client = h.app.test_client(); h.login("owner@example.com")
    owner = IdentityStore(h.engine).account_by_email("owner@example.com")
    metadata.create_all(h.engine)
    with h.engine.begin() as conn:
        conn.execute(people.insert().values(address=owner.address,number="94752",nickname="Owner",nickname_key="owner",name_search=True,email_search=False,revision=1))
    csrf = h.csrf("/account/passkeys")
    assert h.post("/passkeys/register/options",headers={"Origin":ISSUER},data={"csrf":csrf,"expected_number":"12345"}).status_code == 403
    options = h.post("/passkeys/register/options",headers={"Origin":ISSUER},data={"csrf":csrf,"expected_number":"94752"}).json
    device = Authenticator()
    data={"csrf":csrf,"challenge_id":options["challenge_id"],"credential":json.dumps(device.registration(options)),"expected_number":"12345"}
    assert h.post("/passkeys/register/finish",headers={"Origin":ISSUER},data=data).status_code == 403
    data['expected_number']='94752'
    assert h.post("/passkeys/register/finish",headers={"Origin":ISSUER},data=data).status_code == 303
