# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One channel conversation facade, independent of the private main-AI panel."""
from sqlalchemy import select
from .channel_ai_schema import executions
from .channel_ai_contract import digest
from .service import OrgError


class ChannelAIService:
    def __init__(self, conversation, execution):
        self.conversation, self.execution = conversation, execution
        self.agent = None

    def read(self, token, room, channel, source_turn=None):
        snapshot = self.conversation.authority.snapshot(token, room, channel)
        result = self.conversation.read(token, room, channel)
        result['members'] = [dict(address=a, name=m['name']) for a, m in snapshot['members'].items()]
        result['can_manage'] = snapshot['manager']
        result['self_review_allowed'] = snapshot.get('personal', False) or snapshot.get('self_review_allowed', False)
        result['execution'] = None
        for turn in result['turns']:
            if turn['result'] and turn['result']['plan']:
                turn['plan_digest'] = digest(turn['result']['plan'])
        with self.conversation.engine.connect() as conn:
            confirmed = set(conn.execute(select(executions.c.turn_id).where(
                *self.conversation.where(executions, room, channel))).scalars())
        selected=next((t for t in result['turns'] if t['id']==source_turn),None) if source_turn else None
        if source_turn and selected is None:raise OrgError('TASK_CHANGED',409)
        selected_id=(selected.get('semantic_target') or selected['id']) if selected else None
        for turn in reversed(result['turns']):
            if selected_id and turn['id']!=selected_id:continue
            if turn['id'] in confirmed and turn.get('plan_digest'):
                result['execution'] = self.execution.read(token, room, channel, turn['id'])
                if result['execution']:
                    break
        if room == channel and self.agent:
            agent_view=self.agent.view(token,room,selected_id)
            if agent_view:result['execution']=agent_view
        if self.conversation.authority.snapshot(token, room, channel) != snapshot:
            raise OrgError('TASK_CHANGED', 409)
        return result

    def send(self, token, room, channel, revision, identity, text, model):
        self.conversation.send(token, room, channel, revision, identity, text, model)
        return self.read(token, room, channel)

    def confirm(self, token, room, channel, turn, plan_digest, reviewer):
        self.execution.confirm(token, room, channel, turn, plan_digest, reviewer)
        return self.read(token, room, channel)

    def advance(self, token, room, channel, turn):
        self.execution.advance(token, room, channel, turn)
        return self.read(token, room, channel)

    def accept(self, token, room, channel, turn, revision):
        self.execution.accept(token, room, channel, turn, revision)
        return self.read(token, room, channel)
