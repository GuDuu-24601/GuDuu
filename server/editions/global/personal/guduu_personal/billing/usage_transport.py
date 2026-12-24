# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""One-shot, metered personal model transport.

The host supplies verified ownership. Neither callers' text nor credentials are
written to the journal. A timeout keeps a hold; it is never a free retry.
"""
import json
import uuid
from guduu_personal.privacy import privacy_http as httpx
from guduu_personal.billing import task_budget
from guduu_personal.privacy import privacy_tasks
from guduu_personal.context import context_budget
from guduu_personal.execution import execution_trace, failure_reasons
from guduu_personal.execution import execution_replay
import base64
import time

from guduu_personal.billing.weekly_usage import UsageError

# Bound for parsing usage from a buffered reply. Gateways allow replies of up to
# 32,000 characters; JSON escaping can make each 12 bytes, plus bounded metadata.
# Matches the stream framing limit, so a valid long reply is never left unknown.
USAGE_RESPONSE_LIMIT = 1000000

PURPOSES = frozenset({'dialogue', 'reply_revision', 'prompt_suggestion', 'memory', 'memory_import', 'skill_selection', 'github_selection', 'image_generation', 'image_editing', 'image_composition', 'channel-mention', 'channel-auto', 'task-memory', 'channel-memory'})


class ReservationQuotaDenied(UsageError):
    """The ledger rejected this call before creating its reservation.

    required_tokens is the token hold that was asked for (input bound plus the output
    limit), before any ledger weighting. remaining_units/unit describe the ledger's
    own balance when it could be read; both are None otherwise.
    """
    required_tokens = None
    remaining_units = None
    unit = None

    def detail(self):
        value = {'code': str(self)}
        if type(self.required_tokens) is int:value['required_tokens'] = self.required_tokens
        if type(self.remaining_units) is int and type(self.unit) is str:
            value.update(remaining_units=self.remaining_units, unit=self.unit[:32])
        return value


_ORDINARY_CALL = object()


class MeteredCall:
    def __init__(self, journal, scope, owner, *, task, purpose, model, before_dispatch=None, fit_free_output=False, shadow_quote=_ORDINARY_CALL):
        if purpose not in PURPOSES:
            raise UsageError('INVALID_PURPOSE')
        self.journal, self.scope, self.owner = journal, scope, owner
        self.task, self.purpose, self.model = task, purpose, model
        self.before_dispatch = before_dispatch
        self.fit_free_output = fit_free_output
        self._shadow_quote = shadow_quote
        self.identity = uuid.uuid4().hex
        self.dispatch_authorization = None
        # Optional: verifies the gateway's authenticated not-dispatched answer.
        self.not_dispatched_verifier = None
        self.privacy_authority = None
        self.search_input_bound = 0
        self.web_search = False
        self.search_reserved = False
        self.started = False
        self.dispatched = False
        self.finished = False

    def bind_shadow_quote(self, messages, max_output_tokens, proof):
        """Bind the reply to the same metered attempt that requested the quote."""
        from dataclasses import replace
        from guduu_personal.billing.calibration_bound import ShadowQuote
        if (self.started or type(self._shadow_quote) is not ShadowQuote
                or self._shadow_quote.proof is not None):
            raise UsageError('INVALID_CALIBRATION_ATTEMPT')
        candidate = replace(self._shadow_quote, proof=proof)
        reservation = candidate.verify(self, messages, max_output_tokens)
        self._shadow_quote = candidate
        return reservation

    def reserve(self, messages, max_output_tokens, *, image_input_bound=0):
        if self.before_dispatch:self.before_dispatch()
        if self.started:
            raise UsageError('ALREADY_RESERVED')
        if type(image_input_bound) is not int or image_input_bound not in (0,8192,16384,24576):raise UsageError('INVALID_RESERVATION')
        if type(self.search_input_bound) is not int or self.search_input_bound not in (0, 65536):raise UsageError('INVALID_RESERVATION')
        # Above 8192 only the gateway's operator-set Claude tiers apply; it enforces the bound again.
        if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 64000:
            raise UsageError('INVALID_RESERVATION')
        # A conservative admission hold, explicitly NOT actual token usage.
        # JSON bytes plus framing overhead and an explicit image admission bound.
        # The image bound is not substituted for the provider's actual receipt.
        encoded = json.dumps(messages, ensure_ascii=False).encode('utf-8')
        if len(encoded) > 196608:
            raise UsageError('REQUEST_TOO_LARGE')
        if self._shadow_quote is not _ORDINARY_CALL:
            from guduu_personal.billing.calibration_bound import ShadowQuote
            if type(self._shadow_quote) is not ShadowQuote or image_input_bound:
                raise UsageError('CALIBRATION_BOUND_REQUIRED')
            reservation = self._shadow_quote.verify(self, messages, max_output_tokens)
            self.journal.reserve_tokens(self.scope, self.owner, self.identity, self.task,
                                        self.purpose, self.model, reservation.inputs,
                                        max_output_tokens, calibration=reservation)
            self.started = True
            return max_output_tokens
        reserve=self.journal.reserve_free_tokens if self.fit_free_output else self.journal.reserve_tokens
        input_bound = len(encoded) + 4096 + image_input_bound + self.search_input_bound
        try:
            bounded=reserve(self.scope, self.owner, self.identity, self.task, self.purpose, self.model,
                            input_bound, max_output_tokens)
        except UsageError as exc:
            if str(exc) in ('WEEKLY_BUDGET_EXCEEDED', 'MODEL_BUDGET_EXCEEDED'):
                denied = ReservationQuotaDenied(str(exc))
                denied.required_tokens = input_bound + max_output_tokens
                denied.remaining_units, denied.unit = self._balance()
                raise denied from exc
            raise
        self.started = True
        return bounded if self.fit_free_output else max_output_tokens

    def _balance(self):
        """Best-effort balance for an explanation; never affects admission."""
        try:
            value = self.journal.read(self.scope, self.owner)
            remaining, unit = value.get('remaining_units'), value.get('unit')
            if type(remaining) is int and type(unit) is str:return remaining, unit
        except Exception:
            pass
        return None, None

    def dispatch_key(self):
        if self._shadow_quote is not _ORDINARY_CALL:
            raise UsageError('SHADOW_DISPATCH_DISABLED')
        if not self.started or self.dispatched or self.finished:raise UsageError('INVALID_DISPATCH')
        if self.web_search and hasattr(self.journal,'reserve_search'):
            self.search_reserved = self.journal.reserve_search(self.scope,self.owner,self.identity)
        return self.dispatch_authorization(self) if self.dispatch_authorization else None

    def dispatch(self):
        if self._shadow_quote is not _ORDINARY_CALL:
            raise UsageError('SHADOW_DISPATCH_DISABLED')
        if not self.started or self.dispatched or self.finished:
            raise UsageError('INVALID_DISPATCH')
        if self.before_dispatch:self.before_dispatch()
        task_budget.ensure_dispatch()
        self.dispatched = True
        try:
            execution_trace.dispatch(self, task_budget.task_id(self.task))
        except Exception:
            # Instrumentation must never invalidate an admitted call or cause a retry.
            import logging
            logging.getLogger(__name__).warning("Dispatch diagnostics unavailable")

    def finish(self, usage=None, *, attested_not_dispatched=False):
        if not self.started or self.finished:
            return
        released = not self.dispatched or attested_not_dispatched
        if released:usage = None
        self.journal.settle(self.scope, self.owner, self.identity, usage,
                            not_dispatched=released)
        if self.search_reserved:
            self.journal.settle_search(self.scope,self.owner,self.identity,usage,not_dispatched=released)
        self.finished = True

    def gateway_not_dispatched(self, headers, response, output):
        """Only an authenticated gateway attestation releases a dispatched hold."""
        if self.not_dispatched_verifier is None or response.status_code < 400 or type(output) is not dict:
            return False
        try:
            return self.not_dispatched_verifier(headers.get('Authorization'), response.status_code, output) is True
        except Exception:
            return False  # Anything unverifiable stays unknown.

    def post(self, client, url, *, headers, payload, on_delta=None):
        with privacy_tasks.boundary.credential_scope(self.privacy_authority):
            reviewed=privacy_tasks.preflight(url,headers,payload)
            billable=reviewed if type(reviewed) is dict else payload
            from guduu_personal.privacy import privacy_media_transport
            payload={**payload,'max_tokens':self.reserve(privacy_media_transport.billable_messages(billable), payload['max_tokens'])}
            try:
                key=self.dispatch_key()
                if key is not None:headers={**headers,'Authorization':'Bearer '+key}
                privacy_tasks.preflight(url,headers,payload)
                if privacy_tasks.enabled():
                    privacy_tasks.boundary.install_permit(privacy_tasks.consume_for_dispatch(url,headers,payload))
                self.dispatch()
                execution_replay.record('http_request',{'payload':payload})
                response = receive_stream(client, url, headers, payload, on_delta) if on_delta else client.post(url, headers=headers, json=payload)
                execution_replay.record('http_response',{'status':response.status_code,'body_base64':base64.b64encode(response.content).decode('ascii')})
                # Usage must survive invalid/truncated application replies too.
                usage = output = None
                if len(response.content) <= USAGE_RESPONSE_LIMIT:
                    try:
                        output = response.json()
                        if type(output) is dict:
                            usage = output.get('usage')
                    except (ValueError, TypeError):
                        pass
                if self.gateway_not_dispatched(headers, response, output):
                    self.finish(attested_not_dispatched=True)
                else:
                    self.finish(usage)
                return response
            finally:
                privacy_tasks.boundary.clear_permit()
                self.finish()


def _post(client, settings, *, messages, max_tokens, on_delta=None, decision_format=None):
    # Apply the server-assigned free ceiling to every transport consumer,
    # including memory analysis and selection, before reserving or dispatching.
    if settings.get('_free_output_limit'):
        max_tokens = min(max_tokens, settings['_free_output_limit'])
    payload = {'model': settings['model'], 'stream': bool(on_delta),
               'messages': messages, 'max_tokens': max_tokens}
    if settings.get('_task_instruction') and settings.get('_meter') is not None:
        payload['task_instruction'] = True
    if decision_format is not None:
        from terminal_decision_schema import output_format
        output_format(decision_format, settings.get('_selection', {}).get('actual_model'))
        payload['decision_format'] = decision_format
    if settings.get('_web_search'):
        if decision_format is not None:raise ValueError('SEARCH_STRUCTURED_OUTPUT_UNSUPPORTED')
        payload['web_search']='auto'
        if settings.get('_meter') is None:raise UsageError('INVALID_RESERVATION')
        settings['_meter'].search_input_bound=settings.get('_search_input_bound',0)
        settings['_meter'].web_search=True
    url = settings['endpoint'].rstrip('/') + '/chat/completions'
    headers = {'Authorization': 'Bearer ' + settings['key']}
    meter = settings.get('_meter')
    if meter is not None:
        return meter.post(client, url, headers=headers, payload=payload, **({"on_delta": on_delta} if on_delta else {}))
    privacy_tasks.preflight(url,headers,payload)
    execution_replay.record('http_request',{'payload':payload})
    response=client.post(url, headers=headers, json=payload)
    execution_replay.record('http_response',{'status':response.status_code,'body_base64':base64.b64encode(response.content).decode('ascii')})
    return response


def post(client,settings,*,messages,max_tokens,on_delta=None,decision_format=None):
    context_budget.observe(messages, decision_format=decision_format, stage='transport')
    identity=task_budget.key('http',[messages,max_tokens] + ([decision_format] if decision_format is not None else []) + (['native_web_search'] if settings.get('_web_search') else []))
    saved=task_budget.checkpoint(identity)
    if saved and 'response' in saved:
        execution_trace.emit('checkpoint_reused',reference=identity)
        return httpx.Response(saved['status'],content=saved['response'].encode(),request=httpx.Request('POST','https://checkpoint.invalid'))
    if saved and saved.get('uncertain'):
        execution_trace.emit('checkpoint_uncertain',reference=identity)
        raise RuntimeError('TASK_CHECKPOINT_UNCERTAIN')
    task_budget.checkpoint(identity,{'uncertain':True},write=True)
    started=time.monotonic()
    execution_trace.emit('model_started',reference=settings['model'])
    try:response=_post(client,settings,messages=messages,max_tokens=max_tokens,on_delta=on_delta,**({'decision_format':decision_format} if decision_format is not None else {}))
    except (task_budget.BudgetPause,privacy_tasks.PrivacyPause):
        task_budget.checkpoint(identity,{'paused':True},write=True)
        raise
    except BaseException as exc:
        execution_trace.emit('model_failed',duration_ms=int((time.monotonic()-started)*1000),reason=failure_reasons.model(exc))
        raise
    usage=None
    if len(response.content)<=USAGE_RESPONSE_LIMIT:
        try:usage=response.json().get('usage')
        except (ValueError,AttributeError):pass
    execution_trace.emit('model_finished',usage=usage,duration_ms=int((time.monotonic()-started)*1000),status='returned',
                         reason=failure_reasons.http(response.status_code))
    if len(response.content)<=100000:
        task_budget.checkpoint(identity,{'response':response.text,'status':response.status_code},write=True)
    return response


def _receive_stream(client, url, headers, payload, on_delta, _capture=None):
    from terminal_stream import events
    with client.stream('POST', url, headers=headers, json=payload) as response:
        if response.status_code != 200 or response.headers.get('content-type','').split(';')[0] != 'text/event-stream':
            response.read()
            return response
        for raw in events(response.iter_lines()):
            event = json.loads(raw)
            if _capture is not None:_capture.append(event)
            if event.get('event') == 'delta':
                if type(event.get('value')) is not str:
                    raise ValueError('STREAM_DELTA')
                on_delta(event['value'])
            elif event.get('event') == 'result':
                result = event['value']
                if type(result.get('status')) is not int or type(result.get('body')) is not dict:
                    raise ValueError('STREAM_RESULT')
                return httpx.Response(result['status'], json=result['body'], request=response.request)
            else:
                raise ValueError('STREAM_EVENT')
    raise ValueError('STREAM_INCOMPLETE')


def receive_stream(client,url,headers,payload,on_delta):
    capture=execution_replay.StreamCapture();complete=False
    try:
        result=_receive_stream(client,url,headers,payload,on_delta,_capture=capture)
        complete=True;return result
    finally:capture.finish(complete)
