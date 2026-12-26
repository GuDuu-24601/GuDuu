# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import math
from guduu_personal.execution import error_contract
from guduu_personal.accounts import account_actions
from guduu_personal.memory import memory_actions
from guduu_personal.execution import action_protocol
from guduu_personal.connectors import connection_tasks
from guduu_personal.goals import goal_replanning
import goal_worker_health
from guduu_personal.memory import history_recall
from guduu_personal.catalog import launch_policy
launch_policy.policy()  # Invalid/missing release configuration fails at startup.
from guduu_personal.catalog import capability_catalog
from guduu_personal.execution import execution_trace
from guduu_personal.execution import execution_replay
from guduu_personal.context import context_budget
from guduu_personal.context import context_recovery
from guduu_personal.execution import saved_wait_draft
from guduu_personal.context import history_compaction
from guduu_personal.context import conversation_judgment
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_turn_receipts
from guduu_personal.goals import goal_heartbeat
from guduu_personal.goals import idea_board
from guduu_personal.goals import goal_execution
from guduu_personal.goals import goal_automation
from guduu_personal.goals import goal_notifications
from guduu_personal.context import conversation_associations
import task_routing
from guduu_personal.billing import free_allowance
from guduu_personal.billing import daily_claims
from guduu_personal.billing import task_budget
from guduu_personal.context import private_chat_context
from guduu_personal.search import public_page_reader
from guduu_personal.search import public_source_discovery
from guduu_personal.channel import main_chat_send
from guduu_personal.privacy import privacy_tasks
from guduu_personal.privacy import privacy_pairing

"""Personal-account-only API. No organization database or model configuration is mounted."""
import asyncio, base64, hashlib, hmac, json, logging, os, re, time, uuid, unicodedata
from guduu_personal.accounts import personal_database
from pathlib import Path
from guduu_personal.privacy import privacy_http as httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import flask
from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException
from guduu_personal.models.runtime import generate
from guduu_personal.prompts.prompt_suggestion import (
    extract as extract_prompt_suggestion,
    generate_missing as generate_prompt_suggestion,
)
from guduu_personal.memory import memory
from guduu_personal.connectors import gmail_outbox
from guduu_personal.files import attachment_history
from guduu_personal.execution import dialogue_stream
from guduu_personal.connectors import connector_tools
from guduu_personal.search import authorized_read_tools
from guduu_personal.memory import memory_views
from importlib.util import find_spec

ROOM_MEMORY_SUPPORTED = find_spec("room_memory") is not None
from guduu_personal.catalog import personal_tools
from guduu_personal.goals import goal_planning
from guduu_personal.context import context_delivery
from guduu_personal.context import history_continuity
import copy
from guduu_personal.memory import natural_memory
from guduu_personal.memory import confirmed_memory_index
from guduu_personal.memory import memory_import
from guduu_personal.accounts import personal_rules
from guduu_personal.accounts import personalization
from guduu_personal.discovery import feed_interests
from guduu_personal.channel import personal_identity
from guduu_personal.accounts import avatar_profile
from guduu_personal.catalog import skills
from guduu_personal.catalog import native_capabilities
from guduu_personal.catalog import capability_reports
from guduu_personal.catalog import skill_discovery
from guduu_personal.connectors import mcp_connections
from guduu_personal.connectors import connection_access
from guduu_personal.connectors import github_connection
from guduu_personal.terminal import code_proposal
from guduu_personal.terminal import draft_pr
from guduu_personal.files import attachments
from guduu_personal.files import generated_files
from guduu_personal.files import file_bundle
from guduu_personal.files import file_segments
from guduu_personal.files import file_versions
from guduu_personal.files import file_package
from guduu_personal.channel import cooperation
from guduu_personal.accounts import personal_avatar
from guduu_personal.channel import channel_identity
from guduu_personal.channel import cooperation_channel
from guduu_personal.office import office_pdf
from guduu_personal.files import image_generation
import sys
from guduu_personal.billing import usage_admin
from guduu_personal.billing import model_access
from guduu_personal.billing import stripe_billing
from guduu_personal.billing import apple_subscriptions
from guduu_personal.accounts import node_mode
from guduu_personal.accounts import node_provider
from guduu_personal.accounts import operator_setup
from guduu_personal.accounts import server_setup
from platform_endpoint import approved_endpoint
from guduu_personal.billing.weekly_usage import Journal
from guduu_personal.billing.usage_transport import MeteredCall, ReservationQuotaDenied

