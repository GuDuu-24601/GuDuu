# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Durable goal worker; supervise separately with the personal-api runtime configuration."""
import argparse
import os
import time
import signal
import threading
from guduu_personal.memory import memory_views
from guduu_personal.goals import goal_worker_lock
import app
from guduu_personal.goals import goal_followup
from guduu_personal.goals import goal_execution
from guduu_personal.goals import goal_automation
from guduu_personal.goals import goal_notifications
import goal_worker_health
from guduu_personal.goals import goal_replanning
from guduu_personal.goals import goal_heartbeat
from guduu_personal.goals import goal_investigation
from guduu_personal.goals import goal_retention
from guduu_personal.goals import routines
from guduu_personal.connectors import scheduled_writes
from guduu_personal.connectors import connector_writes
from guduu_personal.execution import execution_trace
from guduu_personal.prompts import prompt_amplifier_api


def _run_once(service, *, managed=False):
    started=time.time();states={};counts={}
    for name,operation in [('amplifier_retention',prompt_amplifier_api.purge),('diagnostic_retention',execution_trace.purge),('goal_retention',goal_retention.purge),('connector_recovery',connector_writes.tick),('scheduled_writes',scheduled_writes.tick),('heartbeat',goal_heartbeat.tick),('automatic_steps',goal_automation.tick),('investigations',goal_investigation.tick),('execution_events',goal_execution.tick),('replanning',goal_replanning.tick),('memory_health',memory_views.check_due),('daily_reviews',goal_followup.tick),('routines',routines.tick),('reminders',goal_notifications.tick)]:
        try:counts[name]=operation(service);states[name]='ok'
        except Exception:
            # Do not leak provider responses, credentials or conversation text to logs.
            states[name]='failed';counts[name]=None
    if managed:
        try:
            failures = service.pump_multi_executor()
            states['multi_executor'] = 'failed' if failures else 'ok'
        except Exception:
            states['multi_executor'] = 'failed'
    goal_worker_health.record(service,states,started,time.time())
    return {'states':states,'counts':counts}


def run_once(service=app):
    with goal_worker_lock.acquire(service.ROOT):
        return _run_once(service)


def main(argv=None, service=app):
    parser=argparse.ArgumentParser()
    parser.add_argument('--interval',type=int,default=0)
    args=parser.parse_args(argv)
    if args.interval and args.interval<60:parser.error('interval must be at least 60 seconds')
    mode = os.getenv('PERSONAL_GOAL_EXECUTOR', '')
    if mode not in ('', 'managed'):
        parser.error('invalid goal executor mode')
    managed = mode == 'managed'
    stopped=threading.Event()
    previous={}
    try:
        with goal_worker_lock.acquire(service.ROOT):
            for number in (signal.SIGTERM,signal.SIGINT):
                previous[number]=signal.signal(number,lambda *_:stopped.set())
            if managed:
                from guduu_personal.chat import multi_executor
                if service is not app or multi_executor.managed_app() is not service.app:
                    raise RuntimeError('managed goal worker binding failed')
            while not stopped.is_set():
                result = _run_once(service, managed=True) if managed else _run_once(service)
                print(result,flush=True)
                if not args.interval:break
                stopped.wait(args.interval)
    except goal_worker_lock.AlreadyRunning:
        print('Goal worker already running; no work dispatched.',flush=True)
        return 75
    finally:
        for number,handler in previous.items():signal.signal(number,handler)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
