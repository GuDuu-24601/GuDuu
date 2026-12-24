# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Shared read eligibility for distinct personal and room memory policies.

This never selects an owner, mutates a record, creates a natural-memory epoch,
loads historical text or changes consent. The caller supplies an authenticated
account and explicitly chooses its already-authorized policy/scope.
"""
import copy
import re
import time
from guduu_personal.memory import memory


def live_facts(state):
    blocked = set(state.get('blocked', []))
    return [v for v in state.get('facts', []) if v.get('key') not in blocked]


def owner_entries(account, *, natural):
    if natural:
        state=account.get('natural_memory',{})
        return [{'id':fact['id'],'content':fact['content']}
                for fact in live_facts(state) if type(fact.get('content')) is str]
    return [{'id':item['id'],'content':item['content']}
            for item in account.get('memories',[]) if memory.eligible(item)]


_SOURCE_QUESTION = re.compile(
    r"怎\u4e48知道|怎麼知道|哪[次\u6761條段\u4e2a個].{0,4}(\u5bf9\u8bdd|對話|\u8bb0\u5f55|記錄|聊天)|出\u5904|出處|\u6765源|來源"
    r"|how (?:do|did) you know|where did (?:you|that)|which (?:chat|conversation|record)|what.{0,8}source"
    r"|どうして.*知|どの[\u4f1a會]話|出典|어떻게 알|출처", re.I
)


def with_cited_sources(account, rows, text, turns, *, natural):
    """For a source follow-up, resolve only valid citations from the last reply."""
    if not _SOURCE_QUESTION.search(text):
        return rows
    prior = next((t for t in reversed(turns) if t.get('status') == 'succeeded'), {})
    cited = set(re.findall(r'\[memory:([a-f0-9]{32})\]', prior.get('reply') or ''))
    versions = {r['id']: r['version'] for r in prior.get('memory_refs', [])
                if isinstance(r, dict) and r.get('id') in cited and type(r.get('version')) is int}
    if not versions:
        return rows
    records = (live_facts(account.get('natural_memory', {})) if natural else
               [v for v in account.get('memories', []) if memory.eligible(v)])
    linked = []
    for record in records:
        version = 1 if natural else record['version']
        if versions.get(record['id']) == version:
            entry = dict(id=record['id'], version=version, content=record['content'])
            if natural:
                entry['identity'] = record.get('identity', False)
            linked.append(entry)
    ids = {v['id'] for v in linked}
    return (linked + [v for v in rows if v['id'] not in ids])[:24 if natural else 8]


def current_references(account, refs, *, natural):
    """Validate the exact records used for a reply, including expiry during inference."""
    if not refs:
        return True
    rows = (live_facts(account.get("natural_memory", {})) if natural else
            (m for m in account.get("memories", []) if memory.eligible(m)))
    versions = {r["id"]: r.get("version", 1) for r in rows}
    return all(ref.get("id") in versions and versions[ref["id"]] == ref.get("version")
               for ref in refs)


def explicit_source_turn(record):
    # Legacy edits kept the original turn even after the owner rewrote the text.
    ambiguous = (not record.get('source_verified') and
                 (record.get('version', 1) > 1 or record.get('source') == 'confirmed_suggestion'))
    if not ambiguous and record.get('source') != 'manual':
        return record.get('source_turn')
    return None


def attach_origins(c, actor, account, rows, *, natural):
    """Resolve references only, without loading messages or sending chat titles."""
    records = (account.get('natural_memory', {}).get('facts', []) if natural
               else account.get('memories', []))
    sources = {record['id']: record for record in records}
    linked = {}
    for row in rows:
        record = sources.get(row['id'], {})
        if not natural and record.get('profile') and memory.eligible(record):
            row['profile'] = dict(record['profile'])
        turn = record.get('turn') if natural else explicit_source_turn(record)
        if natural and isinstance(turn,str) and re.fullmatch(r'import:[a-f0-9]{32}',turn):
            row['origin'] = {'kind': 'import', 'record': turn[7:]}
            continue
        if turn:
            linked.setdefault(turn, []).append(row)
        row['origin'] = {'kind': 'manual' if not natural and record.get('source') == 'manual' else 'unavailable'}
    turns = list(linked)
    for offset in range(0, len(turns), 200):
        batch = turns[offset:offset + 200]
        placeholders = ','.join('?' for _ in batch)
        query = f"""SELECT t.id,t.thread FROM turns t
                    WHERE t.actor=? AND t.id IN ({placeholders}) AND t.status='succeeded'
                    AND NOT EXISTS(SELECT 1 FROM deleted_conversations d
                                   WHERE d.actor=t.actor AND d.id=t.thread)"""
        for turn, thread in c.execute(query, (actor, *batch)):
            for row in linked[turn]:
                row['origin'] = {'kind': 'conversation', 'thread': thread, 'turn': turn}
    return rows


def profile_overview(records, now=None):
    """Private, derived view. Findings reference records and never change their status."""
    now = time.time() if now is None else now
    profiles = {}
    legacy_fields = {}
    findings = []
    for item in records:
        expiry = item.get('expires_at')
        if expiry and (item.get('enabled') or item.get('expired')) and expiry <= now + 7 * 86400:
            findings.append({'reason': 'expired' if expiry <= now else 'expiring', 'ids': [item['id']]})
        profile = item.get('profile')
        if not memory.eligible(item, now):
            continue
        if not profile:
            # Older owner notes can explicitly name their field without a profile.
            # Free-form prose does not establish that two records are incompatible.
            label, separator, value = memory.normalized(item['content']).partition(':')
            if separator and 1 <= len(label.strip()) <= 80 and value.strip():
                legacy_fields.setdefault(label.strip(), []).append(item['id'])
            continue
        key = (profile['kind'], memory.normalized(profile['name']))
        group = profiles.setdefault(key, {'kind': profile['kind'], 'name': profile['name'], 'ids': [], 'fields': {}})
        group['ids'].append(item['id'])
        field = memory.normalized(profile['field'])
        if field not in ('interaction', 'interactions', 'interaction history', '互\u52a8', '互動', '互\u52a8\u5386史', '互動歷史'):
            group['fields'].setdefault(field, []).append(item['id'])
    for group in profiles.values():
        for ids in group.pop('fields').values():
            if len(ids) > 1:
                findings.append({'reason': 'possible_conflict', 'ids': ids})
    findings.extend({'reason': 'possible_conflict', 'ids': ids} for ids in legacy_fields.values() if len(ids) > 1)
    return {'profiles': list(profiles.values()), 'review': findings}


def install_review(c):
    c.execute("""CREATE TABLE IF NOT EXISTS personal_memory_check (
                 actor TEXT PRIMARY KEY REFERENCES accounts(actor) ON DELETE CASCADE,
                 checked REAL NOT NULL, document TEXT NOT NULL)""")


def check_due(app, now=None):
    """Run once daily per owner in bounded batches. Only store encrypted counts."""
    now = time.time() if now is None else now
    with app.database() as c:
        due = c.execute("""SELECT a.actor, a.document FROM accounts a
                           LEFT JOIN personal_memory_check h ON h.actor=a.actor
                           WHERE h.checked IS NULL OR h.checked<=?
                           ORDER BY COALESCE(h.checked,0), a.actor LIMIT 32""", (now-86400,)).fetchall()
        for actor, document in due:
            account = app.unseal(actor, 'account', document)
            records = [] if app.natural_memory.enabled(actor,app.KEY,app.SERVER,account) else account.get('memories', [])
            findings = profile_overview(records, now)['review']
            counts = {reason: sum(f['reason'] == reason for f in findings)
                      for reason in ('expired','expiring','possible_conflict')}
            c.execute("""INSERT INTO personal_memory_check VALUES(?,?,?) ON CONFLICT(actor)
                         DO UPDATE SET checked=excluded.checked, document=excluded.document""",
                      (actor, now, app.seal(actor,'memory_check',counts)))
        return len(due)


def room_account(account, room, audience):
    # Keep suppression and per-room settings in the same isolated bucket.
    value=copy.deepcopy(account.get('room_memories',{}).get(room,{}))
    value['memories']=[item for item in value.get('memories',[])
                       if item.get('audience')==audience and memory.eligible(item)]
    if not value.get('suggestions_enabled',True):value['memories']=[]
    return value
