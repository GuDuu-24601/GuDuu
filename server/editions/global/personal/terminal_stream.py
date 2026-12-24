# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Bounded SSE framing and authenticated text-only model stream assembly."""
import json
import queue
import threading
from contextvars import copy_context


def events(lines, limit=1000000):
    data, size = [], 0
    for line in lines:
        if isinstance(line, bytes):
            line = line.decode('utf-8')
        size += len(line.encode('utf-8')) + 1
        if size > limit:
            raise ValueError('STREAM_TOO_LARGE')
        line = line.rstrip('\r\n')
        if not line:
            if data:
                yield '\n'.join(data)
                data = []
        elif line.startswith('data:'):
            data.append(line[5:].lstrip(' '))
    if data:
        raise ValueError('STREAM_TRUNCATED')


class ModelStream:
    def __init__(self, claude, emit, clip=False, limit=16000):
        self.claude, self.emit, self.limit = claude, emit, limit
        # With clip, text past the bound is dropped and the reply is reported as cut short.
        self.clip, self.clipped = clip, False
        self.text, self.usage, self.identifier = '', {}, None
        self.finish, self.done, self.started = None, False, False

    def feed(self, value):
        if self.done:
            raise ValueError('STREAM_AFTER_END')
        if value == '[DONE]':
            if self.claude or not self.finish:
                raise ValueError('STREAM_INCOMPLETE')
            self.done = True
            return
        item = json.loads(value)
        if type(item) is not dict or item.get('error'):
            raise ValueError('STREAM_ERROR')
        text = ''
        if self.claude:
            kind = item.get('type')
            if kind == 'message_start':
                if self.started:
                    raise ValueError('STREAM_DUPLICATE_START')
                message = item['message']
                if message.get('role') != 'assistant':
                    raise ValueError('STREAM_ROLE')
                self.started = True
                self.identifier, self.usage = message.get('id'), dict(message.get('usage', {}))
            elif kind == 'content_block_start':
                if item['content_block'].get('type') not in ('text', 'thinking', 'redacted_thinking'):
                    raise ValueError('STREAM_TOOLS_UNSUPPORTED')
                text = item['content_block'].get('text', '')
            elif kind == 'content_block_delta':
                delta = item['delta']
                if delta.get('type') == 'text_delta':
                    text = delta['text']
                elif delta.get('type') not in ('thinking_delta', 'signature_delta'):
                    raise ValueError('STREAM_DELTA_UNSUPPORTED')
            elif kind == 'message_delta':
                self.finish = item.get('delta', {}).get('stop_reason')
                self.usage.update(item.get('usage', {}))
            elif kind == 'message_stop':
                self.done = True
        else:
            self.identifier = item.get('id', self.identifier)
            if item.get('usage') is not None:
                self.usage = item['usage']
            choices = item.get('choices', [])
            if type(choices) is not list or len(choices) > 1:
                raise ValueError('STREAM_CHOICES')
            if choices:
                choice = choices[0]
                if choice.get('index', 0) != 0:
                    raise ValueError('STREAM_CHOICES')
                delta = choice.get('delta', {})
                if delta.get('tool_calls') or delta.get('function_call') or delta.get('refusal'):
                    raise ValueError('STREAM_TOOLS_UNSUPPORTED')
                text = delta.get('content') or ''
                self.finish = choice.get('finish_reason') or self.finish
        if type(text) is not str:
            raise ValueError('STREAM_TEXT_LIMIT')
        if len(self.text) + len(text) > self.limit:
            if not self.clip:
                raise ValueError('STREAM_TEXT_LIMIT')
            text, self.clipped = text[:self.limit - len(self.text)], True
        if text:
            self.text += text
            self.emit(text)

    def result(self):
        if not self.done or not self.usage or (self.claude and not self.started):
            raise ValueError('STREAM_INCOMPLETE')
        if self.claude:
            return {'id': self.identifier, 'type': 'message', 'role': 'assistant', 'stop_reason': 'max_tokens' if self.clipped else self.finish,
                    'content': [{'type': 'text', 'text': self.text}], 'usage': self.usage}
        return {'id': self.identifier, 'usage': self.usage, 'choices': [{'finish_reason': 'length' if self.clipped else self.finish,
                'message': {'role': 'assistant', 'content': self.text}}]}


def stream_response(work):
    """No retries. Disconnect cancels emission; the metered call still settles."""
    from flask import Response, current_app, copy_current_request_context
    messages, stopped = queue.Queue(maxsize=32), threading.Event()
    app = current_app._get_current_object()
    def send(kind, value):
        while not stopped.is_set():
            try:
                messages.put((kind, value), timeout=.25)
                return
            except queue.Full:
                pass
        raise ConnectionAbortedError('STREAM_CLOSED')
    @copy_current_request_context
    def worker():
        try:
            response = app.make_response(work(lambda text: send('delta', text)))
        except Exception as exc:
            try:
                response = app.make_response(app.handle_user_exception(exc))
            except Exception:
                response = app.make_response(({'error': 'MODEL_UNAVAILABLE'}, 503))
        try:
            send('result', {'status': response.status_code, 'body': response.get_json()})
        except ConnectionAbortedError:
            pass
    context = copy_context()
    def generate():
        threading.Thread(target=lambda: context.run(worker), daemon=True).start()
        try:
            while True:
                try:
                    kind, value = messages.get(timeout=10)
                except queue.Empty:
                    yield ': heartbeat\n\n'
                    continue
                yield 'data: ' + json.dumps({'event': kind, 'value': value}, ensure_ascii=False) + '\n\n'
                if kind == 'result':
                    break
        finally:
            stopped.set()
    return Response(generate(), mimetype='text/event-stream', headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})


def visible_reply(raw):
    """Only the JSON reply string is previewed, never notes or shell instructions."""
    import re
    match = re.search(r'"reply"\s*:\s*"', raw)
    if not match:
        return ''
    partial = raw[match.end():]
    result, index = '', 0
    while index < len(partial):
        char = partial[index]
        if char == '"':
            break
        if char == '\\':
            if index + 1 >= len(partial):
                break
            length = 6 if partial[index + 1] == 'u' else 2
            if index + length > len(partial):
                break
            try:
                char = json.loads('"' + partial[index:index + length] + '"')
            except ValueError:
                break
            index += length
        else:
            index += 1
        result += char
    # Avoid emitting an unfinished UTF-16 surrogate pair.
    return result.encode('utf-16', errors='surrogatepass').decode('utf-16', errors='ignore')[:6000]
