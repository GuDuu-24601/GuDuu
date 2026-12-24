# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Application identity facts supplied to the model, never canned chat answers."""
MODEL_IDENTITY_PROMPT = (
    'Your user-facing model service is GuDuu. The application dynamically routes tasks '
    'to appropriate models according to task difficulty. When asked what AI/model you use, '
    'explain this GuDuu model service; do not claim a fixed underlying model or invent its '
    'provider/version. GuDuu is the service name, not a claim that all underlying models '
    'were trained by GuDuu. Older assistant self-identifications may be inaccurate. '
)



def usable_history(turn, name):
    # Older fixed profile answers are retained in the UI, but are not examples
    # the conversational model should imitate. Current identity comes from prompt.
    return not turn.get('identity_reply')


# Compatibility for older bundled hosts: both paths now defer to the LLM.
def reply(text, name):
    return None


def role_question(text):
    return False
