# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The look of the self-hosted node's setup page, following the GuDuu App's design rules.

Palette J (white/gray surfaces, blue accent; dark variant from the App's skin), the
system font, 12pt corners, 44pt controls and a 440pt form, as in the App's sign-in
screens. Languages follow the App (English, Traditional Chinese, Japanese, Korean);
any Chinese browser language gets Traditional Chinese. No JavaScript: the "other"
address field is shown with CSS.
"""
import html

PRESETS = (
    ('openai', 'https://api.openai.com/v1'),
    ('ollama', 'http://host.docker.internal:11434/v1'),
    ('custom', ''),
)
ICON = 'data:image/png;base64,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'

STYLE = """
:root{color-scheme:light dark;--bg:#F4F5F7;--card:#FFFFFF;--border:#E3E4E6;--ink:#3F4350;--secondary:#6B707C;
--accent:#1A73C2;--on-accent:#FFFFFF;--selection:#E1F0FD;--success:#2B8A5E;--error:#C93B3E;--field:#FBFBFB}
@media (prefers-color-scheme:dark){:root{--bg:#191B1F;--card:#22252B;--border:#2E3138;--ink:#E3E4E8;--secondary:#A0A3AB;
--accent:#4FA8EF;--on-accent:#061A2C;--selection:#1C3550;--success:#3DB887;--error:#E0686B;--field:#202228}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 -apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC","Hiragino Sans","Apple SD Gothic Neo",system-ui,sans-serif;-webkit-font-smoothing:antialiased}
main{max-width:440px;margin:0 auto;padding:48px 20px 40px}
header{display:flex;align-items:center;gap:12px;margin-bottom:24px}
header img{width:44px;height:44px;border-radius:10px}
h1{font-size:22px;font-weight:600;margin:0;line-height:1.2}
.sub{color:var(--secondary);font-size:13px;margin:2px 0 0}
.card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:20px;margin-bottom:12px}
h2{font-size:17px;font-weight:600;margin:0 0 4px}
.lead{color:var(--secondary);margin:0 0 16px}
.status{display:flex;align-items:center;gap:10px;font-size:13px;color:var(--secondary);padding:12px 14px;border-radius:12px;background:var(--bg);margin-bottom:16px}
.status b{color:var(--ink);font-weight:500;word-break:break-all}
.dot{width:8px;height:8px;border-radius:50%;background:var(--border);flex:none}
.dot.on{background:var(--success)}
.notice{border-radius:12px;padding:12px 14px;font-size:14px;margin-bottom:16px}
.notice.ok{background:color-mix(in srgb,var(--success) 12%,transparent);color:var(--success)}
.notice.err{background:color-mix(in srgb,var(--error) 12%,transparent);color:var(--error)}
fieldset{border:0;margin:0;padding:0}
legend,label.field{display:block;font-size:13px;font-weight:500;margin:16px 0 8px}
legend{margin-top:0}
.options{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.option:last-child:nth-child(odd){grid-column:1/-1}
.option input{position:absolute;opacity:0;pointer-events:none}
.option span{display:flex;flex-direction:column;justify-content:center;min-height:56px;padding:10px 12px;border:1px solid var(--border);border-radius:12px;background:var(--field);cursor:pointer}
.option span small{color:var(--secondary);font-size:12px}
.option input:checked+span{border-color:var(--accent);background:var(--selection);box-shadow:inset 0 0 0 1px var(--accent)}
.option input:focus-visible+span{outline:2px solid var(--accent);outline-offset:2px}
.custom{display:none}
form:has(#p-custom:checked) .custom{display:block}
input[type=text],input[type=url],input[type=password]{width:100%;min-height:44px;padding:10px 12px;font:inherit;color:var(--ink);background:var(--field);border:1px solid var(--border);border-radius:12px}
input:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 22%,transparent)}
.help{color:var(--secondary);font-size:12px;margin:6px 0 0}
button{display:block;width:100%;min-height:44px;margin-top:24px;border:0;border-radius:12px;background:var(--accent);color:var(--on-accent);font:inherit;font-weight:600;cursor:pointer}
button:active{opacity:.8}
footer{color:var(--secondary);font-size:12px;text-align:center;margin-top:16px;text-wrap:balance}
"""

TEXT = {
    'en': dict(
        title='GuDuu node setup', sub='Settings for this server', heading='Model provider',
        lead='Every account on this server uses this provider. GuDuu credits are not used.',
        none='Not configured yet', key_saved='key saved', key_missing='no key', provider='Provider',
        names={'openai': ('OpenAI', 'Cloud API'),
               'ollama': ('Ollama', 'On this server'), 'custom': ('Other', 'OpenAI-compatible')},
        endpoint='API address', endpoint_help='https://, or http:// for this server or your private network.',
        model='Model', model_help='For example gpt-4o-mini or qwen3.',
        key='API key', key_keep='Leave empty to keep the saved key.', key_none='Leave empty if your model server needs no key.',
        save='Save', saved='Saved. New conversations use this provider.',
        expired='This setup link has expired or was already used.',
        how='On the server, run the setup-link command shown at installation to get a new link.',
        footer='Only people with access to this server can open this page. The session ends after one hour.',
        errors={'INVALID_ENDPOINT': 'Enter a full address such as https://api.openai.com/v1.',
                'HTTPS_REQUIRED': 'Use https://, or http:// only for this server or your private network.',
                'INVALID_SETTINGS': 'Check the model name and key.'}),
    'zh-Hant': dict(
        title='GuDuu 節點設定', sub='這台伺服器的設定', heading='模型服務商',
        lead='這台伺服器上的所有帳號都使用這裡設定的服務商，不使用 GuDuu 額度。',
        none='尚未設定', key_saved='已儲存 key', key_missing='無 key', provider='服務商',
        names={'openai': ('OpenAI', '雲端 API'),
               'ollama': ('Ollama', '本機模型'), 'custom': ('其他', '相容 OpenAI 介面')},
        endpoint='API 位址', endpoint_help='請使用 https://；http:// 只能用於本機或內網位址。',
        model='模型', model_help='例如 gpt-4o-mini 或 qwen3。',
        key='API key', key_keep='留空則保留已儲存的 key。', key_none='如果你的模型服務不需要 key，可以留空。',
        save='儲存', saved='已儲存。新的對話會使用這個服務商。',
        expired='這個設定連結已過期或已經用過。',
        how='請在伺服器上執行安裝時顯示的「設定連結」指令，取得新連結。',
        footer='只有能登入這台伺服器的人才能開啟此頁面。一小時後需要重新取得連結。',
        errors={'INVALID_ENDPOINT': '請輸入完整位址，例如 https://api.openai.com/v1。',
                'HTTPS_REQUIRED': '請使用 https://；http:// 只能用於本機或內網位址。',
                'INVALID_SETTINGS': '請檢查模型名稱和 key。'}),
    'ja': dict(
        title='GuDuu ノード設定', sub='このサーバーの設定', heading='モデルプロバイダー',
        lead='このサーバーのすべてのアカウントがこのプロバイダーを使います。GuDuu クレジットは使いません。',
        none='まだ設定されていません', key_saved='キー保存済み', key_missing='キーなし', provider='プロバイダー',
        names={'openai': ('OpenAI', 'クラウド API'),
               'ollama': ('Ollama', 'このサーバー上'), 'custom': ('その他', 'OpenAI 互換')},
        endpoint='API アドレス', endpoint_help='https:// を使用してください。http:// はこのサーバーまたはプライベートネットワークのみ。',
        model='モデル', model_help='例：gpt-4o-mini、qwen3。',
        key='API キー', key_keep='空欄のままにすると保存済みのキーを使います。', key_none='モデルサーバーがキー不要なら空欄で構いません。',
        save='保存', saved='保存しました。新しい会話からこのプロバイダーを使います。',
        expired='この設定リンクは期限切れか、すでに使用されています。',
        how='サーバーでインストール時に表示された設定リンクのコマンドを実行し、新しいリンクを取得してください。',
        footer='このページはサーバーにアクセスできる人だけが開けます。1 時間でセッションが終了します。',
        errors={'INVALID_ENDPOINT': 'https://api.openai.com/v1 のような完全なアドレスを入力してください。',
                'HTTPS_REQUIRED': 'https:// を使用してください。http:// はこのサーバーまたはプライベートネットワークのみです。',
                'INVALID_SETTINGS': 'モデル名とキーを確認してください。'}),
    'ko': dict(
        title='GuDuu 노드 설정', sub='이 서버의 설정', heading='모델 제공자',
        lead='이 서버의 모든 계정이 이 제공자를 사용합니다. GuDuu 크레딧은 사용하지 않습니다.',
        none='아직 설정되지 않음', key_saved='키 저장됨', key_missing='키 없음', provider='제공자',
        names={'openai': ('OpenAI', '클라우드 API'),
               'ollama': ('Ollama', '이 서버에서 실행'), 'custom': ('기타', 'OpenAI 호환')},
        endpoint='API 주소', endpoint_help='https://를 사용하세요. http://는 이 서버나 사설 네트워크에만 사용할 수 있습니다.',
        model='모델', model_help='예: gpt-4o-mini, qwen3.',
        key='API 키', key_keep='비워 두면 저장된 키를 그대로 사용합니다.', key_none='모델 서버에 키가 필요 없으면 비워 두세요.',
        save='저장', saved='저장했습니다. 새 대화부터 이 제공자를 사용합니다.',
        expired='이 설정 링크는 만료되었거나 이미 사용되었습니다.',
        how='서버에서 설치 때 표시된 설정 링크 명령을 실행해 새 링크를 받으세요.',
        footer='이 서버에 접근할 수 있는 사람만 이 페이지를 열 수 있습니다. 세션은 1시간 후 종료됩니다.',
        errors={'INVALID_ENDPOINT': 'https://api.openai.com/v1 처럼 전체 주소를 입력하세요.',
                'HTTPS_REQUIRED': 'https://를 사용하세요. http://는 이 서버나 사설 네트워크에만 사용할 수 있습니다.',
                'INVALID_SETTINGS': '모델 이름과 키를 확인하세요.'}),
}


# The federation card. Only shown on a domain install, where the offline helper runs.
FEDERATION_TEXT = {
    'en': dict(
        federation_heading='Chat with other servers',
        federation_lead='Let people on this server start external conversations with people on other GuDuu or Matrix servers.',
        federation_modes={'off': ('Off', 'Only this server'), 'allowlist': ('Chosen servers', 'Only the ones listed'),
                          'open': ('Open', 'Any server')},
        federation_now='Now: ', federation_pending='Applying. Chat restarts within a few seconds; refresh to check.',
        federation_failed='The last change was not applied: ',
        federation_servers='Allowed servers', federation_servers_help='One server name per line, such as partner.example.',
        federation_blocked='Blocked servers', federation_blocked_help='One per line. Blocked servers cannot invite people here or send messages.',
        federation_warning='Only external conversations cross servers; existing chats, workspaces, avatar chats and task channels stay here. Messages in an external conversation are kept on every server taking part and cannot be withdrawn.',
        federation_uptime='Other servers and the App reach this server only while it is on. On a home computer that sleeps, messages wait on the other servers and arrive when it wakes; for always-on use a small cloud server is better.',
        federation_private='This server is in a private network: only servers and devices in the same network can reach it, and it can reach only them. List those servers under "Chosen servers".',
        federation_save='Apply', federation_requested='Requested. Chat restarts within a few seconds.',
        federation_errors={'INVALID_SERVERS': 'Check the server names: up to 100, one per line.'}),
    'zh-Hant': dict(
        federation_heading='和其他伺服器聊天',
        federation_lead='允許這台伺服器上的人，和其他 GuDuu 或 Matrix 伺服器上的人建立外部對話。',
        federation_modes={'off': ('關閉', '只限本伺服器'), 'allowlist': ('指定伺服器', '只連列出的伺服器'),
                          'open': ('開放', '任何伺服器')},
        federation_now='目前：', federation_pending='正在套用，聊天服務會在幾秒內重新啟動；重新整理頁面查看結果。',
        federation_failed='上次修改沒有生效：',
        federation_servers='允許的伺服器', federation_servers_help='每行一個伺服器名稱，例如 partner.example。',
        federation_blocked='封鎖的伺服器', federation_blocked_help='每行一個。被封鎖的伺服器不能邀請這裡的人，也不能傳來訊息。',
        federation_warning='只有「外部對話」會跨伺服器；現有聊天、工作區、AI 分身私聊和任務頻道仍只在本伺服器。外部對話的訊息會保存在所有參與的伺服器上，無法收回。',
        federation_uptime='其他伺服器和 App 只能在這台伺服器開著時連到它。家裡的電腦休眠時，訊息會留在其他伺服器上，醒來後再送達；需要一直在線，建議用小型雲端伺服器。',
        federation_private='這台伺服器在私有網路裡：只有同一網路裡的伺服器和裝置能連到它，它也只能連到它們。請把這些伺服器填在「指定伺服器」裡。',
        federation_save='套用', federation_requested='已送出，聊天服務會在幾秒內重新啟動。',
        federation_errors={'INVALID_SERVERS': '請檢查伺服器名稱：最多 100 個，每行一個。'}),
    'ja': dict(
        federation_heading='ほかのサーバーとのチャット',
        federation_lead='このサーバーの人が、ほかの GuDuu や Matrix サーバーの人と外部の会話を始められるようにします。',
        federation_modes={'off': ('オフ', 'このサーバーのみ'), 'allowlist': ('指定したサーバー', '一覧のサーバーのみ'),
                          'open': ('オープン', 'すべてのサーバー')},
        federation_now='現在：', federation_pending='適用中です。数秒でチャットが再起動します。再読み込みして確認してください。',
        federation_failed='前回の変更は適用されませんでした：',
        federation_servers='許可するサーバー', federation_servers_help='1 行に 1 つのサーバー名（例：partner.example）。',
        federation_blocked='ブロックするサーバー', federation_blocked_help='1 行に 1 つ。ブロックしたサーバーはここの人を招待できず、メッセージも届きません。',
        federation_warning='サーバーをまたぐのは外部の会話だけです。既存のチャット、ワークスペース、アバターとのチャット、タスクチャンネルはこのサーバーに残ります。外部の会話のメッセージは参加するすべてのサーバーに保存され、取り消せません。',
        federation_uptime='ほかのサーバーや App がこのサーバーにつながるのは、電源が入っている間だけです。家のコンピューターがスリープ中のメッセージはほかのサーバーで待機し、起動後に届きます。常に使えるようにするには小さなクラウドサーバーがおすすめです。',
        federation_private='このサーバーはプライベートネットワーク内にあります。同じネットワーク内のサーバーと端末だけがつながり、このサーバーもそれらにだけつながります。それらのサーバーを「指定したサーバー」に入力してください。',
        federation_save='適用', federation_requested='送信しました。数秒でチャットが再起動します。',
        federation_errors={'INVALID_SERVERS': 'サーバー名を確認してください（最大 100 個、1 行に 1 つ）。'}),
    'ko': dict(
        federation_heading='다른 서버와 채팅',
        federation_lead='이 서버의 사람들이 다른 GuDuu 또는 Matrix 서버의 사람들과 외부 대화를 시작할 수 있게 합니다.',
        federation_modes={'off': ('끄기', '이 서버만'), 'allowlist': ('지정한 서버', '목록의 서버만'),
                          'open': ('열기', '모든 서버')},
        federation_now='현재: ', federation_pending='적용 중입니다. 몇 초 안에 채팅이 다시 시작됩니다. 새로 고침해 확인하세요.',
        federation_failed='지난 변경이 적용되지 않았습니다: ',
        federation_servers='허용할 서버', federation_servers_help='한 줄에 서버 이름 하나 (예: partner.example).',
        federation_blocked='차단할 서버', federation_blocked_help='한 줄에 하나. 차단된 서버는 이곳 사람을 초대하거나 메시지를 보낼 수 없습니다.',
        federation_warning='서버를 넘나드는 것은 외부 대화뿐입니다. 기존 채팅, 워크스페이스, 아바타 채팅, 작업 채널은 이 서버에 남습니다. 외부 대화의 메시지는 참여한 모든 서버에 저장되며 취소할 수 없습니다.',
        federation_uptime='다른 서버와 App은 이 서버가 켜져 있을 때만 연결할 수 있습니다. 집 컴퓨터가 잠자기 상태일 때 메시지는 다른 서버에서 기다렸다가 깨어나면 도착합니다. 항상 켜 두려면 작은 클라우드 서버를 권장합니다.',
        federation_private='이 서버는 사설 네트워크 안에 있습니다. 같은 네트워크의 서버와 기기만 연결할 수 있고, 이 서버도 그들에게만 연결됩니다. 그 서버들을 "지정한 서버"에 입력하세요.',
        federation_save='적용', federation_requested='요청했습니다. 몇 초 안에 채팅이 다시 시작됩니다.',
        federation_errors={'INVALID_SERVERS': '서버 이름을 확인하세요. 최대 100개, 한 줄에 하나.'}),
}
for _code, _values in FEDERATION_TEXT.items():
    TEXT[_code].update(_values)
STYLE += """textarea{width:100%;min-height:88px;padding:10px 12px;font:inherit;color:var(--ink);background:var(--field);border:1px solid var(--border);border-radius:12px;resize:vertical}
textarea:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 22%,transparent)}
.options.three{grid-template-columns:1fr 1fr 1fr}
.servers,.blocked{display:none}
form:has(#f-allowlist:checked) .servers{display:block}
form:not(:has(#f-off:checked)) .blocked{display:block}
.warning{color:var(--secondary);font-size:12px;margin:16px 0 0}
"""

def language(accepted):
    """The first supported language in the browser's order; English otherwise."""
    for value, _ in accepted:
        tag = value.lower()
        if tag.startswith('zh'):
            return 'zh-Hant'
        for code in ('ja', 'ko', 'en'):
            if tag == code or tag.startswith(code + '-'):
                return code
    return 'en'


def preset_of(endpoint):
    return next((name for name, url in PRESETS if url and url == endpoint), 'custom')


def document(lang, body):
    t = TEXT[lang]
    return ('<!doctype html><html lang="' + lang + '"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">'
            '<title>' + html.escape(t['title']) + '</title><style>' + STYLE + '</style></head><body><main>'
            '<header><img src="' + ICON + '" alt=""><div><h1>' + html.escape(t['title']) + '</h1>'
            '<p class="sub">' + html.escape(t['sub']) + '</p></div></header>' + body
            + '<footer>' + html.escape(t['footer']) + '</footer></main></body></html>')


def form(lang, current, notice='', error='', submitted=None):
    t = TEXT[lang]
    e = lambda value: html.escape(value or '', quote=True)
    if current['configured']:
        name = t['names'][preset_of(current['endpoint'])][0]
        status = ('<span class="dot on"></span><span><b>' + e(name) + ' · ' + e(current['model']) + '</b><br>'
                  + e(current['endpoint']) + ' · ' + e(t['key_saved'] if current['key'] else t['key_missing']) + '</span>')
    else:
        status = '<span class="dot"></span><span>' + e(t['none']) + '</span>'
    values = submitted or {}
    chosen = values.get('provider') or (preset_of(current['endpoint']) if current['configured'] else 'openai')
    endpoint = values.get('endpoint', current.get('endpoint', '') if chosen == 'custom' else '')
    model = values.get('model', current.get('model', ''))
    options = ''.join(
        '<label class="option"><input type="radio" name="provider" id="p-' + name + '" value="' + name + '"'
        + (' checked' if name == chosen else '') + '><span>' + e(t['names'][name][0]) + '<small>'
        + e(t['names'][name][1]) + '</small></span></label>' for name, _ in PRESETS)
    banner = ''
    if notice:
        banner = '<div class="notice ok" role="status">' + e(notice) + '</div>'
    if error:
        banner = '<div class="notice err" role="alert">' + e(error) + '</div>'
    return ('<section class="card"><h2>' + e(t['heading']) + '</h2><p class="lead">' + e(t['lead']) + '</p>'
            + banner + '<div class="status">' + status + '</div>'
            '<form method="post" action="/personal-ai/setup"><fieldset><legend>' + e(t['provider']) + '</legend>'
            '<div class="options">' + options + '</div></fieldset>'
            '<div class="custom"><label class="field" for="endpoint">' + e(t['endpoint']) + '</label>'
            '<input type="url" id="endpoint" name="endpoint" value="' + e(endpoint) + '" placeholder="https://example.com/v1">'
            '<p class="help">' + e(t['endpoint_help']) + '</p></div>'
            '<label class="field" for="model">' + e(t['model']) + '</label>'
            '<input type="text" id="model" name="model" required value="' + e(model) + '" autocomplete="off" spellcheck="false">'
            '<p class="help">' + e(t['model_help']) + '</p>'
            '<label class="field" for="key">' + e(t['key']) + '</label>'
            '<input type="password" id="key" name="key" autocomplete="off">'
            '<p class="help">' + e(t['key_keep'] if current.get('key') else t['key_none']) + '</p>'
            '<button type="submit">' + e(t['save']) + '</button></form></section>')


def denied(lang):
    t = TEXT[lang]
    return ('<section class="card"><div class="notice err" role="alert">' + html.escape(t['expired']) + '</div>'
            '<p class="lead" style="margin:0">' + html.escape(t['how']) + '</p></section>')


def endpoint_for(body):
    """The address a submitted form means: a preset's address, or the typed one for 'custom'."""
    preset = dict(PRESETS).get(body.get('provider'))
    if preset is None:
        raise ValueError('INVALID_SETTINGS')
    return preset or body.get('endpoint', '')


def federation(lang, status, notice='', error=''):
    """The federation card, or nothing when this install cannot federate."""
    if not status or not status.get('available'):
        return ''
    t = TEXT[lang]
    e = lambda value: html.escape(value or '', quote=True)
    mode = status.get('mode') if status.get('mode') in ('off', 'allowlist', 'open') else 'off'
    names = t['federation_modes']
    line = names[mode][0]
    if mode == 'allowlist' and status.get('servers'):
        line += ' · ' + ', '.join(status['servers'])
    dot = '<span class="dot' + (' on' if mode != 'off' else '') + '"></span>'
    state = '<div class="status">' + dot + '<span>' + e(t['federation_now']) + '<b>' + e(line) + '</b></span></div>'
    banner = ''
    if status.get('pending'):
        banner = '<div class="notice ok" role="status">' + e(t['federation_pending']) + '</div>'
    elif notice:
        banner = '<div class="notice ok" role="status">' + e(notice) + '</div>'
    if error:
        banner = '<div class="notice err" role="alert">' + e(error) + '</div>'
    elif status.get('error') and not status.get('pending'):
        banner = '<div class="notice err" role="alert">' + e(t['federation_failed'] + str(status['error'])) + '</div>'
    options = ''.join(
        '<label class="option"><input type="radio" name="mode" id="f-' + name + '" value="' + name + '"'
        + (' checked' if name == mode else '') + '><span>' + e(names[name][0]) + '<small>' + e(names[name][1])
        + '</small></span></label>' for name in ('off', 'allowlist', 'open'))
    servers = '\n'.join(status.get('servers') or [])
    blocked = '\n'.join(status.get('blocked') or [])
    return ('<section class="card"><h2>' + e(t['federation_heading']) + '</h2><p class="lead">' + e(t['federation_lead'])
            + '</p>' + banner + state
            + '<form method="post" action="/personal-ai/setup/federation"><div class="options three">' + options + '</div>'
            '<div class="servers"><label class="field" for="servers">' + e(t['federation_servers']) + '</label>'
            '<textarea id="servers" name="servers" spellcheck="false" autocomplete="off">' + e(servers) + '</textarea>'
            '<p class="help">' + e(t['federation_servers_help']) + '</p></div>'
            '<div class="blocked"><label class="field" for="blocked">' + e(t['federation_blocked']) + '</label>'
            '<textarea id="blocked" name="blocked" spellcheck="false" autocomplete="off">' + e(blocked) + '</textarea>'
            '<p class="help">' + e(t['federation_blocked_help']) + '</p></div>'
            '<p class="warning">' + e(t['federation_warning']) + '</p>'
            + '<p class="warning">' + e(t['federation_uptime']) + '</p>'
            + ('<p class="warning">' + e(t['federation_private']) + '</p>' if status.get('private_network') else '')
            + '<button type="submit">' + e(t['federation_save']) + '</button></form></section>')
