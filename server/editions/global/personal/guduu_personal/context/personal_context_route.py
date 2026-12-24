# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Recognize requests that depend on the owner's own history, goals, reminders or connected services.

The plain send path sees only the visible conversation. These requests need the full turn's
account-scoped history recall, goal index and planning, so they leave the plain path before any
model call. This is routing only: it reads no data and grants no permission.
"""
import re

_PATTERNS = (
    # Earlier conversations: "我之前說過…", "我們上次聊的…", "你還記得我…".
    r"(我|我\u4eec|我們|咱\u4eec|咱們)(之前|以前|上次|上回|\u521a才|剛才|前\u51e0天|前幾天|昨天|前天|早些\u65f6候|早些時候)"
    r".{0,12}(\u8bf4|說|提|聊|\u8bb2|講|\u95ee|問|\u5199|寫|\u53d1|發|\u8ba8\u8bba|討論|\u51b3定|決定|\u8ba1划|計劃|定)",
    r"\u8bb0得(我|我\u4eec|咱\u4eec)|記得(我|我們|咱們)",
    # The owner's goals, plans, tasks and progress.
    r"(我的|我\u4eec的|我們的)(目\u6807|目標|\u8ba1划|計劃|任\u52a1|任務|待\u529e|待辦|想法|\u8fdb度|進度|\u4e60\u60ef|習慣|日程)",
    r"(目\u6807|目標|\u8ba1划|計劃|任\u52a1|任務)(的)?(\u8fdb度|進度|\u8fdb展|進展|完成了?多少|怎\u4e48\u6837了|怎麼樣了|到哪了)",
    # Reminders and follow-ups at a later time.
    r"提醒我|到\u65f6候(通知|告\u8bc9)我|到時候(通知|告訴)我|(定|\u8bbe|設)(\u4e2a|個|一\u4e2a|一個)?提醒",
    # English.
    r"\b(do you |can you )?(remember|recall)\b.{0,40}\b(i|we|my|our)\b",
    r"\b(i|we)\s+(told you|said|mentioned|discussed|talked about|decided|planned)\b.{0,60}"
    r"\b(before|earlier|last time|previously|yesterday|last week)\b",
    r"\bwhat did (i|we) (say|tell you|mention|decide)\b",
    r"\bmy (goals?|plans?|tasks?|to-?dos?|ideas?|progress)\b",
    r"\bremind me\b|\bset (a|an) (reminder|follow-?up)\b",
    # Connected services: mail, calendar, notes, files, chats and feeds. The full turn can read the
    # ones the owner connected, or offer to connect them; the plain path can only ask back.
    r"\u90ae件|郵件|\u90ae箱|郵箱|信箱|收件箱|收件匣|\u6765信|來信|日\u5386|日曆|行程|\u4f1a\u8bae|會議|\u7f51\u76d8|網盤|[\u4e91雲][\u76d8盤]|雲端硬碟",
    r"\b(e-?mails?|inbox|gmail|mailbox|calendar|meetings?|notion|dropbox|slack|youtube|tweets?|twitter|google drive)\b",
    r"メール|受信トレイ|カレンダー|予定|메일|받은편지함|캘린더|일정",
    # Japanese and Korean.
    r"覚えて(い|る|ます)|前に(言|話)した|この前(言|話)した|私の(目標|計[\u753b畫]|タスク|アイデア|進捗)|リマインド",
    r"기억(나|해|하)|전에 (말|얘기)(한|했)|내 (목표|계획|할 일|아이디어|진행)|리마인드|알림 설정",
)
_COMPILED = tuple(re.compile(p, re.I) for p in _PATTERNS)


def needs(text):
    """True when the request depends on the owner's history, goals or reminders."""
    if not isinstance(text, str):
        return False
    value = " ".join(text.split())[:2000]
    return any(p.search(value) for p in _COMPILED)
