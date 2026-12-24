# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Check conversational prose, independently of structured action and UI metadata."""
import re

PROTECTED = re.compile(r'(<guduu_(\w+)>[\s\S]*?</guduu_\2>|\x60\x60\x60[\s\S]*?\x60\x60\x60|\x60[^\x60\n]+\x60|\[memory:[^\]\n]+\])')
MULTILINGUAL = re.compile(r'\b(?:bilingual|multilingual|translat\w*|in both languages)\b|雙語|\u53cc\u8bed|翻[譯\u8bd1]', re.I)


def parts(text):
    end = 0
    for match in PROTECTED.finditer(text):
        yield False, text[end:match.start()]
        yield True, match[0]
        end = match.end()
    yield False, text[end:]


def mismatch(text, language):
    prose = ' '.join(value for protected, value in parts(text) if not protected)
    prose = re.sub(r'(?m)^\s*>[^\n]*|“[^”]*”|「[^」]*」|"[^"\n]*"', '', prose)
    han = len(re.findall('[一-鿿]', prose))
    kana = len(re.findall('[ぁ-ヿ]', prose))
    hangul = len(re.findall('[가-힣]', prose))
    latin = len(re.findall('[a-zA-Z]', prose))
    east = han + kana + hangul
    if language == 'en':
        return east >= 2 and east * 2 >= latin
    if language in ('zh', 'ja', 'ko'):
        if latin >= 20 and latin > east * 6:
            return True
        if language == 'ko':
            return east >= 8 and hangul == 0
        if language == 'zh':
            return kana + hangul >= 5 and kana + hangul > han // 3
        return hangul >= 5 and kana == 0
    return False


def history_for_turn(history, text, language):
    """Exclude only repeated, wrong-language exemplars from this model request."""
    result = []
    i = 0
    while i < len(history):
        row = history[i]
        if row['role'] == 'user' and row['content'] == text and i + 1 < len(history):
            answer = history[i + 1]
            if answer['role'] == 'assistant' and mismatch(answer['content'], language):
                i += 2
                continue
        result.append(row)
        i += 1
    return result


def checked_prose(original, replacements, language):
    pieces = list(parts(original))
    indexes = [i for i, (protected, value) in enumerate(pieces) if not protected and value.strip()]
    if not isinstance(replacements, list) or len(replacements) != len(indexes):
        raise ValueError('INVALID_REPLY_LANGUAGE')
    for i, value in zip(indexes, replacements):
        if not isinstance(value, str) or not value.strip() or re.search(r'<\s*/?guduu_|\x60\x60\x60|\[memory:', value, re.I):
            raise ValueError('INVALID_REPLY_LANGUAGE')
        old = pieces[i][1]
        pieces[i] = False, old[:len(old)-len(old.lstrip())] + value.strip() + old[len(old.rstrip()):]
    result = ''.join(value for _, value in pieces)
    if len(result) > 128000 or mismatch(result, language):
        raise ValueError('INVALID_REPLY_LANGUAGE')
    return result
