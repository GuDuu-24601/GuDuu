# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Node-side goal/idea advice validation for the shared judgment contract.

judgment_schema ships in the guduu_personal_protocol wheel and must stay free of
node imports. Importing this module registers the node validators with it.
"""
import judgment_schema


def goal_advice_valid(value):
    from guduu_personal.goals.goal_followup import valid as valid_goal, valid_idea
    from guduu_personal.discovery.idea_stage import valid as valid_stage
    from guduu_personal.goals.goal_execution import valid as valid_execution
    return bool(valid_execution(value.get('goal_execution')) and valid_goal(value.get('goal'))
                and valid_idea(value.get('idea')) and valid_stage(value.get('idea_stage')))


judgment_schema.register_goal_validator(goal_advice_valid)
