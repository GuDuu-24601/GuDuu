# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Separate source revocation from ordinary goal progress at reply delivery."""
from guduu_personal.context import conversation_associations as associations
from guduu_personal.goals import goal_followup


def goal_shape(goal):
    # Completion flags, receipts, blockers and execution state may advance while
    # a reply runs. Source edits and replacement plans invalidate its context.
    return {key: goal.get(key) for key in ('id', 'title', 'completion_criteria')} | {
        'steps': [{key: step.get(key) for key in
                   ('id', 'title', 'criteria', 'owner', 'depends_on', 'operation')}
                  for step in goal.get('steps', [])]}


def check(app, c, actor, account, candidates, goals, natural=False, ideas=()):
    live_goals = {g['id']: g for g in goal_followup.context(app, c, actor, '')}
    live_ideas={v['id']:v for v in goal_followup.idea_context(app,c,actor)}
    if any(live_ideas.get(v['id'])!=v for v in ideas):return False,False
    changed = False
    for goal in goals:
        current = live_goals.get(goal['id'])
        if current is None or goal_shape(current) != goal_shape(goal):
            return False, False
        changed |= current['revision'] != goal['revision']
    live = {v['id']: v for v in associations.sources(app, c, actor, account, natural)}
    for candidate in candidates:
        if candidate['kind'] != 'goal':
            if not associations.fresh(app, c, actor, account, [candidate], natural):
                return False, False
            continue
        current = live.get(candidate['id'])
        stable = ('id', 'kind', 'title', 'turn', 'criteria')
        if current is None or any(candidate.get(k) != current.get(k) for k in stable):
            return False, False
        if associations.original(app, c, actor, candidate['turn']) != candidate['original']:
            return False, False
        changed |= candidate['revision'] != current['revision']
    return True, changed


def notice(surface):
    language = (surface or {}).get('settings', {}).get('language', 'en')
    return {
        'zh-Hant': '回覆生成期間，目標進度已更新。以上依據請求開始時的狀態；本次未套用舊版本的目標變更，請查看目標中的最新進度。',
        'ja': '回答の生成中に目標の進捗が更新されました。上記はリクエスト開始時の状態に基づきます。古い状態からの変更は適用していません。目標の最新の進捗をご確認ください。',
        'ko': '답변 생성 중 목표 진행 상황이 업데이트되었습니다. 위 답변은 요청 시작 시점의 상태를 기준으로 합니다. 이전 상태에 따른 변경은 적용하지 않았습니다. 목표의 최신 진행 상황을 확인해 주세요.',
    }.get(language, 'Goal progress changed while this reply was being generated. The answer uses the request-start snapshot; goal changes based on that snapshot were not applied. Check the goal for its latest progress.')
