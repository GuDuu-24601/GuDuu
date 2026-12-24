# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from guduu_personal.goals.task_dispatch import dispatched_task


def test_route_is_only_for_owner_and_exact_bound_identity():
    event = {'sender': '@owner:test', 'content': {'msgtype': 'm.text', 'body': '確認執行',
        'co.guduu.personal_task_dispatch.v1': {'version': 1, 'target': '@ai:test', 'text': '確認執行'}}}
    assert dispatched_task(event, '@owner:test', '@ai:test')
    assert not dispatched_task(event, '@other:test', '@ai:test')
    assert not dispatched_task(event, '@owner:test', '@other-ai:test')
    assert not dispatched_task({'sender': '@owner:test', 'content': {'msgtype': 'm.text', 'body': '你好'}}, '@owner:test', '@ai:test')


def test_invalid_marker_cannot_suppress_normal_chat():
    for marker in [None, [], {}, {'version': 1, 'target': '@ai:test', 'text': ''},
                   {'version': 1, 'target': '@ai:test', 'text': 'x' * 4001}]:
        assert not dispatched_task({'sender': '@owner:test', 'content': {'msgtype': 'm.text',
            'co.guduu.personal_task_dispatch.v1': marker}}, '@owner:test', '@ai:test')
