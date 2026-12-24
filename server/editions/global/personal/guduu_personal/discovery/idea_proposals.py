# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Build inert, revision-bound idea proposals from the authorized full snapshot."""
import json
import re
from guduu_personal.execution.agent_loop import Tool

CARDS = re.compile(r'```guduu-action\s*\n([\s\S]*?)```')
INTENTS = ('app.idea_edit', 'app.idea_delete')

class Session:
    def __init__(self, data, surface):
        self.ideas = {v['id']: dict(v) for v in (data or {}).get('ideas', [])}
        self.surface = surface or {}
        self.prepared = []
        self.requested_card = None
        self.recovery_pending = False
        self.preparation_error = None

    def requested_delete(self, text):
        """Bind an explicit confirmation-card request to one complete owner title."""
        if self.surface.get('version') != 3 or 'app.idea_delete' not in self.surface.get('actions', []):
            return None
        request = re.fullmatch(
            r"(?:please\s+)?(?:show|give) me (?:a|the) delet(?:e|ion) confirmation card for "
            r"(?:(?:my|the) )?(?:saved )?idea (.+?)"
            r"(?:\.\s*wait for my confirmation before deleting it)?[.!]?",
            text.strip(), re.I)
        if not request:
            return None
        item = self.named_item(request[1])
        if not item or item.get('goal') or not item.get('revision'):
            return None
        self.requested_card = self.delete({'id': item['id']})['card']
        return self.requested_card

    def named_item(self, title):
        from guduu_personal.goals.goal_turn_receipts import plain_idea
        title = title.strip().casefold()
        matches = []
        for item in self.ideas.values():
            lines = plain_idea(item['text']).splitlines()
            if not lines:
                continue
            first = lines[0].strip().casefold()
            if first == title or (len(lines) == 1 and first.partition(': ')[0] == title):
                matches.append(item)
        return matches[0] if len(matches) == 1 else None

    def tools(self):
        if self.surface.get('version') != 3 or not self.ideas:
            return []
        result = []
        if 'app.idea_edit' in self.surface.get('actions', []):
            result.append(Tool('prepare_idea_edit',
                'Prepare an inert edit confirmation card. Reads the authorized full idea snapshot. Supply the exact unique original substring and replacement; the application preserves every other character, including the title, and supplies the real revision. Never performs a write. Copy the returned card exactly into your final answer.',
                {'id': {'description':'Exact idea ID', 'required':True, 'max':100},
                 'before': {'description':'Exact unique substring to change in the full original text', 'required':True, 'max':4000},
                 'after': {'description':'Replacement for that substring only', 'required':True, 'max':4000}}, self.prepare_edit))
        if 'app.idea_delete' in self.surface.get('actions', []):
            result.append(Tool('prepare_idea_delete',
                'Prepare an inert delete confirmation card for an explicitly requested existing idea. Supplies its real revision; does not delete. Copy the returned card exactly.',
                {'id': {'description':'Exact owner idea ID from idea_search, or use title instead', 'max':100},
                 'title': {'description':'Exact complete title, only if unique. Supply exactly one of id and title.', 'max':4000}}, self.prepare_delete))
        return result

    def prepare(self, handler, args):
        self.preparation_error = None
        try:
            return handler(args)
        except ValueError as exc:
            # Only an actual tool failure can discharge a rejected proposal.
            self.preparation_error = str(exc)
            raise

    def prepare_edit(self, args):
        return self.prepare(self.edit, args)

    def prepare_delete(self, args):
        return self.prepare(self.delete, args)

    def item(self, identifier):
        item = self.ideas.get(identifier)
        if not item:
            raise ValueError('UNKNOWN_ID: use idea_search with words from the title, then use the returned ID')
        if item.get('goal') or not item.get('revision'):
            raise ValueError('IDEA_UNAVAILABLE')
        return item

    def card(self, item, intent, text=None):
        if intent not in self.surface.get('actions', []):
            raise ValueError('ACTION_UNAVAILABLE')
        params = {k:item[k] for k in ('id', 'revision')}
        params['context'] = self.surface['context']
        if text is not None: params['text'] = text
        card = dict(intent=intent, title='Review idea change' if text is not None else 'Review idea deletion', params=params)
        self.prepared.append(card)
        return {'card':card, 'executed':False, 'requires_confirmation':True}

    def edit(self, args):
        item = self.item(args['id']); original = item['text']
        if original.count(args['before']) != 1:
            raise ValueError('EDIT_SUBSTRING_NOT_UNIQUE: read idea_details and use an exact unique substring')
        replacement = original.replace(args['before'], args['after'], 1)
        if not replacement.strip() or len(replacement)>4000 or '\x00' in replacement or replacement==original:
            raise ValueError('INVALID_IDEA_REPLACEMENT')
        return self.card(item, 'app.idea_edit', replacement)

    def delete(self, args):
        if set(args) == {'title'}:
            item = self.named_item(args['title'])
            if not item:
                raise ValueError('NO_UNIQUE_TITLE: use idea_search to disambiguate')
            return self.card(self.item(item['id']), 'app.idea_delete')
        if set(args) != {'id'}:
            raise ValueError('Provide exactly one of id and title')
        return self.card(self.item(args['id']), 'app.idea_delete')

    def validate(self, reply):
        if '<guduu_action' in reply and re.search(r'"tool"\s*:\s*"prepare_idea_(?:edit|delete)"', reply):
            self.recovery_pending = True
        cards=[]
        for raw in CARDS.findall(reply):
            try: card=json.loads(raw)
            except ValueError: continue
            if isinstance(card,dict) and card.get('intent') in INTENTS: cards.append(card)
        if not cards:
            if not self.prepared and (not self.recovery_pending or self.preparation_error):
                return None
        elif len(cards)==1 and cards[0] in self.prepared and (self.requested_card is None or cards[0] == self.requested_card):
            self.recovery_pending = False
            return None
        self.recovery_pending = True
        if self.requested_card:
            return {'error':'EXPECTED_PREPARED_CARD', 'executed':False, 'card':self.requested_card,
                    'recovery':'Return the supplied card verbatim in a guduu-action block. No further tool call is needed.'}
        return {'error':'UNVERIFIED_IDEA_PROPOSAL', 'executed':False,
                'recovery':'The request remains unresolved. Do not end with an apology, a promise to verify, or an unsupported claim that editing is unavailable. Call the registered preparation tool now using <guduu_action> tool transport. After success, return its exact card. Do not invent revisions or rewrite the original. Use prepare_idea_edit with id, exact before substring and after replacement, or prepare_idea_delete for an explicitly requested deletion. Read idea_details if needed. Copy the returned card exactly. If the preparation tool is not available, explain that limitation without a card. No write has occurred.'}
