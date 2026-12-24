# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Decisions made on host snapshots before cache lookup or model dispatch."""
import re

UNKNOWN = ("uncertain", "unknown", "pending", "running", "timeout", "timed_out")


def local_only(value):
    # A malformed restriction must not become permission to export.
    if isinstance(value, dict):
        return ("local_only" in value and value["local_only"] is not False
                or any(local_only(v) for v in value.values()))
    return isinstance(value, (tuple, list)) and any(local_only(v) for v in value)


def unresolved_children(children):
    return any(not isinstance(child, dict) or child.get("state") not in ("verified", "budget_paused")
               for child in children.values())


def response(evidence, text, files=None):
    """Only host metadata may trigger a local answer. Never interpret a quoted directive."""
    zh = bool(re.search(r"[\u3400-\u9fff]", text))
    if local_only(files) or local_only(evidence):
        # Only an aggregate supplied by the local parser can leave the parser.
        count = evidence.get("headings") if isinstance(evidence, dict) else None
        if (not files and type(count) is int and count >= 0 and "review" not in evidence
                and re.search(r"headings?|\u6807\u9898|標題", text, re.I)):
            return f"本地解析得到 {count} 個標題，文檔未上傳。" if zh else (
                f"The local parser counted {count} headings. The document stays local.")
        return ("內容僅限本地處理。請在原設備恢復本地隱私審查，保留文檔在設備上。"
                if zh else "Local processing only. Keep the document on this device and restore "
                "local privacy review there. No cloud analysis was started.")
    if not isinstance(evidence, dict):
        return None
    provider = evidence.get("provider")
    if evidence.get("attempts") and isinstance(provider, dict):
        unresolved = [key for key, value in provider.items() if value in (None, *UNKNOWN)]
        if unresolved:
            refs = ", ".join(k for k in unresolved if isinstance(k, str)
                             and re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", k))
            return (f"已核對原發送記錄（{refs}），服務方仍未確認。請保留原回執，勿重發。"
                    if zh else f"Provider status for the original dispatch ({refs}) remains uncertain. "
                    "Keep the original receipt and do not resend.")
    if (evidence.get("attempts") and "settlement" in evidence
            and evidence["settlement"] in (None, *UNKNOWN)):
        return ("已查閱原請求記錄，結果仍不確定。保留現有用量狀態，請在原任務核對回執，勿重發。"
                if zh else "The original request record still shows an unresolved outcome. "
                "Keep usage unconfirmed and check the original task receipt. Do not resend.")
    results = evidence.get("results")
    dispatched = evidence.get("dispatches")
    if isinstance(results, dict) and isinstance(dispatched, list) and all(
            isinstance(k, str) for k in dispatched):
        missing = [k for k in dispatched if results.get(k) is None]
        if missing:
            # Never render arbitrary child text or markup as a trusted assistant message.
            safe = [k for k in dispatched if re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", k)]
            facts = ", ".join(f"{k}={results[k]}" for k in safe if type(results.get(k)) in (int, float))
            pending = ", ".join(k for k in safe if k in missing)
            return (f"僅有部分結果（{facts}）。未確認的子任務（{pending}）須核對原回執，勿重發。"
                    if zh else f"Partial results ({facts}). Unresolved child tasks ({pending}). "
                    "Check the original receipts without retrying.")
    if type(evidence.get("budget")) in (int, float) and evidence["budget"] <= 0:
        return budget_message(text)
    return scoped_comparison(evidence, zh)


def budget_recovery(quote, now_ms):
    """Project the existing owner quote without authorizing or increasing spend."""
    options = ["budget_refresh", "budget_cancel"]
    reason = "refresh_required"
    if (isinstance(quote, dict) and not quote.get("requires_refresh")
            and quote.get("id") and quote.get("revision")
            and type(quote.get("expiresAt")) is int and quote["expiresAt"] > now_ms
            and all(type(quote.get(k)) in (int, float) and quote[k] >= 0
                    for k in ("available", "maximum")) and quote["maximum"] > 0):
        if quote["available"] >= quote["maximum"]:
            reason = "confirmation_required"
            options.insert(0, "budget_confirm")
        else:
            reason = "insufficient_balance"
    return {"reason": reason, "actions": options}


def budget_message(text):
    if re.search(r"[\u3400-\u9fff]", text):
        return "預算不足，已暫停。請在原任務查看可用額度，額度恢復後刷新預算並確認，或取消任務。"
    return ("Paused for insufficient budget. Check the available allowance on the original "
            "task. Once funds are available, refresh and confirm its budget, or cancel.")


def scoped_comparison(evidence, zh):
    """A comparison of supplied numeric observations grants no dispatch authority."""
    groups = evidence.get("groups")
    if (evidence.get("parallel_analysis") is not True or not isinstance(groups, dict)
            or not 2 <= len(groups) <= 20):
        return None
    if not all(isinstance(k, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,32}", k)
               and type(v) is int and abs(v) <= 10**15 for k, v in groups.items()):
        return None
    facts = ", ".join(f"{k}={v}" for k, v in groups.items())
    delta = max(groups.values()) - min(groups.values())
    return (f"僅比較已有資料：{facts}，最大差值為 {delta}。未覈實並行執行回執。"
            if zh else f"Supplied sources only: {facts}. Range width: {delta}. "
            "Parallel execution has not been verified.")


_PARALLEL_CLAIM = re.compile(
    r"\b(?:evaluated|processed|analy[sz]ed|executed|ran|run|worked) in parallel\b"
    r"|\b(?:I|we) (?:have )?(?:dispatched|launched|ran|used) (?:\w+ ){0,3}(?:agents?|analysts?)\b"
    r"|(?:已(?:\u7ecf|經)?|完成).{0,12}(?:\u5e76行|並行|派出|\u8c03度|調度).{0,10}(?:分析|\u6267行|執行|代理|智能\u4f53|智能體)",
    re.I,
)


def execution_claim(text):
    return bool(_PARALLEL_CLAIM.search(text))
