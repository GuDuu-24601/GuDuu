# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Actual personal/channel membership, separate from organization authority."""
import hashlib
import json
from urllib.parse import quote
from .service import OrgError


class ChannelAIAuthority:
    def __init__(self, tasks):
        self.tasks = tasks
        self.verifier = tasks.verifier

    def personal_membership_chain(self, token, channel, mxid, event):
        """Verified profile-only replacements belong to the same uninterrupted join.

        Keep aliases for history saved before normalization. Never cross a leave,
        invite, identity change, or a change to non-profile membership content.
        """
        chain = [event['event_id']]
        current = event
        for _ in range(128):
            unsigned = current.get('unsigned', {})
            if not isinstance(unsigned, dict):
                raise OrgError('WORKSPACE_UNAVAILABLE', 503)
            previous_id = unsigned.get('replaces_state')
            if not previous_id:
                return chain
            if not isinstance(previous_id, str) or previous_id in chain:
                raise OrgError('WORKSPACE_UNAVAILABLE', 503)
            previous = self.verifier.transport('/rooms/' + quote(channel, safe='') +
                '/event/' + quote(previous_id, safe=''), token)
            if (not isinstance(previous, dict) or previous.get('event_id') != previous_id
                    or previous.get('room_id', channel) != channel
                    or previous.get('type') != 'm.room.member' or previous.get('state_key') != mxid
                    or not isinstance(previous.get('content'), dict)):
                raise OrgError('WORKSPACE_UNAVAILABLE', 503)
            profile_free = lambda value: {k: v for k, v in value.items() if k not in {'displayname', 'avatar_url'}}
            if (previous['content'].get('membership') != 'join'
                    or current.get('sender') != mxid or previous.get('sender') != mxid
                    or profile_free(current['content']) != profile_free(previous['content'])):
                return chain
            chain.append(previous_id)
            current = previous
        raise OrgError('WORKSPACE_UNAVAILABLE', 503)

    def snapshot(self, token, room, channel, *, write=False):
        # Personal scopes are the real channel ID, never a pretend organization.
        self.verifier.identity(token, channel)
        state = self.tasks.lifecycle._events(token, channel)
        if ('m.room.encryption', '') in state:
            raise OrgError('CHANNEL_AI_ENCRYPTED', 409)
        if room != channel:
            snapshot = self.tasks._snapshot(token, room, channel)
            with self.tasks.service.engine.connect() as conn:
                self.tasks._associated(conn, room)
                self.tasks._guard(conn, room, channel)
            snapshot = dict(snapshot, personal=False)
        else:
            actor = self.verifier.identity(token, channel)
            create_event = state.get(('m.room.create', ''), {})
            create = create_event.get('content', {})
            content = lambda kind: state.get((kind, ''), {}).get('content', {})
            if (create.get('co.guduu.kind') != 'personal' or create.get('room_version') != '11'
                    or create.get('m.federate') is not False or create.get('type')
                    or create.get('co.guduu.organization') or not create_event.get('event_id')
                    or content('m.room.join_rules').get('join_rule') != 'invite'
                    or content('m.room.history_visibility').get('history_visibility') not in {'shared', 'joined', 'invited'}
                    or any(kind == 'm.space.parent' and e.get('content', {}).get('via')
                           for (kind, _), e in state.items())):
                raise OrgError('CHANNEL_AI_SCOPE', 403)
            members = {}
            for (kind, mxid), event in state.items():
                if kind != 'm.room.member' or event['content'].get('membership') != 'join':
                    continue
                address = self.verifier.address(mxid)
                if not address:
                    continue
                binding = event.get('event_id')
                if type(binding) is not str or not binding:
                    raise OrgError('WORKSPACE_UNAVAILABLE', 503)
                name = event['content'].get('displayname')
                chain = self.personal_membership_chain(token, channel, mxid, event)
                members[address] = dict(bindings=[chain[-1]], profile_bindings=chain, name=name[:120] if type(name) is str else address)
            if actor not in members:
                raise OrgError('FORBIDDEN', 403)
            joined = self.verifier.transport('/joined_rooms', token)
            if type(joined) is not dict or channel not in joined.get('joined_rooms', []):
                raise OrgError('FORBIDDEN', 403)
            owner = self.verifier.address(create_event.get('sender', ''))
            if not owner:
                raise OrgError('CHANNEL_AI_SCOPE', 403)
            snapshot = dict(actor=actor, manager=actor == owner, members=members,
                            link=create_event['event_id'], personal=True, owner=owner)
        if len(snapshot['members']) > 200:
            raise OrgError('CHANNEL_AI_MEMBER_LIMIT', 409)
        if write:
            power_event = state.get(('m.room.power_levels', ''), {})
            power = power_event.get('content', {})
            users, events = power.get('users', {}), power.get('events', {})
            if type(users) is not dict or type(events) is not dict:
                raise OrgError('FORBIDDEN', 403)
            own = users.get('@' + snapshot['actor'] + ':' + self.verifier.server_name, power.get('users_default', 0))
            needed = events.get('m.room.message', power.get('events_default', 0))
            if type(own) is not int or type(needed) is not int or own < needed:
                raise OrgError('FORBIDDEN', 403)
        snapshot['fingerprint'] = hashlib.sha256(json.dumps([
            snapshot['actor'], snapshot['members'][snapshot['actor']]['bindings'],
            snapshot['link'], snapshot['manager'], self.audience(snapshot), snapshot.get('self_review_allowed', False), state.get(('m.room.power_levels', ''), {}).get('event_id')
        ], sort_keys=True).encode()).hexdigest()
        return snapshot

    @staticmethod
    def audience(snapshot):
        return {actor: member['bindings'] for actor, member in snapshot['members'].items()}

    @staticmethod
    def visible(snapshot, audience):
        member = snapshot['members'][snapshot['actor']]
        saved = audience.get(snapshot['actor'])
        if snapshot.get('personal') and isinstance(saved, list) and len(saved) == 1:
            return saved[0] in member.get('profile_bindings', member['bindings'])
        return saved == member['bindings']
