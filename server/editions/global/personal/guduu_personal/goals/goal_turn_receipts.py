# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Render goal/idea outcomes only from the transaction's account-scoped readback."""
import json
import re
from guduu_personal.goals import idea_board
from guduu_personal.goals import goal_followup


def plain_idea(text):
    lines=text.strip().splitlines()
    if not lines:return text
    lines[0]=re.sub(r'^(?:標題|\u6807\u9898|點子名稱|\u70b9子名\u79f0|Title)\s*[:：]\s*','',lines[0],flags=re.I)
    for i in range(1,len(lines)):
        if lines[i].strip():
            lines[i]=re.sub(r'^(?:內容|\u5185容|Content)\s*[:：]\s*','',lines[i],flags=re.I)
            break
    return '\n'.join(lines)


def target_idea(decision, ideas):
    """Repair an omitted target only for one exact, complete idea title match."""
    if not decision or decision.get('action')!='create' or decision.get('id'):return decision
    title=goal_followup.normalized(decision.get('title',''))
    matches=[v for v in ideas if v.get('stage')=='inbox' and
             goal_followup.normalized(plain_idea(v['text']).splitlines()[0])==title]
    if len(matches)!=1:return decision
    return {**decision,'id':matches[0]['id'],'revision':matches[0]['revision']}


def strip_idea_add(reply):
    def replace(match):
        try:value=json.loads(match.group(1))
        except (ValueError,TypeError):return match.group(0)
        return '' if isinstance(value,dict) and value.get('intent')=='app.idea_add' else match.group(0)
    return re.sub(r'```guduu-action\s*\n([\s\S]*?)```',replace,reply).strip()


def read(app,c,actor,ident):
    if not ident:return None
    row=c.execute('SELECT document FROM personal_ideas WHERE actor=? AND id=?',(actor,ident)).fetchone()
    return app.unseal(actor,idea_board.KIND+ident,row['document']) if row else None


def render(app,c,actor,doc,surface):
    """Replace unverified mutation prose; never append a conflicting success claim."""
    decision=(doc.get('conversation_judgment') or {}).get('goal')
    idea=(doc.get('conversation_judgment') or {}).get('idea')
    # Use the model's plan language, not the app locale. The content is never translated.
    wording=(decision or {}).get('completion_criteria','') or (idea or {}).get('text','')
    lang = 'ja' if re.search(r'[\u3040-\u30ff]',wording) else 'ko' if re.search(r'[\uac00-\ud7af]',wording) else 'zh' if re.search(r'[\u4e00-\u9fff]',wording) else 'en'
    requested = (doc.get('conversation_judgment') or {}).get('reply_language')
    if requested in ('en', 'zh', 'ja', 'ko'):
        lang = requested
    def copy(en,zh,ja,ko):return {'en':en,'zh':zh,'ja':ja,'ko':ko}[lang]
    stage=(doc.get('conversation_judgment') or {}).get('idea_stage')
    if stage:
        receipt=doc.get('idea_stage_receipt') or {}
        value=read(app,c,actor,receipt.get('id'))
        if not value or value.get('stage')!=stage['stage']:
            return copy('The idea state was not changed. Refresh the idea and try again.', '點子狀態未變更，請重新讀取點子後再試。', 'アイデアの状態は変更されませんでした。更新して再試行してください。', '아이디어 상태가 변경되지 않았습니다. 새로고침 후 다시 시도하세요.')
        return (copy('Marked this idea as not interested for now. Its content is unchanged.', '已將這個點子設為暫不感興趣，內容保持不變。', 'このアイデアを保留にしました。内容は変更していません。', '이 아이디어를 보류했습니다. 내용은 변경하지 않았습니다.') if stage['stage']=='aside' else copy('Restored this idea to your ideas list. Its content is unchanged.', '已將這個點子恢復到點子列表，內容保持不變。', 'アイデアを一覧に戻しました。内容は変更していません。', '아이디어를 목록에 복원했습니다. 내용은 변경하지 않았습니다.'))
    if decision and decision.get('action')=='draft':
        title=decision['title'];criteria=decision.get('completion_criteria','');steps=decision.get('steps',[])
        prefix=copy('Goal draft (not created)','目標草案（尚未建立）','目標の下書き（未作成）','목표 초안 (아직 생성되지 않음)')
    elif decision:
        value=read(app,c,actor,doc.get('goal_receipt'))
        if not value or not value.get('goal'):
            return copy('The goal was not saved. Its current state or association could not be verified. Please clarify whether to create a new goal or update an existing one. No steps were executed.',
                        '目標尚未儲存。這次規劃未通過狀態或關聯核對；請先釐清要建立新目標，還是更新既有目標。步驟尚未執行。',
                        '目標は保存されていません。状態または関連付けを確認できませんでした。新規作成か既存の目標の更新かを指定してください。手順は実行されていません。',
                        '목표가 저장되지 않았습니다. 상태나 연결을 확인하지 못했습니다. 새 목표를 만들지 기존 목표를 수정할지 알려주세요. 단계는 실행되지 않았습니다.')
        goal=value['goal'];title=goal['title'];criteria=goal.get('completion_criteria','');steps=goal.get('milestones',[])
        doc['goal_save_verified']=True
        if decision.get('action')=='complete':
            if goal.get('status')=='completed':
                return copy('Goal completed and verified: ','目標已完成並核對：','目標の完了を確認しました：','목표 완료를 확인했습니다: ')+title
            return copy('The goal is not completed: unfinished steps or required result verification remain. ',
                        '目標尚未完成：仍有未完成步驟或待核對的結果。',
                        '未完了の手順または結果の確認が残っているため、目標は未完了です。',
                        '미완료 단계 또는 결과 확인이 남아 있어 목표가 완료되지 않았습니다. ')+title
        prefix=copy('Goal saved and verified','目標已儲存並核對','目標を保存し確認しました','목표를 저장하고 확인했습니다')
    elif idea:
        value=read(app,c,actor,doc.get('idea_receipt'))
        if not value:return copy('The idea was not saved. Please review the content and try again.','點子尚未儲存，請確認內容後再試。','アイデアは保存されていません。内容を確認して再試行してください。','아이디어가 저장되지 않았습니다. 내용을 확인하고 다시 시도하세요.')
        doc['idea_save_verified']=True
        return copy('Saved this idea:\n\n','已記下這個點子：\n\n','アイデアを保存しました：\n\n','아이디어를 저장했습니다:\n\n')+plain_idea(value['text'])
    else:return strip_idea_add(doc.get('reply',''))
    label=copy('Completion criteria: ','完成標準：','完了條件：','완료 기준: ')
    step_label=copy('Ordered steps: ','步驟（依序）：','手順：','순서대로 진행할 단계: ')
    rows=[]
    for i,step in enumerate(steps):
        owner=copy('you','你','あなた','사용자') if step.get('owner','user')=='user' else 'AI'
        state=copy('complete','已完成','完了','완료') if step.get('completed') else copy('incomplete','未完成','未完了','미완료')
        rows.append(f"{i+1}. {step['title']} ({owner}, {state})\n   {step.get('criteria','')}")
    return prefix+'：'+title+'\n\n'+label+criteria+'\n\n'+step_label+'\n'+'\n'.join(rows)
