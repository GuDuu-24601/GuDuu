# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""The guduu-app product skill: the Apple app's operable features, rendered from the native registry.

The skill is static guidance only. Current values, readiness, permissions and receipts come from the
device report for each turn; nothing here authorizes an action or proves one happened.
"""
import argparse
from contextvars import ContextVar
from pathlib import Path
import re

from guduu_personal.catalog import native_capabilities as native

SKILL = Path(__file__).resolve().parents[2] / "product_skills/guduu-app"

# Features that exist only in the catalog device surface, not in the v2/v3 wire report.
CATALOG_ONLY = {
    "local_files": "available",
    "mac_command": "available",
    "mac_screen": "available",
}
# Never proposed by the model: new ideas are captured by the server.
MODEL_EXCLUDED_ACTIONS = {"app.idea_add": "New ideas are captured automatically by the server."}

PARTITIONS = {
    "appearance-language": {
        "title": "Appearance, language and layout",
        "features": {
            "settings": "App settings home screen.",
            "appearance": "Interface theme: light or dark. Colours come from the skin setting when the device reports it; there are no custom fonts.",
            "language": "App interface language.",
            "sidebar": "Sidebar layout, collapsed or expanded.",
        },
        "settings": ("appearance", "skin", "language", "sidebar_collapsed"),
        "actions": ("app.open", "app.set_preference"),
        "guidance": (
            "A request to change or adjust the app's theme or appearance without naming a value means switching "
            "to the other theme: propose ONE app.set_preference card from the reported current appearance to the other "
            "value (light to dark, or dark to light). Do not refuse because the "
            "app is already in one theme, and do not ask which product is meant unless the conversation is clearly about "
            "another product, a web page, code or a document. "
            "Skins (colour sets, each with light and dark) exist only when the report's settings contain skin: "
            "j = Clear Blue 晴藍 (default), l = Ink 墨白, classic = Classic Green 經典綠. Answer which skin is current from "
            "the report. For a named skin propose ONE app.set_preference card with setting skin; for a request to change "
            "the skin or colours without a name, list the skins and ask which. Without skin in the report, say that only "
            "light and dark can be changed in this app version."
        ),
        "direct": (
            "深色模式", "\u6d45色模式", "淺色模式", "暗色模式", "黑色模式", "白色模式", "夜\u95f4模式", "夜間模式", "\u4fa7\u8fb9\u680f", "側邊欄",
            "\u4fa7\u680f", "側欄", "左\u8fb9那\u680f", "左邊那欄", "打\u5f00\u8bbe置", "打開設置", "打開設定", "\u8fdb入\u8bbe置", "進入設置", "進入設定", "去\u8bbe置", "去設置", "\u8bbe置\u9875面", "設置頁面", "設定頁面",
            "界面\u989c色", "界面顏色", "介面顏色", "界面\u8bed言", "界面語言", "介面語言", "太亮了", "太刺眼", "看\u7740刺眼", "看著刺眼", "暗一\u70b9", "暗一點",
            "亮一\u70b9", "亮一點", "\u6362\u4e2a皮\u80a4", "換個皮膚",
            "dark mode", "light mode", "night mode", "sidebar", "open settings", "go to settings", "too bright",
            "ダークモード", "ライトモード", "サイドバー", "다크 모드", "다크모드", "라이트 모드", "사이드바",
        ),
        "terms": (
            "皮\u80a4", "皮膚", "繁\u4f53", "繁體", "\u7b80\u4f53", "簡體", "英文", "中文", "日文", "\u97e9文", "韓文", "settings",
            "darker", "lighter", "english", "chinese", "japanese",
            "界面", "介面", "外\u89c2", "外觀", "主\u9898", "主題", "\u989c色", "顏色", "配色", "深色", "\u6d45色", "淺色", "暗色",
            "黑色模式", "白色模式", "夜\u95f4模式", "夜間模式", "\u8bed言", "語言", "\u4fa7\u680f", "側欄", "\u8fb9\u680f", "邊欄", "\u8bbe置\u9875", "設置頁", "設定頁",
            "appearance", "theme", "dark mode", "light mode", "color", "colour", "language", "sidebar", "interface",
            "外観", "テーマ", "ダークモード", "ライトモード", "言語", "サイドバー",
            "화면", "테마", "다크 모드", "라이트 모드", "언어", "사이드바", "색상",
        ),
    },
    "ai-preferences": {
        "title": "Personal AI preferences",
        "features": {
            "ai_preferences": "Personal AI preferences hub: name, rules, memory and model choices.",
            "ai_memory": "Memories the AI keeps: review, enable, accept, reject or delete entries.",
            "ai_rules": "Personal rules the AI follows.",
            "ai_personal": "Personalization: personal background.",
            "ai_work": "Personalization: work background.",
            "ai_style": "Personalization: reply style.",
            "ai_models": "Model selection and model consent.",
        },
        "settings": (),
        "actions": ("app.open", "app.ai_update"),
        "direct": (
            "你的名字", "叫你", "以\u540e叫我", "以後叫我", "\u79f0呼我", "稱呼我", "你\u8bb0住", "你記住", "\u8bb0住了我", "記住了我",
            "\u8bb0\u5fc6功能", "記憶功能", "以\u540e回\u590d", "以後回覆", "回\u590d\u7b80短", "回覆簡短", "回\u590d短", "回覆短", "回答\u7b80短", "回答簡短",
            "your name", "rename yourself", "call me", "call you", "what you remember", "your memory",
            "あなたの名前", "記憶して", "네 이름", "기억해",
        ),
        "terms": (
            "名字", "\u8bb0住", "記住", "\u79f0呼", "稱呼", "yourself",
            "\u8bb0\u5fc6", "記憶", "\u89c4\u5219", "規則", "模型", "\u4e2a性化", "個性化", "個人化", "回\u590d\u98ce格", "回覆風格", "偏好",
            "memory", "memories", "rules", "model", "personalization", "preferences", "reply style",
            "ルール", "モデル", "パーソナライズ", "기억", "규칙", "모델", "개인화",
        ),
    },
    "ideas-goals": {
        "title": "Ideas, goals, interests and resources",
        "features": {
            "ideas": "Private ideas list.",
            "goals": "Goals with ordered steps, progress and daily review.",
            "activity": "Activity history.",
            "resources": "Saved resources, collections and bookmarks.",
        },
        "settings": (),
        "actions": ("app.open", "app.idea_edit", "app.idea_delete", "app.goal_update",
                    "app.feature_update", "app.feature_manage"),
        "terms": (
            "想法", "目\u6807", "目標", "每日回\u987e", "每日回顧", "\u8d44源", "資源", "收藏", "\u5174趣", "興趣", "活\u52a8\u8bb0\u5f55", "活動記錄", "活動紀錄",
            "idea", "ideas", "goal", "goals", "daily review", "bookmark", "interests",
            "アイデア", "目標", "ブックマーク", "아이디어", "목표", "북마크",
        ),
    },
    "conversations": {
        "title": "Conversations, channels and people",
        "features": {
            "main_chat": "Main AI conversation.",
            "chat_history": "Past conversations.",
            "channels": "Channels.",
            "direct_messages": "Direct messages.",
            "friends": "Friends.",
            "workspaces": "Workspaces.",
            "ai_channels": "AI channels.",
            "attachments": "Attach files the user selects to a message.",
        },
        "settings": ("channel_limit", "direct_limit"),
        "actions": ("app.open", "app.set_preference", "app.workspace_publish", "app.channel_leave", "app.channel_delete",
                    "app.external_start", "app.external_block"),
        "guidance": (
            "The live report lists the channels this account has joined. Leaving any listed channel, and deleting a "
            "personal channel this account created, each go through one confirmation card the user approves on the "
            "device every time. Workspace channels are managed by their workspace. On a self-hosted server that talks to "
            "other servers, the report also lists external conversations; starting one with a full ID on another server, "
            "or blocking its person, each go through a confirmation card. Only the server administrator changes which "
            "servers it talks to, in the setup page."
        ),
        "terms": (
            "\u9891道", "頻道", "退出\u9891道", "退出頻道", "\u5220除\u9891道", "刪除頻道", "私信", "私訊", "好友", "聊天\u8bb0\u5f55", "聊天記錄", "聊天紀錄", "\u5bf9\u8bdd\u8bb0\u5f55", "對話記錄", "對話紀錄", "\u5386史\u5bf9\u8bdd", "歷史對話",
            "工作\u533a", "工作區", "附件",
            "外部對話", "其他伺服器", "聯邦", "封鎖",
            "channel", "channels", "direct message", "friends", "chat history", "workspace", "attachment",
            "external conversation", "another server", "other server", "federation", "block",
            "チャンネル", "友達", "履歴", "채널", "친구", "기록",
        ),
    },
    "connections": {
        "title": "Devices, connectors and permissions",
        "features": {
            "devices": "Linked devices.",
            "connectors": "External service connectors.",
            "mcp": "MCP servers.",
            "skills": "Skills catalog.",
            "device_data": "Device data.",
            "permissions": "Access permissions.",
            "channel_supervision": "Channel supervision.",
            "notifications": "Notifications.",
            "voice_transcription": "Voice transcription.",
            "voice_messages": "Voice messages.",
        },
        "settings": (),
        "actions": ("app.open", "app.connector_write", "app.connector_publish", "app.douyin"),
        "terms": (
            "\u8fde接", "連接", "gmail", "\u90ae件", "郵件", "\u90ae箱", "郵箱", "日\u5386", "日曆", "抖音", "outlook", "calendar", "email", "douyin",
            "メール", "カレンダー", "메일", "캘린더",
            "\u8fde接器", "連接器", "\u8bbe\u5907", "設備", "裝置", "通知", "\u6743限", "權限", "技能", "\u8bed音", "語音",
            "connector", "connectors", "device", "devices", "notification", "notifications", "permission",
            "permissions", "skill", "skills", "mcp", "voice",
            "コネクタ", "デバイス", "通知", "権限", "커넥터", "기기", "알림", "권한",
        ),
    },
    "mac-terminal": {
        "title": "Mac terminal and local files",
        "features": {
            "cli": "Local coding terminal: the bundled Gemini CLI in a user-selected project on Mac.",
            "local_files": "Read, create, replace or remove a user-selected local text file on Mac.",
            "mac_command": "Run an exact Mac command after device confirmation.",
            "mac_screen": "Capture the primary Mac display for local review after device confirmation.",
        },
        "settings": (),
        "actions": ("app.open", "app.local_file", "app.mac_command", "app.mac_screen"),
        "direct": (
            "截\u4e2a屏", "截個屏", "截屏", "我的屏幕", "我屏幕", "我的螢幕", "打\u5f00\u7ec8端", "打開終端", "cli \u4f1a\u8bdd", "cli 會話",
            "take a screenshot", "open terminal", "my screen",
        ),
        "terms": (
            "mac", "屏幕", "螢幕", "桌面", "\u7535\u8111上", "電腦上", "screen", "desktop", "\u753b面", "畫面", "화면 캡처",
            "\u7ec8端", "終端", "命令行", "本地文件", "本機檔案", "截屏", "截\u56fe", "截圖", "螢幕截圖",
            "terminal", "cli", "local file", "screenshot",
            "ターミナル", "スクリーンショット", "터미널", "스크린샷",
        ),
    },
    "account": {
        "title": "Account and plan",
        "features": {
            "account": "Account profile and nickname.",
            "plan_usage": "Plan and usage, read only.",
            "sign_out": "Sign out; the user confirms in the app.",
        },
        "settings": (),
        "actions": ("app.open", "app.account_name"),
        "direct": (
            "退出登\u5f55", "退出登錄", "登出", "我的套餐", "我的用量", "我的昵\u79f0", "我的暱稱",
            "sign out", "log out", "my plan", "my usage", "ログアウト", "로그아웃",
        ),
        "terms": (
            "\u8d26\u53f7", "帳號", "\u8d26\u6237", "帳戶", "套餐", "用量", "昵\u79f0", "暱稱", "退出登\u5f55", "退出登錄", "登出",
            "account", "plan", "usage", "nickname", "sign out", "log out",
            "アカウント", "プラン", "ニックネーム", "계정", "요금제", "닉네임",
        ),
    },
    "unavailable": {
        "title": "Not available",
        "features": {
            "voice_avatar_settings": "Voice and avatar settings.",
            "alarms": "Alarms.",
            "wallet": "Wallet.",
            "credential_vault": "Credential vault.",
        },
        "settings": (),
        "actions": (),
        "terms": (
            "\u95f9\u949f", "鬧鐘", "\u94b1包", "錢包", "\u5934像", "頭像", "密\u7801\u5e93", "密碼庫",
            "alarm", "wallet", "avatar", "アラーム", "ウォレット", "알람", "지갑",
        ),
    },
}

# A request needs an operation word plus an app term, or an operation word plus an explicit app reference.
OPERATIONS = (
    "\u8c03整", "調整", "修改", "更改", "改成", "改\u4e3a", "改為", "\u6362成", "換成", "改", "\u6362", "換", "切\u6362", "切換", "\u8bbe置", "設置",
    "\u8bbe定", "設定", "\u8bbe\u4e3a", "設為", "\u8c03成", "調成", "\u53d8成", "變成", "打\u5f00", "打開", "\u5f00\u542f", "開啟", "\u5173\u95ed", "關閉",
    "\u5173掉", "關掉", "查看", "看看", "看一下", "\u663e示", "顯示", "\u8fdb入", "進入", "去到", "\u542f用", "啟用", "停用", "\u5220除", "刪除",
    "change", "switch", "set", "turn on", "turn off", "enable", "disable", "open", "show", "make", "adjust",
    "go to", "delete", "remove", "use",
    "收起", "展\u5f00", "展開", "建", "\u521b建", "創建", "新建", "\u53d1", "發", "加", "添加", "\u8fde上", "連上", "\u8fde接", "連接",
    "\u6807\u8bb0", "標記", "\u6682停", "暫停", "恢\u590d", "恢復", "\u8fd0行", "運行", "\u6267行", "執行", "截", "退出", "去", "\u5e26我去", "帶我去",
    "\u5220掉", "刪掉", "\u5220了", "刪了", "\u7f16\u8f91", "編輯", "回\u590d", "回覆", "reply", "\u5f00", "開", "叫", "\u8bb0住", "記住", "操作", "管理", "整理",
    "collapse", "expand", "create", "add", "send", "connect", "mark", "pause", "resume", "run", "take", "edit",
    "rename", "call", "manage", "leave",
    "閉じ", "して", "作成", "追加", "送信", "接続", "접어", "만들어", "추가", "보내", "연결",
    "変更", "切り替", "設定", "開いて", "表示", "オンに", "オフに", "変えて", "削除",
    "바꿔", "변경", "설정", "켜", "꺼", "열어", "보여", "삭제",
)
# Questions about the app's live state count as requests when they name the app or the user's own state.
QUESTIONS = ("什\u4e48", "什麼", "\u5417", "嗎", "多少", "哪\u4e2a", "哪個", "有\u6ca1有", "有沒有", "能不能", "可不可以", "可以", "能否",
             "正常", "怎\u4e48\u6837", "怎麼樣", "能做什\u4e48", "能做什麼",
             "what", "which", "is there", "do you", "can you", "how do i", "does", "is my",
             "何", "ですか", "できますか", "뭐", "무엇", "있어", "할 수")
SELF = ("\u73b0在", "現在", "\u5f53前", "當前", "目前", "我的", "我\u4eec的", "我們的", "你的", "my", "current", "currently", "your",
        "今の", "私の", "지금", "내 ")
# Programming, web and writing requests about colors, themes or languages are not about this app.
OUTSIDE = ("css", "html", "react", "swiftui", "javascript", "typescript", "tailwind", "代\u7801", "代碼", "程式", "code",
           "\u7f51\u9875", "網頁", "\u7f51站", "網站", "webpage", "website", "\u8bd7", "詩", "文章", "\u8fd9段", "這段", "\u8fd9句", "這句",
           "翻\u8bd1", "翻譯", "translate", "文字", "衣服", "穿搭", "ウェブ", "코드", "웹")
APP_REFERENCES = ("\u8fd9\u4e2aapp", "這個app", "\u8fd9\u4e2a\u5e94用", "這個應用", "\u8fd9\u4e2a\u8f6f件", "這個軟件", "這個軟體", "guduu", "咕嘟", "the app",
                  "this app", "アプリ", "앱")

_selected = ContextVar("guduu_app_skill", default=None)


def availability():
    return {**native.V2_FEATURES, **CATALOG_ONLY}


def _contains(text, term):
    if term.isascii():
        return re.search(r"(?<![a-z])" + re.escape(term) + r"(?![a-z])", text) is not None
    return term in text


def partitions(text):
    """Return the app areas a request concerns; empty when it is not an app request."""
    if not isinstance(text, str):
        return ()
    value = " ".join(text.lower().split())[:2000]
    explicit = any(_contains(value, ref) for ref in APP_REFERENCES)
    operation = any(_contains(value, word) for word in OPERATIONS) or (
        any(_contains(value, word) for word in QUESTIONS)
        and (explicit or any(_contains(value, word) for word in SELF)))
    found = tuple(
        name for name, part in PARTITIONS.items()
        if any(_contains(value, t) for t in part.get("direct", ()))
        or (operation and any(_contains(value, t) for t in part["terms"])))
    if not explicit and any(_contains(value, word) for word in OUTSIDE):
        # Code, web pages and writing stay in the conversation; Mac terminal work can still mention code.
        found = tuple(name for name in found if name == "mac-terminal")
    if found:
        return found
    return ("appearance-language",) if operation and explicit else ()


def route(text):
    """Remember the areas of an app request for this turn. True means it needs the full app context."""
    found = partitions(text)
    if found:
        from guduu_personal.execution import execution_trace
        scope = execution_trace._scope.get()
        _selected.set((scope[1], scope[2], found) if scope else None)
    return bool(found)


def selected():
    from guduu_personal.execution import execution_trace
    scope, value = execution_trace._scope.get(), _selected.get()
    if not scope or not value or value[:2] != (scope[1], scope[2]):
        return ()
    return value[2]


def _released(feature):
    from guduu_personal.catalog import launch_policy
    return launch_policy.allowed("capabilities", "device." + feature)


def _action_released(action):
    from guduu_personal.catalog import launch_policy
    return launch_policy.allowed("native_actions", action)


def index():
    lines = [
        "# GuDuu app",
        "",
        "You are the main AI inside the GuDuu Apple app (Mac, iPad, iPhone). Questions about the app and requests to "
        "open or change its features and settings concern this app: answer from the live native report and catalog, "
        "and for a change or navigation propose one confirmation card with a listed action. If a requested option does "
        "not exist, say which options exist. This guide is not current state, authorization or proof of execution.",
        "",
        "You can operate this app: changes take effect through a confirmation card the user approves on the device. "
        "Never say you have no interface to operate or cannot change the app. Earlier replies in this conversation that "
        "said so were wrong; do not repeat them.",
        "",
        "Areas:",
    ]
    for name, part in PARTITIONS.items():
        features = [f for f in part["features"] if _released(f)]
        if features:
            lines.append(f"- {name}: {part['title']} ({', '.join(features)})")
    return "\n".join(lines) + "\n"


def reference(name):
    part, states = PARTITIONS[name], availability()
    lines = [f"# {part['title']}", "", "Features (availability from the registry; the live report decides readiness):", ""]
    for feature, purpose in part["features"].items():
        if _released(feature):
            lines.append(f"- `{feature}` ({states[feature]}): {purpose}")
    settings = part["settings"]
    if settings:
        lines += ["", "Settings for app.set_preference (value must differ from the reported current value; "
                  "a request without a value means the other value):", ""]
        lines += [f"- `{s}`: {', '.join(native.ALL_SETTINGS[s])}" for s in settings]
    actions = [a for a in part["actions"] if _action_released(a)]
    if actions:
        lines += ["", "Actions: " + ", ".join(f"`{a}`" for a in actions)]
    if part.get("guidance"):
        lines += ["", part["guidance"]]
    if name == "unavailable":
        lines += ["", "These features cannot be opened or changed. Say so plainly."]
    return "\n".join(lines) + "\n"


def render():
    files = {"SKILL.md": "---\nname: guduu-app\ndescription: Operate the GuDuu Apple app's features and settings "
             "for the current user through confirmed device actions.\n---\n\n" + index()}
    for name in PARTITIONS:
        files[f"references/{name}.md"] = reference(name)
    return files


def overview(surface):
    """The part of the skill prompt that is the same for every native turn."""
    if not surface or surface.get("version") == 1:
        return ""
    return "\nGUDUU APP SKILL.\n" + index()


def prompt(surface):
    """Skill index for every native turn, plus the selected areas of a routed app request."""
    if not surface or surface.get("version") == 1:
        return ""
    chosen = [name for name in selected() if name in PARTITIONS]
    return overview(surface) + "".join("\n" + reference(name) for name in chosen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if the committed skill differs from the registry")
    args = parser.parse_args()
    from guduu_personal.catalog import launch_policy
    with launch_policy.using("development"):
        files = render()
    stale = sorted(p for p, text in files.items() if not (SKILL / p).is_file() or (SKILL / p).read_text(encoding="utf-8") != text)
    if args.check:
        if stale:
            parser.exit(1, "Regenerate guduu-app: python -m guduu_personal.catalog.app_skill\n")
        return
    for path in stale:
        (SKILL / path).parent.mkdir(parents=True, exist_ok=True)
        (SKILL / path).write_text(files[path], encoding="utf-8")


if __name__ == "__main__":
    main()
