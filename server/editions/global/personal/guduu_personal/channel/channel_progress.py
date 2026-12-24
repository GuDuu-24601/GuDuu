# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Best-effort, source-bound UI progress. Never authorizes or retries model work."""
import time
from urllib.parse import quote

EVENT = 'co.guduu.ai_progress.v1'
PROCESS_EVENT = 'co.guduu.ai_process.v1'
PHASES = {'processing', 'context_ready', 'report_read', 'generating', 'generated', 'checking', 'delivering', 'done', 'failed', 'quiet'}

class ChannelProgress:
    def __init__(self, http, matrix, room, robot, source, transaction, guard, status, outbox=None):
        self.http, self.matrix, self.room, self.robot = http, matrix, room, robot
        self.source, self.transaction, self.guard, self.status = source, transaction, guard, status
        self.outbox = outbox
        self.steps = []
        self.base = matrix + '/_matrix/client/v3/rooms/' + quote(room, safe='')

    def record(self, phase, *, summary=None, outcome=None, model=None, sources=None):
        if phase not in PHASES or len(self.steps) >= 20 or any(step['phase'] == phase for step in self.steps):
            return
        step = {'phase': phase, 'at': int(time.time() * 1000)}
        for key, value in [('summary', summary), ('outcome', outcome), ('model', model)]:
            if isinstance(value, str) and len(value) <= 1000:
                step[key] = value
        if isinstance(sources, list) and len(sources) <= 20:
            step['sources'] = [dict(title=v['title'], event=v['event']) for v in sources
                if isinstance(v, dict) and isinstance(v.get('title'), str) and len(v['title']) <= 200
                and isinstance(v.get('event'), str) and v['event'].startswith('$') and len(v['event']) <= 255]
        self.steps.append(step)
        if self.outbox:
            try:
                self.outbox.save(list(self.steps))
            except Exception:
                pass  # Still attempt immediate delivery when persistence is unavailable.
        try:
            self.guard()
            self.http.put(self.base + '/send/' + PROCESS_EVENT + '/' + self.transaction + '-process-' + phase,
                json={'version': 1, 'source': self.source, 'run': self.transaction,
                      'steps': list(self.steps),
                      'm.relates_to': {'rel_type': 'm.reference', 'event_id': self.source}}, timeout=3).raise_for_status()
            if self.outbox:
                self.outbox.acknowledge(self.steps)
        except Exception:
            pass  # The next checkpoint carries earlier steps; never replay model work.

    def emit(self, phase, **details):
        self.record(phase, **details)
        try:
            self.guard()
            self.http.put(self.base + '/send/' + EVENT + '/' + self.transaction + '-progress-' + phase,
                json={'version': 1, 'source': self.source, 'phase': phase,
                      'expires_at': int(time.time() * 1000) + 90000}, timeout=3).raise_for_status()
        except Exception:
            pass  # A broken indicator must not repeat or fail the user's request.

    def __enter__(self):
        try:
            self.guard()
            self.http.post(self.base + '/receipt/m.read/' + quote(self.source, safe=''), json={}, timeout=3).raise_for_status()
        except Exception:
            pass
        self.emit('processing', summary='已收到本次頻道請求。', sources=[dict(title='觸發本次回覆的頻道消息', event=self.source)])
        return self

    def __exit__(self, kind, value, traceback):
        try:
            result = self.status()
            self.emit('quiet' if result == 'quiet' else 'done' if result == 'sent' else 'failed',
                outcome='本次未發送回覆。' if result == 'quiet' else '答覆已發送並保存。' if result == 'sent' else '未確認發送完成，請核對主聊天；不自動重試。')
        except Exception:
            pass
        return False
