# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Observation only. No providers, account access, journal or execution hooks."""
import os

from judgment_schema import DIFFICULTIES, TASK_TYPES

VERSION = "shadow-v1"
SWITCH = "GUDUU_ORCHESTRATION_SHADOW"
STRATEGIES = ("single", "tool_sequence", "evidence_analysis", "independent_review")
HOLDS = ("manual", "special_lane", "privacy", "modality", "capability",
         "cloud_constraint", "incomplete", "background")
REASONS = ("task_depth", "judged_tools", "verify", "decompose", "same")


def compare(kind, difficulty, *, hold=None, tools=False, planning=False):
    """Compare requested tiers. A tier is never an eligible model or a grant."""
    if kind not in TASK_TYPES or difficulty not in DIFFICULTIES:
        return None
    if hold is not None:
        if hold not in HOLDS:
            return None
        return dict(version=VERSION, current=difficulty, candidate=None,
                    strategy=None, reason=hold)
    tier, strategy, reason = difficulty, "single", "same"
    if tools:
        strategy, reason = "tool_sequence", "judged_tools"
    elif planning and difficulty != "standard":
        strategy, reason = "evidence_analysis", "decompose"
    elif kind in ("coding", "reasoning"):
        if difficulty == "standard":
            tier, reason = "complex", "task_depth"
        else:
            strategy, reason = "independent_review", "verify"
    return dict(version=VERSION, current=difficulty, candidate=tier,
                strategy=strategy, reason=reason)


def projection(value):
    """Only stable codes may enter attribution, including when reading old traces."""
    if type(value) is not dict or value.get("version") != VERSION:
        return None
    current, tier = value.get("current"), value.get("candidate")
    reason, strategy = value.get("reason"), value.get("strategy")
    if type(current) is not str or current not in DIFFICULTIES or type(reason) is not str:
        return None
    if reason in HOLDS:
        if tier is not None or strategy is not None:
            return None
    elif (reason not in REASONS or type(tier) is not str or tier not in DIFFICULTIES
          or type(strategy) is not str or strategy not in STRATEGIES):
        return None
    return dict(version=VERSION, current=current, candidate=tier, strategy=strategy, reason=reason)


def observe(meter, *, mode, kind, difficulty, special, restricted, media, constrained):
    """Pin the observation on this meter, separate from the signed selection."""
    if os.environ.get(SWITCH) != VERSION:
        return
    from guduu_personal.privacy import privacy_boundary
    from task_routing import _judgment
    advice = _judgment.get() or {}
    route = meter.route_metadata
    hold = None
    if mode != "auto":
        hold = "manual"
    elif special:
        hold = "special_lane"
    elif restricted or privacy_boundary.required():
        hold = "privacy"
    elif media or kind in ("vision", "video", "long_context"):
        hold = "modality"
    elif advice.get("unavailable_capabilities"):
        hold = "capability"
    elif constrained or route.get("reason") in ("privacy_budget_policy", "subscriber_policy"):
        hold = "cloud_constraint"
    elif route.get("task_type") != kind or not route.get("policy_version"):
        hold = "incomplete"
    meter.shadow_route = projection(compare(
        kind, difficulty, hold=hold,
        tools=bool(advice.get("read_services") or advice.get("web_search")
                   or advice.get("intent") == "task_execution"),
        planning=advice.get("needs_planning") is True,
    ))
