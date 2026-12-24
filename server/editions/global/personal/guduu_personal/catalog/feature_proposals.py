# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Prepare inert setting cards from an authorized live read, never model tokens."""
import copy
import json
import re
from guduu_personal.execution.tool_protocol import Tool, invoke
from guduu_personal.catalog import feature_cards

CARDS = re.compile(r'```guduu-action\s*\n([\s\S]*?)```')
INTENTS = ('app.feature_update', 'app.feature_manage')

# Unambiguous explicit review requests can use the same live preparation path
# even when the requested value is already saved. Other wording uses the model.
FEED_REVIEW = re.compile(
    r'(?:please\s+)?(?:show|give) me (?:a|the) confirmation card to '
    r'(?P<direction>stop|start) using my (?P<section>personal|work) (?:interest |saved )?tag '
    r'(?P<name>.{1,100}?) for feed recommendations(?: only)?[.!]?', re.I)


COLLECTION_REVIEW = re.compile(
    r'(?:please\s+)?create a bookmark collection named '
    r'(?P<name>[\w -]{1,100})\.\s+show me the confirmation card first[.!]?', re.I)


DAILY_REVIEW = re.compile(
    r'(?:please )?(?:set|change) (?:only )?my daily goal review(?: time)? to '
    r'(1[0-2]|[1-9])(?::00)?\s*(am|pm)(?: in my current time zone)?[.!]?'
    r'(?:\s*keep (?:all other settings|my quiet hours and background review intervals unchanged)[.!]?)?'
    r'(?:\s*show (?:me )?the confirmation card(?: first)?[.!]?)?', re.I)


