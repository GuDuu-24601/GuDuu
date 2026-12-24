# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Read retained authorization requests and native receipts without opening a chat."""

PAGE = 40


def page(app, actor, body):
    before = body.get('before', 0)
    if (set(body) - {'action', 'revision', 'before'} or type(before) is not int
            or not 0 <= before < 2**63):
        raise app.Rejected('INVALID_REQUEST')
    records = []
    with app.database() as db:
        rows = db.execute(
            'SELECT t.rowid,t.id,t.thread,t.created,t.status,t.document FROM turns t '
            'JOIN conversations c ON c.id=t.thread AND c.actor=t.actor '
            'WHERE t.actor=? AND (?=0 OR t.rowid<?) AND NOT EXISTS '
            '(SELECT 1 FROM deleted_conversations d WHERE d.actor=t.actor AND d.id=t.thread) '
            'ORDER BY t.rowid DESC LIMIT ?',
            (actor, before, before, PAGE + 1)).fetchall()
        for row in rows[:PAGE]:
            doc = app.unseal(actor, row['id'], row['document'])
            events = []
            if row['status'] == 'succeeded':
                for card in doc.get('connection_cards', []):
                    if isinstance(card, dict) and card.get('provider') in ('x','google','notion','dropbox','slack'):
                        events.append({'operation':card.get('action',''), 'state':'authorization_requested'})
            receipt = doc.get('native_action_receipt') or {}
            if receipt.get('status') in ('verified','opened','dismissed'):
                events.append({'operation':receipt.get('intent',''), 'state':receipt['status']})
            if events:
                records.append({'id':row['id'], 'thread':row['thread'], 'created':row['created'], 'events':events})
    if app.identify() != actor:
        raise app.Rejected('LOGIN_REQUIRED', 401)
    return {'records':records, 'next':rows[PAGE-1]['rowid'] if len(rows)>PAGE else 0}