ROOT = Path(os.environ.get("PERSONAL_AI_DATA", "/data"))
KEY = (ROOT / "key").read_bytes()
if len(KEY) != 32:
    raise RuntimeError("Invalid data key")
CIPHER = AESGCM(KEY)
ORIGIN = os.environ["PERSONAL_AI_ORIGIN"]
MATRIX = os.environ["PERSONAL_AI_MATRIX"]
SERVER = os.environ["PERSONAL_AI_SERVER"]
PROVIDERS = node_mode.providers({"openai": "https://api.openai.com/v1"})
UPSTREAM = "8d953c81fca612aecf04198a1b81cf8688dcc930"
WEEKLY_USAGE = os.environ.get("PERSONAL_WEEKLY_USAGE") == "1"
from guduu_personal.billing import development_tokens
from guduu_personal.billing import apple_sandbox_usage
from guduu_personal.accounts import dispatch_policy

OPTIONAL_DISPATCH = dispatch_policy.configured()


def metering_available(actor, feature="background"):
    """Admission for optional work, preserving the dedicated-account exceptions."""
    return not node_mode.SELF_HOSTED and (
        dispatch_policy.permits(sys.modules[__name__], feature)
        or apple_sandbox_usage.enabled(actor)
        or development_tokens.enabled(ROOT, actor)
    )


def billing_available(actor):
    return not node_mode.SELF_HOSTED and (
        WEEKLY_USAGE
        or apple_sandbox_usage.enabled(actor)
        or development_tokens.enabled(ROOT, actor)
    )


PLATFORM_PATH = Path(os.environ.get("PERSONAL_AI_PLATFORM_CONFIG", "/platform/connection.json"))


def provider_http_status(exc):
    # Some dispatch adapters expose a status enum or attach it to the response.
    for value in (
        getattr(getattr(exc, "response", None), "status_code", None),
        getattr(exc, "status_code", None),
    ):
        if isinstance(value, int) and 100 <= value <= 599:
            return int(value)
    return None