class Session:
    def __init__(self, tools, surface, request=""):
        self.request = request
        self.reader = next((tool for tool in tools if tool.name == 'feature_state'), None)
        self.surface = surface or {}
        self.prepared = []
        self.recovery_pending = False
        self.attempted = False
        self.read_error = False
        self.validation_hint = None

    def tools(self):
        if not self.reader or self.surface.get('version') != 3 or not any(v in self.surface.get('actions', []) for v in INTENTS):
            return []
        return [Tool('prepare_feature_change',
            'Read live owner settings and prepare an inert confirmation card. No settings are changed. Copy the returned card exactly; never supply a token or context yourself.',
            {'command': {'description': 'JSON string containing the flat command object, e.g. {"operation":"interest_preferences","enabled":false}. Only explicitly requested changes.', 'required': True, 'max': 12000}}, self.prepare)]

    async def requested_review(self):
        time_request = DAILY_REVIEW.fullmatch(self.request.strip())
        if time_request and self.tools():
            hour = int(time_request[1]) % 12 + (12 if time_request[2].lower() == 'pm' else 0)
            try:
                result = await self.prepare({'command': json.dumps({
                    'operation': 'goal_schedule', 'settings': {'hour': hour}})})
            except ValueError:
                return None
            return 'Review the new daily goal review time before saving.\n\n```guduu-action\n' + json.dumps(result['card'], ensure_ascii=False) + '\n```'
        match = COLLECTION_REVIEW.fullmatch(self.request.strip())
        if not match:
            return await self.requested_feed_review()
        if not self.tools() or not match['name'].strip():
            return None
        command = {'operation': 'folder_create', 'name': match['name'].strip()}
        try:
            result = await self.prepare({'command': json.dumps(command)})
        except ValueError:
            return None
        return 'Review the collection name before creating it.\n\n' + (
            '```guduu-action\n' + json.dumps(result['card'], ensure_ascii=False) + '\n```')

    async def requested_feed_review(self):
        match = FEED_REVIEW.fullmatch(self.request.strip())
        if not match or not self.tools() or not self.surface.get('interest_tag_controls'):
            return None
        # Pass a name explicitly, so a name resembling another tag's ID cannot
        # select that other tag. Never use a loose match or change live settings.
        command = {'operation':'interest_tag_feed','section':match['section'].lower(),
                   'id':match['name'].strip().strip('"“”'),'enabled':match['direction'].lower()=='start'}
        try:
            result = await self.prepare({'command':json.dumps(command)}, exact_name=True)
        except ValueError:
            return None
        return 'Review this Feed setting on the confirmation card.\n\n```guduu-action\n' + json.dumps(result['card'],ensure_ascii=False) + '\n```'

    async def prepare(self, arguments, *, exact_name=False):
        self.attempted = True
        self.read_error = False
        self.validation_hint = None
        try:
            command = json.loads(arguments['command'])
            if (type(command) is dict and command.get('operation') == 'routine_save' and type(command.get('routine')) is dict
                    and command['routine'].get('id') == ''):
                import uuid
                command['routine'] = {**command['routine'], 'id': str(uuid.uuid4())}
            class Validation:
                Rejected = ValueError
            operation = feature_cards.validate(Validation, command)
            feature = feature_cards.feature_for(operation)
            intent = 'app.feature_manage' if feature in ('skills', 'reasoning') else 'app.feature_update'
            if intent not in self.surface.get('actions', []) or not self.surface.get('context') or not self.reader:
                raise ValueError('ACTION_UNAVAILABLE')
            if feature == 'routines' and not self.surface.get('routine_cards'):
                raise ValueError('ACTION_UNAVAILABLE')
            if operation == 'routine_save':
                # Sign and digest the same normalized content the server stores.
                from guduu_personal.goals import routines
                if 'page' in command['routine'] and not self.surface.get('routine_pages'):
                    raise ValueError('ACTION_UNAVAILABLE')
                command['routine'] = routines.validate(Validation, command['routine'])
            self.read_error = True
            state = await invoke(self.reader, self.reader.validate({'feature': feature}))
            if (type(state) is not dict or state.get('feature') != feature or
                    type(state.get('token')) is not str or not re.fullmatch(r'[a-f0-9]{64}', state['token']) or
                    type(state.get('value')) is not dict):
                raise ValueError('FEATURE_STATE_UNAVAILABLE')
            self.read_error = False
            if operation == 'goal_schedule':
                from guduu_personal.goals import goal_followup
                schedule = state['value']['schedule']
                fields = set(goal_followup.DEFAULT_SETTINGS) | {'review_periods'}
                changes = command['settings']
                if not changes or changes.keys() - fields:
                    raise ValueError('INVALID_SCHEDULE')
                merged = {key: value for key, value in schedule.items() if key in fields}
                merged.update(changes)
                goal_followup.validate_schedule(Validation, merged)
                command['settings'] = merged
            if operation in ('interest_tag_enabled','interest_tag_feed'):
                if not self.surface.get('interest_tag_controls'):
                    raise ValueError('ACTION_UNAVAILABLE')
                tags = state['value'].get('profile', {}).get(command['section'], [])
                identifiers = {tag['id'] for tag in tags}
                if exact_name or command['id'] not in identifiers:
                    matches = [tag for tag in tags if tag['name'].casefold() == command['id'].strip().casefold()]
                    if len(matches) != 1:
                        named = [{'id':tag['id'],'name':tag['name']} for tag in tags if tag['name'].strip() and
                                 re.search(r'(?<!\w)' + re.escape(tag['name']) + r'(?!\w)', self.request, re.I)]
                        self.validation_hint = 'The settings read succeeded. Correct the command using the requested tag in value.profile. Ask if ambiguous.'
                        if named:
                            self.validation_hint += ' Live tags named in the request: ' + json.dumps(named[:8], ensure_ascii=False)
                        raise ValueError('UNKNOWN_TAG')
                    command['id'] = matches[0]['id']
            card = {'intent': intent, 'title': 'Review settings change',
                    'params': {'context': self.surface['context'], 'token': state['token'], 'command': command}}
            self.prepared.append(copy.deepcopy(card))
            return {'card': card, 'current': state['value'], 'executed': False, 'requires_confirmation': True}
        except (ValueError, KeyError, TypeError):
            raise ValueError('FEATURE_PREPARATION_FAILED: verify the command and read current settings; do not invent a confirmation token') from None

    async def bind(self, reply):
        """Materialize a proposed command, not authority, before final validation.

        An inert command may come in a card instead of a tool call. Read through
        the same authorized handler and replace only that card's state binding.
        This never executes the command or accepts caller-supplied state tokens.
        """
        if not self.tools():
            return reply
        matches = []
        for match in CARDS.finditer(reply):
            try:
                card = json.loads(match[1])
            except ValueError:
                continue
            if isinstance(card, dict) and card.get('intent') in INTENTS:
                matches.append((match, card))
        if len(matches) != 1:
            return reply
        match, card = matches[0]
        if card in self.prepared:
            return reply
        params = card.get('params')
        if not isinstance(params, dict) or not isinstance(params.get('command'), dict):
            return reply
        try:
            result = await self.prepare({'command': json.dumps(params['command'])})
        except ValueError:
            return reply
        return reply[:match.start()] + '```guduu-action\n' + json.dumps(result['card'], ensure_ascii=False) + '\n```' + reply[match.end():]

    def validate(self, reply):
        cards = []
        for raw in CARDS.findall(reply):
            try:
                card = json.loads(raw)
            except ValueError:
                if any(intent in raw for intent in INTENTS):
                    self.attempted = True
                    self.recovery_pending = True
                continue
            if isinstance(card, dict) and card.get('intent') in INTENTS:
                self.attempted = True
                cards.append(card)
        if len(cards) == 1 and cards[0] in self.prepared:
            self.recovery_pending = False
            return None
        if not cards and not self.prepared and (not self.recovery_pending or self.read_error):
            return None
        self.recovery_pending = True
        error = {'error': 'UNVERIFIED_FEATURE_PROPOSAL', 'executed': False,
                 'recovery': 'Call prepare_feature_change with the explicitly requested command encoded as a JSON string. It reads real settings and returns a bound card. Copy that exact card into a guduu-action block. Never invent a token or context. No setting was changed. If the read fails, explain the failure without claiming a card is ready.'}
        if self.validation_hint:
            error['recovery'] = self.validation_hint
        if self.prepared:
            error.update(card=self.prepared[-1], recovery='Return this exact prepared card in a guduu-action block. No setting was changed; user confirmation is still required.')
        return error
