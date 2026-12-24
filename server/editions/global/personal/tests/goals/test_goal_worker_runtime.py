# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Real process leases and read-only probes; all files are isolated fixtures."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from guduu_personal.goals import goal_worker_lock
import goal_worker_health


class Runtime(unittest.TestCase):
    def test_exclusive_lock_survives_competing_process_and_recovers_after_crash(self):
        with tempfile.TemporaryDirectory() as root:
            code="import sys,time; from guduu_personal.goals.goal_worker_lock import acquire;\nwith acquire(sys.argv[1]):\n print('ready',flush=True)\n time.sleep(30)"
            child=subprocess.Popen([sys.executable,'-c',code,root],stdout=subprocess.PIPE,text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(),'ready')
                with self.assertRaises(goal_worker_lock.AlreadyRunning):
                    with goal_worker_lock.acquire(root):self.fail('duplicate admitted')
            finally:
                child.kill();child.wait(timeout=5);child.stdout.close()
            with goal_worker_lock.acquire(root):pass
            self.assertTrue((Path(root)/'goal-worker.lock').is_file())

    def test_symlink_lock_refused(self):
        with tempfile.TemporaryDirectory() as root:
            target=Path(root)/'other';target.write_text('unchanged')
            (Path(root)/'goal-worker.lock').symlink_to(target)
            with self.assertRaises(OSError):
                with goal_worker_lock.acquire(root):self.fail('symlink admitted')
            self.assertEqual(target.read_text(),'unchanged')

    def test_probe_creates_no_database_and_marks_stale_or_degraded(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(goal_worker_health.check(root)['state'],'unavailable')
            self.assertEqual(list(Path(root).iterdir()),[])
            with sqlite3.connect(Path(root)/'personal.sqlite3') as c:
                goal_worker_health.install(c)
                c.execute('INSERT INTO personal_goal_worker VALUES(1,?,?,?)',(100,110,json.dumps({'reminders':'ok'})))
            self.assertEqual(goal_worker_health.check(root,120)['state'],'running')
            self.assertEqual(goal_worker_health.check(root,411)['state'],'stale')
            with sqlite3.connect(Path(root)/'personal.sqlite3') as c:
                c.execute('UPDATE personal_goal_worker SET document=?',(json.dumps({'reminders':'failed'}),))
            self.assertEqual(goal_worker_health.check(root,120)['state'],'degraded')

    def test_signal_stops_worker_without_another_cycle(self):
        code="""import sys, threading, os, signal
import test_sessions as fixture
sys.modules['app']=fixture.service
import goal_followup_worker as worker
calls=[]
def cycle(service):
    calls.append(1)
    os.kill(os.getpid(),signal.SIGTERM)
    return {'states':{'fixture':'ok'}}
worker._run_once=cycle
assert worker.main(['--interval','60'],fixture.service)==0
assert len(calls)==1
with worker.goal_worker_lock.acquire(fixture.service.ROOT):pass
"""
        result=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