@execution_trace.timed("route_credentials")
def platform_settings(actor, request_id, account_value=None):
    if node_mode.SELF_HOSTED:
        raise Rejected("PLATFORM_DISABLED", 503)
    config = json.loads(PLATFORM_PATH.read_text())
    if not approved_endpoint(config["endpoint"]):
        raise Rejected("PLATFORM_UNAVAILABLE", 503)
    claims = {"actor": actor, "id": request_id, "issued": int(time.time())}
    if billing_available(actor):
        claims["metering"] = "weekly-v1"
    if account_value is not None and model_access.enabled():
        claims["model_access"] = model_access.claims(account_value)
    encoded = (
        base64.urlsafe_b64encode(json.dumps(claims, sort_keys=True, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )
    signature = hmac.new(
        bytes.fromhex(config["secret"]), encoded.encode(), hashlib.sha256
    ).hexdigest()
    return {
        "endpoint": config["endpoint"],
        "model": "guduu-platform",
        "key": encoded + "." + signature,
        "_privacy_authority": hashlib.sha256(
            json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    }


@execution_trace.timed("route_meter")
def usage_journal(source):
    # Separate databases: a personal API key never spends platform units.
    if source not in ("platform", "custom"):
        raise Rejected("INVALID_SOURCE")
    return Journal(ROOT / ("usage-" + source + ".sqlite3"))


def platform_request(settings, path, body=None):
    phase = "platform_catalog" if path == "/models" and body is None else (
        "platform_resolve" if path == "/resolve" else "platform_other"
    )
    # One send asks for the same catalog several times; read it once per HTTP request.
    # Each selection carries its own per-request platform credential, so the slot is the
    # endpoint and the caller's sign-in, never that credential. Routes are always resolved fresh.
    cache, slot = None, None
    if phase == "platform_catalog" and flask.has_request_context():
        cache = flask.g.setdefault("platform_catalogs", {})
        slot = hashlib.sha256(
            json.dumps([settings.get("endpoint"), request.headers.get("Authorization", "")]).encode()
        ).hexdigest()
        if slot in cache:
            return copy.deepcopy(cache[slot])
    with execution_trace.timed(phase):
        value = _platform_request(settings, path, body)
    if cache is not None:
        cache[slot] = copy.deepcopy(value)
    return value


def _platform_request(settings, path, body=None):
    try:
        from guduu_personal.privacy import privacy_boundary

        if privacy_boundary.required():
            return privacy_boundary.platform_metadata(PLATFORM_PATH, settings, path, body)
        with httpx.Client(timeout=8, trust_env=False, follow_redirects=False) as http:
            response = http.request(
                "GET" if body is None else "POST",
                settings["endpoint"] + path,
                headers={"Authorization": "Bearer " + settings["key"]},
                **({} if body is None else {"json": body}),
            )
        if response.status_code != 200 or len(response.content) > 50000:
            raise ValueError()
        return response.json()
    except Exception:
        raise Rejected("PLATFORM_UNAVAILABLE", 503) from None


from guduu_personal.models.routing import bind_model_settings

model_settings = bind_model_settings(sys.modules[__name__])


app = Flask(__name__)
if WEEKLY_USAGE:
    from guduu_personal.billing.budget_admin import read_status as read_budget_status

    usage_admin.mount(
        app,
        usage_journal,
        os.environ.get("PERSONAL_USAGE_ADMIN_CONFIG"),
        budget_reader=lambda journal, source, owner, before: read_budget_status(
            ROOT, journal, source, owner, before
        ),
        free_admin=lambda action, body: free_allowance.free_policy.administer(ROOT, action, body),
        catalog_admin=lambda action, body: __import__('guduu_personal.billing.plan_catalog', fromlist=['__name__']).administer(
            ROOT, action, body
        ),
        stripe_credentials_admin=lambda action, body: __import__('guduu_personal.billing.stripe_credentials', fromlist=['__name__']).administer(
            ROOT, action, body
        ),
    )
    from guduu_usage.unified_admin import install_security as install_unified_security
    from guduu_usage.unified_admin import mount as mount_unified_accounting
    from guduu_personal.billing.usage_accounting import administer as administer_usage

    if os.environ.get("PERSONAL_USAGE_ADMIN_CONFIG"):
        # Only an operator-configured node provisions the replay-nonce store.
        install_unified_security(ROOT / "usage-accounting-auth.sqlite3")
    mount_unified_accounting(
        app,
        os.environ.get("PERSONAL_USAGE_ADMIN_CONFIG"),
        ROOT / "usage-accounting-auth.sqlite3",
        lambda action, body: administer_usage(ROOT, action, body, receipt_config=PLATFORM_PATH),
    )
from guduu_personal.connectors import connector_runtime

connector_runtime.mount(
    app, ROOT, os.environ.get("PERSONAL_FINANCE_ADMIN_CONFIG", str(ROOT / "finance-admin.json"))
)
from guduu_personal.billing import finance_admin

finance_admin.mount(
    app,
    ROOT,
    # Same default as connector_runtime: the deployed node reads finance-admin.json
    # from its data directory when no explicit path is configured.
    os.environ.get("PERSONAL_FINANCE_ADMIN_CONFIG", str(ROOT / "finance-admin.json")),
    lambda address: hmac.new(
        KEY, ("personal-v1:" + SERVER + ":@" + address + ":" + SERVER).encode(), hashlib.sha256
    ).hexdigest(),
)
stripe_billing.mount(sys.modules[__name__])
apple_subscriptions.mount(sys.modules[__name__])
app.config["MAX_CONTENT_LENGTH"] = (
    5700000  # Bounded 12k-character memory import, including CJK JSON.
)


class Rejected(Exception):
    def __init__(self, code, status=400):
        self.code, self.status = code, status


def database(*, readonly=False, timeout=10, deferred=False):
    return personal_database.transaction(
        ROOT / "personal.sqlite3", readonly=readonly, timeout=timeout, deferred=deferred
    )


def install():
    personal_database.enable_wal(ROOT / "personal.sqlite3")
    if WEEKLY_USAGE:
        for source in ("platform", "custom"):
            usage_journal(source).install()
    with database() as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS accounts (actor TEXT PRIMARY KEY, document TEXT NOT NULL)"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS turns (actor TEXT NOT NULL,id TEXT NOT NULL,thread TEXT NOT NULL,status TEXT NOT NULL,created REAL NOT NULL,document TEXT NOT NULL,PRIMARY KEY(actor,id))"
        )
        c.execute("CREATE INDEX IF NOT EXISTS turn_scope ON turns(actor,thread,created)")
        c.execute(
            "CREATE TABLE IF NOT EXISTS deleted_conversations (actor TEXT NOT NULL,id TEXT NOT NULL,deleted REAL NOT NULL,PRIMARY KEY(actor,id))"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS conversations (actor TEXT NOT NULL,id TEXT NOT NULL,created REAL NOT NULL,updated REAL NOT NULL,document TEXT NOT NULL,PRIMARY KEY(actor,id))"
        )
        from guduu_personal.files import library_collections

        library_collections.install(c)
        from guduu_personal.goals import idea_board

        idea_board.install(c)
        memory_views.install_review(c)
        goal_followup.install(c)
        goal_execution.install(c)
        goal_automation.install(c)
        from guduu_personal.connectors import scheduled_writes
        scheduled_writes.suspend_for_release(sys.modules[__name__], c)
        goal_notifications.install(c)
        from guduu_personal.goals import goal_retention

        goal_retention.install(c)
        conversation_associations.install(c)
        cooperation_channel.install_records(c)
        from guduu_personal.goals import task_sharing

        task_sharing.install(c)
        # Explicit migration preserves every old encrypted turn and its ownership.
        for row in c.execute("SELECT actor,document FROM accounts").fetchall():
            actor = row["actor"]
            a = unseal(actor, "account", row["document"])
            cooperation_channel.migrate_records(sys.modules[__name__], c, actor)
            for group in c.execute(
                "SELECT thread,min(created) AS created,max(created) AS updated FROM turns WHERE actor=? GROUP BY thread",
                (actor,),
            ).fetchall():
                if c.execute(
                    "SELECT 1 FROM deleted_conversations WHERE actor=? AND id=?",
                    (actor, group["thread"]),
                ).fetchone():
                    continue
                first = c.execute(
                    "SELECT id,document FROM turns WHERE actor=? AND thread=? ORDER BY created,id LIMIT 1",
                    (actor, group["thread"]),
                ).fetchone()
                doc = unseal(actor, first["id"], first["document"])
                compatible = group["thread"] == a.get("thread")
                meta = {
                    "bot": "personal-main",
                    "title": doc["text"][:48],
                    "binding": binding(a) if compatible else "legacy-read-only",
                    "source": doc.get("provider", "legacy"),
                    "model": doc.get("model", ""),
                }
                c.execute(
                    "INSERT OR IGNORE INTO conversations VALUES (?,?,?,?,?)",
                    (
                        actor,
                        group["thread"],
                        group["created"],
                        group["updated"],
                        seal(actor, "thread:" + group["thread"], meta),
                    ),
                )


def seal(actor, kind, value):
    nonce = os.urandom(12)
    return base64.b64encode(
        nonce
        + CIPHER.encrypt(
            nonce, json.dumps(value, ensure_ascii=False).encode(), (actor + ":" + kind).encode()
        )
    ).decode()


def unseal(actor, kind, value):
    raw = base64.b64decode(value)
    return json.loads(CIPHER.decrypt(raw[:12], raw[12:], (actor + ":" + kind).encode()))


@execution_trace.timed("identity_check")
def identify():
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer ") or len(auth) > 8192:
        raise Rejected("LOGIN_REQUIRED", 401)
    try:
        with httpx.Client(timeout=8, trust_env=False, follow_redirects=False) as http:
            r = http.get(
                MATRIX + "/_matrix/client/v3/account/whoami", headers={"Authorization": auth}
            )
        if r.status_code in (401, 403):
            raise Rejected("LOGIN_REQUIRED", 401)
        if r.status_code != 200:
            app.logger.warning("Identity lookup unavailable: HTTP %s", r.status_code)
            raise Rejected("AUTH_UNAVAILABLE", 503)
        identity = r.json()
        user = identity.get("user_id", "")
        if (
            not isinstance(user, str)
            or not user.startswith("@")
            or not user.endswith(":" + SERVER)
            or identity.get("is_guest") is True
        ):
            raise Rejected("FORBIDDEN", 403)
    except Rejected:
        raise
    except Exception:
        raise Rejected("AUTH_UNAVAILABLE", 503) from None
    return hmac.new(
        KEY, ("personal-v1:" + SERVER + ":" + user).encode(), hashlib.sha256
    ).hexdigest()


def account(c, actor):
    row = c.execute("SELECT document FROM accounts WHERE actor=?", (actor,)).fetchone()
    if row:
        value = unseal(actor, "account", row["document"])
        if "source" not in value:
            # Preserve explicitly configured personal models; unconfigured accounts use GuDuu.
            value["source"] = "custom" if value["key"] else "platform"
            if value["source"] == "platform":
                value.update(enabled=True, thread=uuid.uuid4().hex, revision=uuid.uuid4().hex)
            save(c, actor, value)
        if not value.get("thread"):
            value.update(thread=uuid.uuid4().hex, revision=uuid.uuid4().hex)
            save(c, actor, value)
        if memory.expire(value):
            save(c, actor, value)
            c.execute(
                "UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'", (actor,)
            )
        # Platform-only personal release. Preserve custom credentials and previous
        # selection privately; do not send the old service's conversation elsewhere.
        if not node_mode.SELF_HOSTED and (
            value["source"] != "platform"
            or (
                not model_access.enabled()
                and (value.get("selection", "auto") != "auto" or value.get("platform_model", ""))
            )
        ):
            value["deferred_model_selection"] = {
                k: value.get(k) for k in ("source", "selection", "platform_model")
            }
            value.update(
                source="platform",
                selection="auto",
                platform_model="",
                thread=uuid.uuid4().hex,
                revision=uuid.uuid4().hex,
            )
            save(c, actor, value)
            c.execute(
                "UPDATE turns SET status='discarded' WHERE actor=? AND status='pending'", (actor,)
            )
        if not value.get("avatar_png"):
            value["avatar_png"] = personal_avatar.default_image()
            save(c, actor, value)
        if node_mode.SELF_HOSTED and node_provider.apply(sys.modules[__name__], value):
            save(c, actor, value)
        ensure_thread(c, actor, value)
        return value
    value = {
        "source": "custom" if node_mode.SELF_HOSTED else "platform",
        "revision": "",
        "thread": "",
        "enabled": not node_mode.SELF_HOSTED,
        "provider": "openai",
        "model": "",
        "key": "",
        "day": "",
        "count": 0,
    }
    if daily_claims.enabled(ROOT) or (
        free_allowance.enabled() and free_allowance.free_policy.current()["enabled"]
    ):
        value["free_registration_gift"] = True
    value.update(
        thread=uuid.uuid4().hex,
        revision=uuid.uuid4().hex,
        avatar_png=personal_avatar.default_image(),
    )
    if node_mode.SELF_HOSTED:
        node_provider.apply(sys.modules[__name__], value)
    save(c, actor, value)
    ensure_thread(c, actor, value)
    return value


def save(c, actor, value):
    c.execute(
        "INSERT INTO accounts VALUES (?,?) ON CONFLICT(actor) DO UPDATE SET document=excluded.document",
        (actor, seal(actor, "account", value)),
    )


def binding(a):
    values = ["personal-main", a.get("source", "custom")]
    if values[1] == "custom":
        values.extend([a["provider"], a["model"], a["key"]])
        if node_mode.SELF_HOSTED:
            values.append(a.get("provider_endpoint", ""))
    elif not model_access.enabled() and a.get("selection", "auto") == "manual":
        values.extend(["manual", a.get("platform_model", "")])
    return hmac.new(
        KEY, json.dumps(values, separators=(",", ":")).encode(), hashlib.sha256
    ).hexdigest()


def ensure_thread(c, actor, a):
    # Even INSERT OR IGNORE reserves a writer for an existing conversation.
    if c.execute(
        "SELECT 1 FROM conversations WHERE actor=? AND id=?", (actor, a["thread"])
    ).fetchone():
        return
    now = time.time()
    meta = {
        "bot": "personal-main",
        "title": "",
        "binding": binding(a),
        "source": a["source"],
        "model": "GuDuu AI" if a["source"] == "platform" else a["model"],
    }
    c.execute(
        "INSERT OR IGNORE INTO conversations VALUES (?,?,?,?,?)",
        (actor, a["thread"], now, now, seal(actor, "thread:" + a["thread"], meta)),
    )


def thread_meta(c, actor, thread):
    row = c.execute(
        "SELECT document FROM conversations WHERE actor=? AND id=?", (actor, thread)
    ).fetchone()
    if not row:
        raise Rejected("NOT_FOUND", 404)
    return unseal(actor, "thread:" + thread, row["document"])


def expire_pending(c, actor):
    # Refresh cannot abandon a legitimate model wait. Only server-written,
    # encrypted segment progress supplies a short additional grace period;
    # reads never renew it. The absolute orphan bound is created + 510 seconds.
    now = time.time()
    for identity, created, document in c.execute(
        "SELECT id,created,document FROM turns WHERE actor=? AND status='pending' AND created<?",
        (actor, now - 390),
    ).fetchall():
        progress = unseal(actor, identity, document).get("generation_progress", {})
        updated = progress.get("updated") if type(progress) is dict else None
        if (
            now - created < 510
            and type(updated) in (int, float)
            and created <= updated <= now
            and now - updated < 120
            and progress.get("phase") in ("planning", "generating", "assembling")
        ):
            continue
        # Completion/cancellation or new trusted progress wins a concurrent race.
        c.execute(
            "UPDATE turns SET status='uncertain' WHERE actor=? AND id=? AND status='pending' AND created=? AND document=?",
            (actor, identity, created, document),
        )


def memory_capacity(actor):
    subscription = (
        stripe_billing.store(ROOT).subscription(actor) if stripe_billing.enabled() else {}
    )
    return memory.capacity(subscription)


def personal_memory_capacity(actor, account):
    limit = memory_capacity(actor)
    return (
        None
        if limit is None
        else max(
            0,
            limit
            - sum(len(v.get("memories", [])) for v in account.get("room_memories", {}).values()),
        )
    )


from guduu_personal.accounts.state import bind_snapshot

snapshot = bind_snapshot(sys.modules[__name__])


from guduu_personal.accounts.membership import bind_membership_projection

membership_projection = bind_membership_projection(sys.modules[__name__])


def run_cancelled(actor, identifier):
    # Called by the running request without storing the bearer token in a queue or database.
    with database(readonly=True, timeout=2) as c:
        row = c.execute(
            "SELECT status FROM turns WHERE actor=? AND id=?", (actor, identifier)
        ).fetchone()
        return not row or row[0] != "pending"


@app.before_request
def boundary():
    from guduu_personal.privacy import privacy_boundary

    privacy_boundary.clear_scope()
    if request.path in (finance_admin.PATH, connector_runtime.PATH):
        return
    if node_mode.SELF_HOSTED and operator_setup.allowed(request.path):
        return
    if node_mode.SELF_HOSTED and request.path == server_setup.PATH:
        return
    if WEEKLY_USAGE and request.path == usage_admin.PATH:
        return
    if WEEKLY_USAGE and request.path == "/personal-ai/internal/unified-accounting/v1":
        return
    from guduu_personal.connectors import google_event_inbox

    if (
        request.path in (google_event_inbox.GMAIL, google_event_inbox.CALENDAR)
        and request.method == "POST"
    ):
        return
    from guduu_personal.goals import proactive_events

    if request.path == proactive_events.PATH and request.method == "POST":
        return
    if request.path in (stripe_billing.WEBHOOK, apple_subscriptions.WEBHOOK):
        return
    if (
        request.path
        in (
            "/personal-ai/google/callback",
            "/personal-ai/x/callback",
            "/personal-ai/notion/callback",
            "/personal-ai/dropbox/callback",
            "/personal-ai/slack/callback",
            "/personal-ai/mcp/callback",
        )
        and request.method == "GET"
    ):
        return
    if request.path != "/personal-ai/api/v1/chat":
        raise Rejected("NOT_FOUND", 404)
    if request.args:
        raise Rejected("INVALID_REQUEST")
    origin = request.headers.get("Origin")
    if (
        origin not in (None, ORIGIN)
        or request.method == "POST"
        and (origin != ORIGIN or not request.is_json)
    ):
        from flask import g
        g.chat_denial = "origin" if origin != ORIGIN else "content_type"
        raise Rejected("FORBIDDEN", 403)


@app.after_request
def private(response):
    from guduu_personal.privacy import privacy_boundary

    privacy_boundary.clear_scope()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Vary"] = "Authorization"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.errorhandler(Rejected)
def rejection(error):
    return (
        jsonify(
            error_contract.payload(
                error.code, request.headers.get("X-GuDuu-Error-Format") == "keys-v1"
            )
        ),
        error.status,
    )


@app.errorhandler(413)
def too_large(error):
    return jsonify(error="ATTACHMENT_SIZE"), 413


@app.errorhandler(Exception)
def failure(error):
    # Routing outcomes (405 on a POST-only webhook, 404, 400) keep their own
    # status; only unexpected failures are reported as unavailable.
    if isinstance(error, HTTPException) and error.code is not None and error.code < 500:
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(error.code, "INVALID_REQUEST")
        return (
            jsonify(
                error_contract.payload(
                    code, request.headers.get("X-GuDuu-Error-Format") == "keys-v1"
                )
            ),
            error.code,
            {"Allow": ", ".join(error.valid_methods)} if getattr(error, "valid_methods", None) else {},
        )
    return (
        jsonify(
            error_contract.payload(
                "SERVICE_UNAVAILABLE", request.headers.get("X-GuDuu-Error-Format") == "keys-v1"
            )
        ),
        503,
    )


from guduu_personal.connectors.routes import create_blueprint as connector_blueprint

app.register_blueprint(connector_blueprint(sys.modules[__name__]))


from guduu_personal.chat.routes import bind_chat, create_blueprint as create_chat_blueprint

def create_multi_app(owners):
    """Explicit WSGI factory. Supply a frozen operator roster before serving requests."""
    from guduu_personal.chat import multi_executor
    return multi_executor.bind(sys.modules[__name__], owners)


def pump_multi_executor():
    from guduu_personal.chat import multi_executor
    return multi_executor.pump(sys.modules[__name__])


def bind_read_executor(owner):
    from guduu_personal.chat import contract

    return contract.bind_executor(sys.modules[__name__], owner)


def pump_read_executor():
    from guduu_personal.chat import contract

    contract.pump(sys.modules[__name__])


chat = bind_chat(sys.modules[__name__])
app.register_blueprint(create_chat_blueprint(chat))
if node_mode.SELF_HOSTED:
    app.register_blueprint(operator_setup.blueprint(sys.modules[__name__]))
    app.register_blueprint(server_setup.blueprint(sys.modules[__name__]))


def provider_endpoint(provider):
    return node_provider.endpoint_for(sys.modules[__name__], provider)


def setup_link():
    """Operator command on a self-hosted node: print a single-use link to the setup page."""
    if not node_mode.SELF_HOSTED:
        raise RuntimeError('The setup page exists only on a self-hosted node')
    print(operator_setup.create_link(ROOT, ORIGIN))


def setup_code():
    """Operator command on a self-hosted node: a single-use code that makes the account
    entering it in the GuDuu App this server's administrator, plus the web setup link."""
    if not node_mode.SELF_HOSTED:
        raise RuntimeError('Server setup exists only on a self-hosted node')
    print(json.dumps({"code": server_setup.create_code(ROOT), "link": operator_setup.create_link(ROOT, ORIGIN)}))


if __name__ == "__main__":
    if os.environ.get("PERSONAL_AI_INSTALL") == "1":
        install()
