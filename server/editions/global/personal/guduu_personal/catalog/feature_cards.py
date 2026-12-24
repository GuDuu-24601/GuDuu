# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Typed confirmed adapters for existing owner settings; no new authority or replay."""
import copy
import hashlib
import json
import uuid
from guduu_personal.files import library_collections as library
from guduu_personal.discovery import feed_interests
from guduu_personal.accounts import personalization
from guduu_personal.accounts import account_actions
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_notifications
from guduu_personal.memory import history_recall
from guduu_personal.goals import goal_replanning
from guduu_personal.catalog import skills
from guduu_personal.catalog import skill_discovery
from guduu_personal.goals import routines

FEATURES=('library','interests','reminders','skills','reasoning','routines')
SCHEMAS={
 'folder_create':{'name'},'folder_rename':{'id','name'},'folder_delete':{'id'},
 'bookmark_set':{'turn','folder'},'bookmark_remove':{'turn'},
 'interest_tag_enabled':{'section','id','enabled'}, 'interest_tag_feed':{'section','id','enabled'},
 'interest_preferences':{'enabled'},'interest_accept':{'id','name'},'interest_reject':{'id'},
 'goal_schedule':{'settings'},'goal_delivery':{'enabled'},
 'history_recall_settings':{'enabled'},'goal_reasoning_settings':{'enabled'},
 'skill_install':{'id'},'skill_auto':{'enabled'},'skill_toggle':{'id','enabled'},'skill_remove':{'id'},
 'skill_save':{'id','name','description','content','enabled'},
 'routine_save':{'routine'},'routine_pause':{'id'},'routine_delete':{'id'},'routine_run_now':{'id'},
}

