# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Choose the feature-guide paragraphs one request needs.

The packaged guide is about 26,000 characters. Sending all of it twice per question was the
largest part of an ordinary request. Each paragraph listed below belongs to a topic and is sent
only when the request, its recent conversation or the validated judgment touches that topic.

Anything uncertain sends more, never less: a paragraph not listed here is always sent, and a
request in a language these terms do not cover gets the complete guide. Omitted guidance removes
no permission check; every operation keeps its own server-side validation and confirmation.
"""
import re

# topic -> (terms, opening words of its paragraphs). English terms match at a word start.
TOPICS = {
    'goals': ((
        'goal', 'plan', 'task', 'step', 'track', 'progress', 'approv', 'confirm', 'resume', 'pause', 'continue', 'stop',
        'retry', 'status', 'delay', 'wait', 'timer', 'remind', 'simulat', 'idea', 'finish', 'complete', 'execut', 'budget', 'go ahead',
        '目\u6807', '目標', '\u8ba1划', '計劃', '計畫', '任\u52a1', '任務', '步\u9aa4', '步驟', '\u8fdb度', '進度', '\u8fdb展', '進展', '批准', '同意', '\u786e\u8ba4', '確認',
        '\u7ee7\u7eed', '繼續', '恢\u590d', '恢復', '\u6682停', '暫停', '停止', '重\u8bd5', '重試', '\u72b6\u6001', '狀態', '延\u8fdf', '延遲', '等待', '\u8ba1\u65f6', '計時',
        '定\u65f6', '定時', '提醒', '模\u62df', '模擬', '想法', '\u70b9子', '點子', '完成', '\u6267行', '執行', '\u9884算', '預算', '可以', '好的', '\u5f00始', '開始'),
        ('When asked to review a multi-service read plan', 'On the bound development account,',
         'In an isolated chat simulation,', 'For approved goals,', 'For a goal-status query,',
         'For a daily goal review time change,', 'To stop a running plan,', 'For an explicitly requested delay,',
         'A failed new-goal reply may expose context_recovery', 'Context recovery keeps source identity',
         'For a saved timer draft,', 'When a retained goal has CAPABILITY_NOT_RELEASED,',
         'Approval and available analyst slots', 'On a budget pause retain',
         "In the designated development owner's private channel only,", 'Check chat_contract v1')),
    'briefing': ((
        'need', 'brief', 'summar', 'today', 'daily', 'todo', 'to-do', 'attention', 'catch me up', 'morning',
        '需要我', '\u7b80\u62a5', '簡報', '\u603b\u7ed3', '總結', '\u6c47\u603b', '匯總', '彙總', '彙整', '今天', '今日', '待\u529e', '待辦', '有什\u4e48', '有什麼', '早\u62a5', '早報'),
        ('For "what needs me",',)),
    'routines': ((
        'every', 'each', 'daily', 'weekly', 'monthly', 'routine', 'recurring', 'schedul', 'remind', 'notify', 'alert', 'tell me when',
        'watch', 'monitor', 'price', 'in stock', 'change', 'morning',
        '每天', '每日', '每\u5468', '每週', '每月', '每\u4e2a', '每個', '每早', '每晚', '定\u65f6', '定時', '例行', '固定', '提醒', '通知我', '告\u8bc9我', '告訴我',
        '\u76d1控', '監控', '\u5173注', '關注', '盯', '\u53d8化', '變化', '更新', '降\u4ef7', '降價', '\u4ef7格', '價格', '\u8865\u8d27', '補貨', '有\u8d27', '有貨', '到\u8d27', '到貨'),
        ('For a recurring "every day/week, do X" request,', 'For "tell me when this page changes')),
    'library': ((
        'bookmark', 'collection', 'folder', 'librar', 'save',
        '收藏', '\u4e66\u7b7e', '書簽', '書籤', '文件\u5939', '文件夾', '資料夾', '\u6863案\u5939', '檔案夾', '合集', '\u8d44料\u5e93', '資料庫', '保存', '\u50a8存', '儲存'),
        ('For a bookmark collection creation request,',)),
    'interests': ((
        'interest', 'feed', 'topic', 'content', 'recommend', 'tag', 'less', 'mail', 'inbox', 'idea', 'goal',
        '\u5174趣', '興趣', '\u8bdd\u9898', '話題', '\u5185容', '內容', '推\u8350', '推薦', '\u6807\u7b7e', '標籤', '少看', '少推', '不感\u5174趣', '不感興趣', '\u52a8\u6001', '動態',
        '\u90ae', '郵', '信箱', '收件', '想法', '目\u6807', '目標'),
        ('For “less content about this topic”,',)),
    'connectors': ((
        'mail', 'gmail', 'inbox', 'message', 'calendar', 'event', 'meeting', 'drive', 'youtube', 'slack', 'notion', 'dropbox',
        'github', 'repo', 'pull request', 'twitter', 'google', 'connect', 'authori', 'account', 'permission', 'access', 'report', 'alert', 'x.com',
        '\u90ae', '郵', '信箱', '收件', '日\u5386', '日曆', '行程', '\u4f1a\u8bae', '會議', '日程', '\u4e91端', '雲端', '\u4ed3\u5e93', '倉庫', '推特', '\u8fde接', '連接', '連結',
        '授\u6743', '授權', '\u7ed1定', '綁定', '\u8d26\u53f7', '帳號', '\u8d26\u6237', '帳戶', '\u6743限', '權限', '谷歌', '\u62a5告', '報告'),
        ('For a cross-service report,', 'For connector requests use', 'For a resumed connector summary,',
         'For Notion search and Dropbox folder listings,', 'For a Slack saved-message alert,',
         'An owner may request a gmail or calendar watch', 'Connector delivery receipts must have')),
    'memory': ((
        'memor', 'remember', 'forget', 'forgot', 'profile', 'who is', 'who am', 'about me', 'know about', 'prefer', 'health check',
        '\u8bb0\u5fc6', '記憶', '\u8bb0得', '記得', '\u8bb0住', '記住', '忘', '\u6863案', '檔案', '\u8d44料', '資料', '是\u8c01', '是誰', '了解我', '偏好', '喜\u6b22', '喜歡'),
        ('In private chat, use memory_search',)),
    'research': ((
        'search', 'research', 'source', 'cite', 'citation', 'public', 'web', 'page', 'site', 'http', 'www.', 'link', 'news', 'latest',
        'article', 'compar', 'report', 'look up', 'find', 'read', 'publish', 'current', 'official',
        '搜', '查', '找', '\u8d44料', '資料', '\u6765源', '來源', '引用', '出\u5904', '出處', '\u7f51', '網', '\u94fe接', '鏈接', '連結', '新\u95fb', '新聞', '最新', '文章',
        '\u8c03研', '調研', '\u8c03查', '調查', '研究', '比\u8f83', '比較', '\u5bf9比', '對比', '\u62a5告', '報告', '公\u5f00', '公開', '官方', '\u8bfb', '讀', '\u53d1布', '發佈', '發布'),
        ('For a self-contained public research reply,', 'For a public page named in the current message,',
         'When comparing public pages,', 'For research without links,', 'For publication dates,',
         'For public comparisons without supplied links,', 'For discovered sources,',
         'Adjacent public research actions', 'For a matching NCEI annual assessment,',
         'For an explicit request to find and cite public originals,', 'Once both requested agencies',
         'A unique catalogue article')),
    'cloud_browser': ((
        'browser', 'site', 'web', 'http', 'www.', 'page', 'form', 'fill', 'book', 'reserv', 'submit', 'sign in', 'sign up', 'log in', 'login',
        'order', 'buy', 'regist', 'apply', 'enquir', 'inquir', 'search',
        '\u6d4f\u89c8器', '瀏覽器', '\u7f51', '網', '表\u5355', '表單', '表格', '填', '\u9884\u8ba2', '預訂', '\u9884\u7ea6', '預約', '\u8ba2', '訂', '提交', '登\u5f55', '登錄', '登入',
        '\u62a5名', '報名', '注\u518c', '註冊', '\u8d2d\u4e70', '購買', '下\u5355', '下單', '申\u8bf7', '申請', '搜', '咨\u8be2', '咨詢', '諮詢'),
        ('When cloud_browser_open is offered',)),
    # This paragraph also holds the public-page reading rules, so research terms select it too.
    'cloud_computer': ((
        'comput', 'file', 'calculat', 'run', 'code', 'script', 'program', 'data', 'csv', 'excel', 'spreadsheet', 'convert', 'process', 'python',
        'search', 'research', 'source', 'page', 'web', 'http', 'www.', 'link', 'read', 'compar', 'public', 'news', 'find',
        '\u7535\u8111', '電腦', '文件', '檔案', '附件', '\u8ba1算', '計算', '算', '\u8fd0行', '運行', '\u6267行', '執行', '代\u7801', '代碼', '程式', '程序', '\u811a本', '腳本',
        '\u6570\u636e', '數據', '表格', '\u8f6c\u6362', '轉換', '\u5904理', '處理', '搜', '查', '找', '\u7f51', '網', '\u94fe接', '鏈接', '連結', '\u8bfb', '讀', '新\u95fb', '新聞',
        '研究', '比\u8f83', '比較', '\u6765源', '來源', '\u8d44料', '資料'),
        ('When cloud_computer_look is offered,',)),
    'coding': ((
        'cod', 'program', 'terminal', 'command', 'cli', 'project', 'repo', 'workspace', 'develop', 'debug', 'bug', 'script', 'app', 'mac', 'pair', 'gemini',
        '代\u7801', '代碼', '\u7f16程', '編程', '程式', '程序', '\u7ec8端', '終端', '命令', '\u9879目', '項目', '專案', '\u4ed3\u5e93', '倉庫', '工作\u533a', '工作區', '\u5f00\u53d1', '開發',
        '\u8c03\u8bd5', '調試', '\u811a本', '腳本', '配\u5bf9', '配對'),
        ('An idle coding workspace', 'For coding, query terminal.local.session')),
    'douyin': (('douyin', 'tiktok', '抖音', '短\u89c6\u9891', '短視頻'), ('For Douyin,',)),
    'privacy': ((
        'privacy', 'private', 'gateway', 'pair', 'regist', 'device', 'review', 'finger', 'secure', 'security', 'encrypt', 'local', 'sign', 'approv', 'send',
        'fail', 'error', 'block', 'phone', 'mac', 'ipad',
        '\u9690私', '隱私', '\u7f51\u5173', '網關', '閘道', '配\u5bf9', '配對', '\u8bbe\u5907', '設備', '裝置', '注\u518c', '註冊', '\u5ba1查', '審查', '\u5ba1核', '審核', '指\u7eb9', '指紋',
        '安全', '加密', '本地', '本機', '\u7b7e名', '簽名', '\u53d1送', '發送', '傳送', '失\u8d25', '失敗', '\u9519\u8bef', '錯誤', '手\u673a', '手機', '\u7535\u8111', '電腦'),
        ('For privacy readiness,', 'The gateway implementation is distinct')),
    'usage': ((
        'balance', 'credit', 'token', 'quota', 'limit', 'allowance', 'usage', 'subscri', 'plan', 'pay', 'price', 'cost', 'free', 'billing', 'charge',
        'reset', 'send', 'sent', 'fail', 'error', 'block', 'cannot', "can't", 'unable', 'update', 'version', 'upgrade', 'not work', 'invalid',
        '余\u989d', '餘額', '\u989d度', '額度', '\u79ef分', '積分', '\u70b9\u6570', '點數', '\u8ba2\u9605', '訂閱', '套餐', '用量', '限制', '上限', '限\u989d', '限額', '免\u8d39', '免費',
        '付\u8d39', '付費', '\u4ef7格', '價格', '\u8d39用', '費用', '扣', '充值', '重置', '\u53d1送', '發送', '傳送', '\u53d1不', '發不', '失\u8d25', '失敗', '\u9519\u8bef', '錯誤', '\u62a5\u9519', '報錯',
        '不能', '\u65e0法', '無法', '\u6ca1反\u5e94', '沒反應', '更新', '升\u7ea7', '升級', '版本'),
        ('When explaining a balance,', 'For blocked sending,', 'When native chat reports INVALID_CLIENT_SURFACE,')),
}
NOTE = ('Only the guidance for the areas this request concerns is included below. For anything else rely on the catalog, '
        'the offered tools and capability_details; do not guess a capability or a step the supplied text does not cover.')
RECENT = 4  # History messages read for a follow-up such as "continue".
# Latin and Han text is covered by the terms above. Any other letter (kana, hangul, accents) is not.
_UNCOVERED = re.compile(r'[^\W\d_]')


def _covered(text):
    return all(ch.isascii() or '\u3400' <= ch <= '\u9fff' or '\uf900' <= ch <= '\ufaff'
               for ch in _UNCOVERED.findall(text))


def _pattern(terms):
    return re.compile('|'.join((r'(?<![a-z])' if t[0].isascii() else '') + re.escape(t) for t in terms))


_PATTERNS = {topic: _pattern(terms) for topic, (terms, _) in TOPICS.items()}


def request(text, history=()):
    """The words that decide relevance: this message and the conversation it continues."""
    recent = [row.get('content') for row in list(history)[-RECENT:] if type(row) is dict]
    return '\n'.join([text, *(v for v in recent if type(v) is str)])


def judged_topics(judgment):
    """Areas the validated routing advice already settled; advice only ever adds guidance."""
    found, value = set(), judgment or {}
    if value.get('intent') in ('task_channel', 'task_execution') or any(
            value.get(k) for k in ('needs_planning', 'goal', 'goal_execution', 'goal_result', 'idea', 'idea_stage')):
        found.add('goals')
    if (value.get('connection') or 'none') != 'none' or any(value.get(k) for k in ('read_services', 'email_compose')) \
            or value.get('intent') == 'github_connection':
        found.update(('connectors', 'interests'))
    if value.get('web_search') or value.get('public_sources_only'):
        found.update(('research', 'cloud_browser', 'cloud_computer'))
    if value.get('task_type') == 'coding':
        found.update(('coding', 'cloud_computer'))
    return found


def select(guide, text, judgment=None):
    """(shared, specific): what every request gets, then what this one adds.

    The shared part is identical for every request so a provider can reuse it.
    """
    paragraphs = [p for p in guide.split('\n\n') if p.strip()]
    owner = {}
    for topic, (_, openings) in TOPICS.items():
        for index, paragraph in enumerate(paragraphs):
            if paragraph.lstrip().startswith(openings):
                owner[index] = topic
    shared = [p for i, p in enumerate(paragraphs) if i not in owner]
    language = (judgment or {}).get('reply_language')
    if not _covered(text) or language not in (None, 'en', 'zh'):
        chosen = set(TOPICS)
    else:
        folded = text.casefold()
        chosen = {t for t, pattern in _PATTERNS.items() if pattern.search(folded)} | judged_topics(judgment)
    specific = [p for i, p in enumerate(paragraphs) if owner.get(i) in chosen]
    return '\n\n'.join(shared), '\n\n'.join(specific)
