# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Account projections bound to live service hooks and the existing transaction."""


def bind_membership_projection(host):
    def membership_projection(c, actor):
        ledger = host.stripe_billing.store(host.ROOT)
        subscription = ledger.subscription(actor)
        if subscription["status"] != "active":
            return None
        usage = ledger.view(actor, "general")
        scale = 1000000
        with ledger.tx() as lc:
            period = ledger.current(lc, actor)
            rows = lc.execute(
                "SELECT * FROM paid_calls WHERE owner=? AND invoice=? ORDER BY created DESC LIMIT 1000",
                (actor, period["invoice"]),
            ).fetchall()
        groups = {}
        for call in rows:
            if call["window_start"] < usage["week_start"] - 7 * 86400:
                continue
            key = (call["task"], call["window_start"])
            if key not in groups:
                record = c.execute(
                    "SELECT document FROM turns WHERE actor=? AND id=?", (actor, call["task"])
                ).fetchone()
                title = (
                    host.unseal(actor, call["task"], record["document"]).get("text", "GuDuu 任務")[:80]
                    if record
                    else "GuDuu 任務"
                )
                groups[key] = {
                    "id": call["task"] + ":" + str(call["window_start"]),
                    "title": title,
                    "time": host.time.strftime("%Y-%m-%d %H:%M UTC", host.time.gmtime(call["created"])),
                    "period": "current" if call["window_start"] == usage["week_start"] else "previous",
                    "status": "settled",
                    "charged": 0,
                    "reserved": 0,
                    "stages": [],
                }
            item = groups[key]
            item["charged"] += call["charged"] / scale
            if call["status"] in ("reserved", "unknown"):
                item["reserved"] += call["reserved"] / scale
                item["status"] = (
                    "unknown" if call["status"] == "unknown" or item["status"] == "unknown" else "held"
                )
            if call["status"] == "overrun":
                item["status"] = "unknown"
            if call["charged"]:
                item["stages"].append({"name": "GuDuu 處理步驟", "credits": call["charged"] / scale})
        date = lambda stamp: host.time.strftime("%Y-%m-%d %H:%M UTC", host.time.gmtime(stamp))
        funding = usage.get("funding", {})
        plan = funding.get("subscription", usage)
        gift = funding.get(
            "gift", {"limit_units": 0, "used_units": 0, "held_units": 0, "remaining_units": 0}
        )
        return {
            "gift": {
                k: gift[v] / scale
                for k, v in [
                    ("total", "limit_units"),
                    ("used", "used_units"),
                    ("held", "held_units"),
                    ("available", "remaining_units"),
                ]
            },
            "giftExpiresAt": date(usage["resets_at"]) if gift["limit_units"] else None,
            "purchased": {
                k: funding.get("purchased", {}).get(v, 0) / scale
                for k, v in [
                    ("limit", "limit_units"),
                    ("used", "used_units"),
                    ("held", "held_units"),
                    ("available", "remaining_units"),
                ]
            },
            "totalAvailable": usage["remaining_units"] / scale,
            "lifetime": subscription["plan"] == "founder",
            "monthlyPrice": subscription["paid_cents"] / 100,
            "monthlyCredits": usage.get(
                "monthly_subscription_limit_units", usage["monthly_limit_units"]
            )
            / scale,
            "renewalDate": date(subscription["ends_at"]),
            "cancelled": subscription["cancel_at_period_end"],
            "period": date(usage["week_start"]) + " — " + date(usage["resets_at"]),
            "resetDate": date(usage["resets_at"]),
            "limit": plan["limit_units"] / scale,
            "available": plan["remaining_units"] / scale,
            "used": plan["used_units"] / scale,
            "held": plan["held_units"] / scale,
            "calls": list(groups.values()),
        }


    return membership_projection