def state(app,c,actor,feature):
    if feature not in FEATURES:raise app.Rejected('INVALID_REQUEST')
    if feature=='library':
        row=c.execute('SELECT revision,document FROM library_collections WHERE actor=?',(actor,)).fetchone()
        value=app.unseal(actor,library.KIND,row['document']) if row else {'folders':[],'bookmarks':[]}
        value={'revision':row['revision'] if row else '',**value}
        original_count=len(value['bookmarks'])
        value['bookmarks']=[v for v in value['bookmarks'] if library.accessible(c,actor,v['turn'])]
        value['inaccessible_bookmarks']=original_count-len(value['bookmarks'])
    elif feature=='interests':
        account=app.account(c,actor)
        value={'revision':account['revision'],**feed_interests.projection(account),'profile':personalization.snapshot(account)}
    elif feature=='skills':
        account=app.account(c,actor)
        value={'revision':account['revision'],'auto':account.get('skill_auto',True),'installable':skill_discovery.projection(account)['catalog'],'items':[{k:v.get(k) for k in ('id','name','description','enabled','source','version','missing')} for v in skills.catalog(account)]}
    elif feature=='reasoning':
        account=app.account(c,actor)
        value={'revision':account['revision'],'history':history_recall.settings(account),'replanning':goal_replanning.settings(account)}
    elif feature=='routines':
        value=routines.projection(app,c,actor)
    else:
        delivery=goal_notifications.settings(app,c,actor)
        value={'schedule':goal_followup.settings(app,c,actor),'delivery':{k:delivery[k] for k in ('revision','enabled','room','language')}}
    token=hashlib.sha256(json.dumps([actor,feature,value],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return {'feature':feature,'token':token,'value':value,'version':1}

def feature_for(op):
    if op.startswith(('folder_','bookmark_')):return 'library'
    if op.startswith('interest_'):return 'interests'
    if op.startswith('skill_'):return 'skills'
    if op in ('history_recall_settings','goal_reasoning_settings'):return 'reasoning'
    if op.startswith('routine_'):return 'routines'
    return 'reminders'

def validate(app,command):
    if type(command) is not dict or type(command.get('operation')) is not str:raise app.Rejected('INVALID_REQUEST')
    op=command['operation']
    from guduu_personal.catalog import launch_policy
    if not launch_policy.allowed('feature_commands', op):raise app.Rejected(launch_policy.ERROR,403)
    if op not in SCHEMAS or set(command)!=SCHEMAS[op]|{'operation'}:raise app.Rejected('INVALID_REQUEST')
    for key in ('id','turn','folder','name'):
        if key in command and (type(command[key]) is not str or len(command[key])>100):raise app.Rejected('INVALID_REQUEST')
    for key,limit in (('description',200),('content',8000)):
        if key in command and (type(command[key]) is not str or not 1<=len(command[key].strip())<=limit):raise app.Rejected('INVALID_REQUEST')
    if 'enabled' in command and type(command['enabled']) is not bool:raise app.Rejected('INVALID_REQUEST')
    if op in ('interest_tag_enabled','interest_tag_feed') and command['section'] not in ('personal','work'):
        raise app.Rejected('INVALID_REQUEST')
    if op=='goal_schedule' and type(command['settings']) is not dict:raise app.Rejected('INVALID_REQUEST')
    if op=='routine_save':routines.validate(app,command['routine'])
    if op in ('routine_pause','routine_delete','routine_run_now') and not routines.valid_id(command['id']):raise app.Rejected('INVALID_REQUEST')
    return op

def read(app,actor,feature):
    with app.database() as c:return state(app,c,actor,feature)

def handle(app,actor,body):
    if type(body.get('revision')) is not str:raise app.Rejected('INVALID_REQUEST')
    if body.get('action')=='feature_card_state':
        if set(body)!={'action','revision','feature'} or type(body['feature']) is not str:raise app.Rejected('INVALID_REQUEST')
        return {'feature_state':read(app,actor,body['feature'])}
    signed=type(body.get('command')) is dict and body['command'].get('operation')=='routine_save'
    fields={'action','revision','token','command','consent'}|({'device_proof'} if signed and 'device_proof' in body else set())
    if set(body)!=fields or body['action']!='feature_card_apply' or body['consent'] is not True or type(body['token']) is not str:raise app.Rejected('INVALID_REQUEST')
    command=body['command'];op=validate(app,command);feature=feature_for(op)
    before=read(app,actor,feature)
    if before['token']!=body['token']:raise app.Rejected('CHANGED',409)
    value=before['value'];args={k:v for k,v in command.items() if k!='operation'}
    if feature=='library':
        if value['inaccessible_bookmarks']:raise app.Rejected('LIBRARY_RESOURCE_UNAVAILABLE',409)
        if 'name' in args:args['name']=args['name'].strip()
        proposed=copy.deepcopy(value);folders=proposed['folders'];bookmarks=proposed['bookmarks']
        if op=='folder_create':folders.append({'id':uuid.uuid4().hex,'name':args['name']})
        elif op in ('folder_rename','folder_delete'):
            folder=next((v for v in folders if v['id']==args['id']),None)
            if folder is None:raise app.Rejected('CHANGED',409)
            if op=='folder_rename':folder['name']=args['name']
            else:
                folders.remove(folder)
                for v in bookmarks:
                    if v['folder']==args['id']:v['folder']=''
        else:
            if op=='bookmark_remove' and not any(v['turn']==args['turn'] for v in bookmarks):raise app.Rejected('CHANGED',409)
            bookmarks[:]=[v for v in bookmarks if v['turn']!=args['turn']]
            if op=='bookmark_set':bookmarks.append(args)
        result=library.handle(app,actor,{'action':'personal_library_collection','revision':value['revision'],'mode':'write','folders':folders,'bookmarks':bookmarks})['library_collection']
        if result['folders']!=sorted(folders,key=lambda v:v['id']) or result['bookmarks']!=sorted(bookmarks,key=lambda v:v['turn']):raise app.Rejected('RESULT_UNCONFIRMED',409)
        expected_revision=result['revision']
    elif feature=='interests':
        request = {'action':op,'revision':value['revision'],**args}
        if op in ('interest_tag_enabled','interest_tag_feed'):
            tags = copy.deepcopy(value['profile'][args['section']])
            target = next((tag for tag in tags if tag['id'] == args['id']), None)
            if target is None:
                raise app.Rejected('CHANGED',409)
            target['enabled' if op == 'interest_tag_enabled' else 'feed'] = args['enabled']
            request = {'action':'personalization_save','revision':value['revision'],'section':args['section'],'value':tags}
        with app.database() as c:
            account=app.account(c,actor)
            result=account_actions.handle(app,c,actor,account,request)
        expected_revision=result['revision']
    elif feature=='skills':
        if op=='skill_install':
            item=next((v for v in value['installable'] if v['id']==args['id']),None)
            if not item or item['provider']!='github' or item['price']!=0:raise app.Rejected('INVALID_REQUEST')
            try:
                with app.database() as c:
                    account=app.account(c,actor)
                    full=next((v for v in skill_discovery.REGISTRY+account.get('skill_candidates',[]) if v['id']==args['id']),None)
                if not full or skill_discovery.public_info(full)!=item:raise app.Rejected('CHANGED',409)
                installed,result=skill_discovery.install(app,actor,full,value['revision'])
            except skill_discovery.Unavailable:raise app.Rejected('SKILL_INSTALL_UNAVAILABLE',409) from None
            if installed.get('provenance')!=item:raise app.Rejected('RESULT_UNCONFIRMED',409)
        elif op=='skill_auto':result=skill_discovery.handle(app,actor,{'action':op,'revision':value['revision'],**args})
        else:
            with app.database() as c:
                account=app.account(c,actor)
                result=account_actions.handle(app,c,actor,account,{'action':op,'revision':value['revision'],**args})
        expected_revision=result['revision']
    elif feature=='reasoning':
        handler=history_recall.configure if op=='history_recall_settings' else goal_replanning.configure
        handler(app,actor,{'action':op,'revision':value['revision'],**args})
        after=read(app,actor,feature)
        selected=after['value']['history' if op=='history_recall_settings' else 'replanning']
        if selected['enabled']!=args['enabled']:raise app.Rejected('RESULT_UNCONFIRMED',409)
        return {'feature_state':after,'feature_receipt':{'operation':op,'status':'saved','before_token':before['token'],'after_token':after['token']}}
    elif feature=='routines':
        expected=value['revision']
        if op=='routine_save':routines.save(app,actor,routines.validate(app,args['routine']),body.get('device_proof'),expected)
        elif op=='routine_pause':routines.pause(app,actor,args['id'],expected)
        elif op=='routine_delete':routines.delete(app,actor,args['id'],expected)
        else:routines.run_now(app,actor,args['id'],expected)
        after=read(app,actor,feature)
        item=next((v for v in after['value']['items'] if v['id']==args.get('id',args.get('routine',{}).get('id'))),None)
        confirmed={'routine_save':lambda:item is not None and item['enabled'] and item['digest']==routines.digest(routines.validate(app,args['routine'])),
                   'routine_pause':lambda:item is not None and not item['enabled'],
                   'routine_delete':lambda:item is None,
                   'routine_run_now':lambda:item is not None and any(r['manual'] for r in item['runs'])}[op]()
        if not confirmed:raise app.Rejected('RESULT_UNCONFIRMED',409)
        return {'feature_state':after,'feature_receipt':{'operation':op,'status':'saved','before_token':before['token'],'after_token':after['token']}}
    elif op=='goal_schedule':
        result=goal_followup.handle_settings(app,actor,{'action':op,'revision':value['schedule']['revision'],**args})
        expected_revision=result['goal_schedule']['revision']
    else:
        old=value['delivery']
        if args['enabled'] and not old['room']:raise app.Rejected('PRIVATE_PAIR_REQUIRED',409)
        result=goal_notifications.configure(app,actor,{'action':op,'revision':old['revision'],'enabled':args['enabled'],'room':old['room'],'language':old['language']})
        expected_revision=result['goal_delivery']['revision']
    # The underlying handlers recheck identity and CAS in their write transaction.
    after=read(app,actor,feature)
    actual=after['value'] if feature!='reminders' else after['value']['schedule' if op=='goal_schedule' else 'delivery']
    if actual['revision']!=expected_revision:raise app.Rejected('RESULT_UNCONFIRMED',409)
    if op in ('interest_tag_enabled','interest_tag_feed') and actual['profile'][args['section']] != tags:
        raise app.Rejected('RESULT_UNCONFIRMED',409)
    return {'feature_state':after,'feature_receipt':{'operation':op,'status':'saved','before_token':before['token'],'after_token':after['token']}}

def prompt(surface):
    if not surface or 'app.feature_update' not in surface.get('actions',[]):return ''
    extended='app.feature_manage' in surface.get('actions',[])
    from guduu_personal.catalog import launch_policy
    schemas={k:v for k,v in SCHEMAS.items() if launch_policy.allowed('feature_commands', k) and (extended or feature_for(k) not in ('skills','reasoning'))}
    tag_guidance = ''
    if surface.get('interest_tag_controls'):
        tag_guidance = ('For a saved tag, read feature_state(interests), find its exact section and id in value.profile. '
                        'Use only the listed tag commands; ask if the target is ambiguous. '
                        'interest_preferences controls discovery globally. ')
    else:
        for operation in ('interest_tag_enabled','interest_tag_feed'):
            schemas.pop(operation,None)
    routine_guidance=''
    if surface.get('routine_cards'):
        routine_guidance=('Routines run one tool-free model call per scheduled slot and deliver the text privately; they never browse, read accounts or act. '
            'For an explicit routine request, read feature_state(routines) and feature_state(reminders) first. routine_save takes routine={id,name,instruction,schedule}; '
            'use id "" for a new routine or the exact existing id to replace one; schedule={timezone,hour 0-23,minute 0-59,weekdays: ISO 1=Monday..7=Sunday}; '
            'default timezone to the reminder schedule timezone unless the owner names one. Saving or changing a routine needs the owner to confirm the exact content on the card '
            '(and sign on a paired device where required); pausing revokes that approval. routine_run_now runs an approved routine once now (limited per day). '
            'Report availability and recent runs from feature_state; a blocked run with privacy_gateway_rejected means the local privacy gateway refused it before anything was sent. ')
        from guduu_personal.goals import page_watch
        if surface.get('routine_pages') and page_watch.released():
            routine_guidance+=('To watch one public web page for the owner (a price, stock or a new announcement), add page="exact https URL from the owner" to routine; '
                'the instruction states what the owner wants to hear about. It is checked at most once a day at the scheduled time, up to '+str(page_watch.MAX_WATCHES)+' pages. '
                'An unchanged page makes no model call; a first check or a change makes one, and the owner is notified only on a match. '
                'Never guess the address: ask for it if it is missing. Pages that need sign-in, or that show content only through scripts, cannot be watched, and only the first part of a long page is compared. '
                'Runs with reason page_unchanged or page_no_match worked without a match; a blocked run with a reason starting page: could not read the page. Mail and accounts cannot be watched. ')
    else:
        for operation in ('routine_save','routine_pause','routine_delete','routine_run_now'):
            schemas.pop(operation,None)
    return ('\nSHIPPED FEATURE CARDS: For an explicit request to change library collections, interests goal reminders, skill management, retained-history recall or background plan proposals, call prepare_feature_change with command as a JSON string. This registered read-only preparation tool reads the current settings and creates the bound card; feature_state alone only inspects settings. '
            'Copy the exact returned card, including its context, token and intent, into one guduu-action block. Never construct confirmation tokens or call a write tool. If preparation fails, report the failure without a card. '
            'command MUST be a flat JSON object with a string operation field, not an operation-keyed object or array. Boolean fields use true/false, not strings. '
            + tag_guidance + routine_guidance +
            'Example: command={"operation":"folder_create","name":"Research"}. ' +
            ('For skills: command={"operation":"skill_auto","enabled":false}. For history: command={"operation":"history_recall_settings","enabled":true}. ' if extended else '') +
            'The following map lists each allowed operation and its required additional field names (it is NOT the command format): '+json.dumps(schemas,default=sorted)+'. ' +
            ('Use app.feature_manage for skills and reasoning changes; app.feature_update for library/interests/reminders/routines. ' if extended else 'This client supports only library/interests/reminders cards; open settings for skill or reasoning changes. ') +
            'skill_install is limited to an exact installable catalog ID; display its repository, pinned commit, license and zero price. It imports instruction text only, never runs package code or grants permissions. '
            'skill_save requires the complete explicit name, description and instruction content; do not infer omitted old content from skill metadata. Removing a skill does not revoke connector grants. '
            'Enabling background replanning permits at most one metered proposal per UTC day, never automatic acceptance or execution. History recall remains owner-private and excludes deleted/forgotten sources. Show these effects before confirmation. '
            'For adaptive unfinished-goal review frequency, set optional review_periods to sorted objects {start: local hour 0-23, minutes: 15-720}, beginning at hour 0 and covering the day. Preserve daily review hour and timezone. Use the existing goal_schedule settings object, changing only explicitly requested values; retain timezone/quiet hours unless asked. '
            'goal_delivery toggles the already configured private reminder destination, not OS notification permission. If no room is configured, open notifications for setup. '
            'folder_delete removes only the collection, keeping files and moving its bookmarks to the unfiled group. bookmark_remove removes only the bookmark, not the source file. '
            'The user must confirm the displayed actual change. Never claim saved before a verified receipt. A stale token requires rereading and fresh confirmation. No automatic replay.')
