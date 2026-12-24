# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Original Identity UI routes for optional external sign-in and configuration."""
import hmac, secrets
from urllib.parse import urlencode
from flask import abort, jsonify, redirect, request, session
from sqlalchemy import select, update
from .social_login import configs, links, digest, failure


def mount(app, social, *, current_address, csrf_token, check_csrf, page, now, store, operators, federation_store,
          submitted_flow, complete_primary, registration_allowed, operator_check=None):
    cookie='guduu_social_binding'
    def owner():
        address=current_address()
        if not address or (federation_store and federation_store.is_external(address)): abort(403)
        if type(session.get('auth_time')) is not int or not 0<=now()-session['auth_time']<=300: raise failure('social.reauthenticate',403)
        return address
    def operator():
        address=owner()
        if not (operator_check(address) if operator_check else address in operators): abort(403)
        return address
    def callback(provider): return social.settings.issuer+'/social/callback/'+provider
    def show_admin(provider,message=None):
        config=social.config(provider)
        # Only public configuration fields leave the server; secret is write-only.
        public={k:v for k,v in config['data'].items() if k!='secret'} if config else {}
        return page('social_admin.html',account_security=True,provider=provider,provider_names=social.adapter.names,
            social_config=public,version=config['version'] if config else 0,enabled=bool(config and config['enabled']),
            tested=bool(config and config['tested']),has_secret=bool(config),callback_url=callback(provider),message=message)
    @app.get('/node-admin/login')
    def social_admin():
        operator()
        return show_admin(request.args.get('provider',next(iter(social.adapter.names))))
    @app.post('/node-admin/login/<provider>')
    def social_admin_save(provider):
        actor=operator();check_csrf()
        try:
            version=int(request.form.get('version',''))
            if request.form.get('action') in ('enable','disable'):
                social.enable(provider,version,request.form['action']=='enable')
                store.record_event('social_policy',subject=actor,ok=True,detail=provider+':'+request.form['action'],now=now())
            else:
                old=social.config(provider)
                data={k:request.form.get(k,'').strip() for k in ('client_id','secret','team_id','key_id')}
                upload=request.files.get('private_key')
                if upload and upload.filename:
                    raw=upload.read(8193)
                    if len(raw)>8192: raise ValueError()
                    data['secret']=raw.decode('utf-8')
                if not data['secret'] and old: data['secret']=old['data']['secret']
                social.save(provider,version,data,actor,now(),store)
        except (ValueError,TypeError,UnicodeError): raise failure('social.config_invalid') from None
        return redirect('/node-admin/login?provider='+provider,code=303)
    @app.get('/account/logins')
    def social_links():
        address=owner()
        with social.engine.connect() as conn:
            connected={r[0] for r in conn.execute(select(links.c.provider).where(links.c.address==address))}
        return page('social_links.html',account_security=True,provider_names=social.adapter.names,available=social.available(),connected=connected)
    @app.post('/social/start/<provider>')
    def social_start(provider):
        check_csrf()
        if store.hit_rate('social-start|'+(request.remote_addr or ''),600,now())>30: raise failure('social.rate',429)
        mode=request.form.get('mode','login')
        if mode not in ('login','link','test'): abort(400)
        native=request.form.get('native_desktop')
        if native is not None and (native!='1' or mode!='login' or len(request.form.getlist('native_desktop'))!=1): abort(400)
        actor=operator() if mode=='test' else owner() if mode=='link' else ''
        flow,context=submitted_flow()
        if not flow: context={k:v for k,v in {'resume':session.get('resume'),'created_at':session.get('resume_created_at'),'required_after':session.get('login_required_after')}.items() if v is not None}
        binding=request.cookies.get(cookie) or secrets.token_urlsafe(32)
        if len(binding)>128: raise failure()
        browser_origin = request.host_url.rstrip('/')
        web_origin = (social.settings.web_client_url or '').rstrip('/')
        browser_return = web_origin if browser_origin == web_origin else None
        state,url=social.begin(provider,binding,{'mode':mode,'actor':actor,'csrf':digest(csrf_token()),'continuation':context,'native_desktop':native=='1',
            **({'browser_return_origin': browser_return} if browser_return else {})},now())
        # Finish the same-origin POST before navigating to the provider. Chromium
        # applies form-action to redirect chains, so a 303 to Google/Apple would
        # be blocked by our deliberately same-origin form policy.
        wants_html=any(kind=='text/html' and quality>0 for kind,quality in request.accept_mimetypes)
        if request.accept_mimetypes.best == 'application/json':
            response=jsonify(continuation=url)
        else:
            response=app.make_response(page('federation_return.html',continuation=url)) if wants_html else redirect(url,code=303)
        # Only the random binding uses SameSite=None for Apple's cross-site POST.
        # The identity session remains HttpOnly/Secure/SameSite=Lax.
        response.set_cookie(cookie,binding,max_age=600,secure=True,httponly=True,samesite='None',path='/social')
        return response
    @app.route('/social/callback/<provider>',methods=['GET','POST'])
    def social_callback(provider):
        values=request.form if request.method=='POST' else request.args
        if any(len(values.getlist(k))!=1 for k in values): raise failure()
        state=values.get('state','')
        native=social.native_return_enabled(provider,state,now())
        if values.get('native_return') is not None and (values.get('native_return')!='1' or not native): raise failure()
        if native and not values.get('native_return'):
            code,error=values.get('code',''),values.get('error','')
            if bool(code)==bool(error) or len(code)>4096 or len(error)>256: raise failure()
            # A provider callback has no app cookies in the system browser. Relay
            # only to the fixed native scheme; do not exchange or consume it here.
            result={'state':state,**({'code':code} if code else {'error':'access_denied'})}
            response=redirect('co.guduu.desktop.auth://social-callback?'+urlencode(result),code=303)
            response.headers['Cache-Control']='no-store'
            response.headers['Referrer-Policy']='no-referrer'
            return response
        target = social.browser_return_origin(provider, state, now())
        if target and request.host_url.rstrip('/') != target:
            if request.host_url.rstrip('/') != social.settings.issuer:
                raise failure()
            # The provider keeps its registered legacy callback. The new origin
            # must still prove the original binding cookie and CSRF before login.
            code, error = values.get('code', ''), values.get('error', '')
            if bool(code) == bool(error) or len(code) > 4096 or len(error) > 256:
                raise failure()
            location = target + '/social/callback/' + provider
            if request.method == 'GET':
                location += '?' + urlencode({'state': state, **({'code': code} if code else {'error': 'access_denied'})})
            response = redirect(location, code=307)
            response.headers['Cache-Control'] = 'no-store'
            response.headers['Referrer-Policy'] = 'no-referrer'
            return response
        if values.get('error'): raise failure()
        social.callback(provider,state,request.cookies.get(cookie,''),values.get('code',''),now())
        # GET restores the unchanged Lax session cookie before any login, link or test grant.
        return redirect('/social/complete?state='+state,code=303)
    @app.get('/social/complete')
    def social_complete():
        row,config,payload=social.claim(request.args.get('state',''),request.cookies.get(cookie,''),'verified','finished',now())
        if not hmac.compare_digest(payload['csrf'],digest(session.get('csrf',''))): raise failure()
        provider=row['provider'];mode=payload['mode']
        if mode=='test':
            platform_return = payload.get('platform_return')
            if platform_return:
                if not hmac.compare_digest(session.pop('social_platform_test', ''), payload.get('platform_marker', 'invalid')): raise failure()
            elif operator()!=payload['actor']: raise failure()
            with social.engine.begin() as conn:
                if conn.execute(update(configs).where(configs.c.provider==provider,configs.c.version==config['version']).values(tested=True)).rowcount!=1: raise failure('social.changed',409)
            store.record_event('social_test',subject=payload['actor'],ok=True,detail=provider,now=now())
            return redirect(platform_return or '/node-admin/login?provider='+provider,code=303)
        address=owner() if mode=='link' else None
        if mode=='link' and address!=payload['actor']: raise failure()
        account=social.provision(provider,config,payload['identity'],now(),owner=address,allow_registration=registration_allowed())
        if mode=='link':
            store.record_event('social_link',subject=address,ok=True,detail=provider,now=now())
            return redirect('/account/logins',code=303)
        return complete_primary(store.account_by_address(account),payload['continuation'])
