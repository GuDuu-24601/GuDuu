# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import unittest
import test_sessions as fixture

class History(unittest.TestCase):
    call = fixture.Sessions.call

    def setUp(self):
        fixture.Sessions.setUp(self)
        self.thread = self.call().get_json()['thread']

    def test_owner_pagination_and_minimal_projection(self):
        app = fixture.service
        with app.database() as db:
            for i in range(42):
                ident = f'{i:032x}'
                doc = {'text':'private original', 'reply':'private reply',
                       'native_action_receipt':{'intent':'app.set_preference','status':'verified'}}
                db.execute('INSERT INTO turns VALUES (?,?,?,?,?,?)',
                           ('one',ident,self.thread,'succeeded',i,app.seal('one',ident,doc)))
            db.execute('INSERT INTO turns VALUES (?,?,?,?,?,?)',
                       ('other','foreign',self.thread,'succeeded',99,'not decryptable by one'))
        request = {'action':'approval_history','revision':''}
        first = self.call(request).get_json()
        self.assertEqual(len(first['records']),40)
        second = self.call({**request,'before':first['next']}).get_json()
        self.assertEqual(len(second['records']),2)
        self.assertEqual(second['next'],0)
        self.assertEqual(len({r['id'] for r in first['records']+second['records']}),42)
        self.assertNotIn('private',str(first))
        self.assertEqual(self.call({**request,'before':-1}).status_code,400)
