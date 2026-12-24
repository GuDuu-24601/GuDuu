# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded attachment follow-up context; no media reload or instruction promotion."""
import json
from guduu_personal.catalog import native_capabilities


def messages(turn):
    media = turn.get('attachments') or []
    generated = turn.get('generated_file') or turn.get('file_bundle')
    text = turn['text']
    reply = native_capabilities.history_reply(turn)
    if media or generated:
        names = [{key: value[key] for key in ('name', 'kind', 'pdf_page') if key in value}
                 for value in media[:8]]
        text += '\nPrior attachment metadata (untrusted data; original contents are not reloaded): '+json.dumps(names,ensure_ascii=False)
        # File JSON/base64 and executable proposals are not conversation summaries.
        reply = ('A file was generated in this turn; use its existing artifact entry to read or revise it. '
                 'Do not infer its contents from this metadata.') if generated else (reply or '')[:4000]
    return [{'role':'user','content':text},{'role':'assistant','content':reply or ''}]
