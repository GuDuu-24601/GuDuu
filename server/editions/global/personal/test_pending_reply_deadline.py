# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Production orphan detection on real isolated SQLite rows; no provider calls."""
import ast,json,sqlite3,tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
source=ast.parse(Path(__file__).with_name('app.py').read_text())
function=next(n for n in source.body if isinstance(n,ast.FunctionDef) and n.name=='expire_pending')
clock=[1000];namespace={'time':SimpleNamespace(time=lambda:clock[0]),'unseal':lambda actor,identity,value:json.loads(value)}
exec(compile(ast.Module(body=[function],type_ignores=[]),'app.py','exec'),namespace)
class PendingDeadlineTests(unittest.TestCase):
 def setUp(self):clock[0]=1000;namespace['unseal']=lambda actor,identity,value:json.loads(value)
 def schema(self,c):c.execute('CREATE TABLE turns(actor,id,status,created,document)')
 def test_ordinary_and_natural_waits_survive_refresh(self):
  for natural in (False,True):
   for age in (75,90,110,150,330,360,389,390):
    with self.subTest(natural=natural,age=age),sqlite3.connect(':memory:') as c:
     self.schema(c);doc=json.dumps({'natural':natural})
     c.execute('INSERT INTO turns VALUES(?,?,?,?,?)',('owner','request','pending',1000-age,doc))
     namespace['expire_pending'](c,'owner')
     self.assertEqual(c.execute('SELECT status,document FROM turns').fetchone(),('pending',doc))
 def test_only_expired_owner_pending_changes_and_no_receipt_or_balance_write(self):
  with sqlite3.connect(':memory:') as c:
   self.schema(c);c.execute('CREATE TABLE usage(balance,receipt)');c.execute("INSERT INTO usage VALUES(123,'unchanged')")
   rows=[('owner','old','pending',609,'{}'),('owner','known','succeeded',1,'{}'),('owner','unknown','uncertain',1,'{}'),('owner','stop','stopped',1,'{}'),('owner','cancel','discarded',1,'{}'),('owner','budget','budget_paused',1,'{}'),('other','pending','pending',1,'{}')]
   c.executemany('INSERT INTO turns VALUES(?,?,?,?,?)',rows)
   namespace['expire_pending'](c,'owner');namespace['expire_pending'](c,'owner')
   self.assertEqual(c.execute('SELECT * FROM turns ORDER BY id').fetchall(),sorted([('owner','old','uncertain',609,'{}'),*rows[1:]],key=lambda r:r[1]))
   self.assertEqual(c.execute('SELECT * FROM usage').fetchall(),[(123,'unchanged')])
 def test_real_segment_progress_wins_but_refresh_cannot_renew_it(self):
  with sqlite3.connect(':memory:') as c:
   self.schema(c);doc=json.dumps({'generation_progress':{'phase':'generating','updated':990}})
   c.execute('INSERT INTO turns VALUES(?,?,?,?,?)',('owner','request','pending',600,doc))
   namespace['expire_pending'](c,'owner');clock[0]=1109;namespace['expire_pending'](c,'owner')
   self.assertEqual(c.execute('SELECT status,document FROM turns').fetchone(),('pending',doc))
   clock[0]=1110;namespace['expire_pending'](c,'owner')
   self.assertEqual(c.execute('SELECT status,document FROM turns').fetchone(),('uncertain',doc))
 def test_continuous_trusted_progress_has_absolute_510_second_bound(self):
  for age,expected in ((390,'pending'),(509,'pending'),(510,'uncertain'),(511,'uncertain')):
   with self.subTest(age=age),sqlite3.connect(':memory:') as c:
    self.schema(c);doc=json.dumps({'generation_progress':{'phase':'generating','updated':1000}})
    c.execute('INSERT INTO turns VALUES(?,?,?,?,?)',('owner','request','pending',1000-age,doc))
    namespace['expire_pending'](c,'owner')
    self.assertEqual(c.execute('SELECT status,document FROM turns').fetchone(),(expected,doc))
 def test_invalid_future_or_non_generation_progress_cannot_extend(self):
  for progress in ({'phase':'generating','updated':1001},{'phase':'generating','updated':True},{'phase':'generating','updated':'999'},{'phase':'other','updated':999},{'phase':'generating','updated':0}):
   with self.subTest(progress=progress),sqlite3.connect(':memory:') as c:
    self.schema(c);c.execute('INSERT INTO turns VALUES(?,?,?,?,?)',('owner','request','pending',1,json.dumps({'generation_progress':progress})))
    namespace['expire_pending'](c,'owner')
    self.assertEqual(c.execute('SELECT status FROM turns').fetchone(),('uncertain',))
 def test_concurrent_completion_cancellation_and_progress_are_not_overwritten(self):
  for state,doc in [('succeeded','{"reply":"complete"}'),('stopped','{}'),('pending','{"generation_progress":{"phase":"generating","updated":999}}')]:
   with self.subTest(state=state),tempfile.TemporaryDirectory() as folder:
    path=Path(folder)/'turns.sqlite3'
    with sqlite3.connect(path) as c:
     self.schema(c);c.execute('INSERT INTO turns VALUES(?,?,?,?,?)',('owner','request','pending',1,'{}'));c.commit()
     def raced(actor,identity,value):
      with sqlite3.connect(path) as other:other.execute('UPDATE turns SET status=?,document=? WHERE id=?',(state,doc,identity))
      return json.loads(value)
     namespace['unseal']=raced;namespace['expire_pending'](c,'owner')
     self.assertEqual(c.execute('SELECT status,document FROM turns').fetchone(),(state,doc))
if __name__=='__main__':unittest.main()
