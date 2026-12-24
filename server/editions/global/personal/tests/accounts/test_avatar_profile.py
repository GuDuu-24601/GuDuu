# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Owner-delegated checks for P0-02a. Authored only; not executed during development."""
import copy
import unittest
from unittest.mock import patch

from guduu_personal.accounts import avatar_profile as profiles


class AvatarProfile(unittest.TestCase):
    def test_unknown_authority_and_identity_fields_are_rejected_without_writes(self):
        for field in ('actor', 'bot', 'permissions', 'memory', 'name', 'avatar'):
            account = {'name': 'Existing', 'revision': 'r'}
            before = copy.deepcopy(account)
            value = profiles.blank()
            value[field] = 'not allowed'
            with self.assertRaises(profiles.InvalidProfile):
                profiles.update(account, value, 0)
            self.assertEqual(account, before)

    def test_account_scope_and_existing_settings_are_preserved(self):
        first = {'name': 'One', 'revision': 'r', 'memories': [{'content': 'private'}]}
        second = {'name': 'Two', 'revision': 's'}
        value = profiles.blank()
        value['purpose'] = 'Review supplied material'
        self.assertTrue(profiles.update(first, value, 0))
        self.assertEqual(profiles.projection(second)['version'], 0)
        self.assertEqual(first['name'], 'One')
        self.assertEqual(first['memories'], [{'content': 'private'}])
        self.assertFalse(profiles.projection(first)['runtime_applied'])

    def test_versions_reject_stale_writes_and_noop_preserves_revision(self):
        account = {'revision': 'r'}
        value = profiles.blank()
        value['role'] = 'Research'
        profiles.update(account, value, 0)
        before = copy.deepcopy(account)
        with self.assertRaisesRegex(profiles.InvalidProfile, 'PROFILE_CHANGED'):
            profiles.update(account, profiles.blank(), 0)
        self.assertEqual(account, before)
        self.assertFalse(profiles.update(account, value, 1))
        self.assertEqual(account, before)
        with self.assertRaises(profiles.InvalidProfile):
            profiles.update(account, value, True)

    def test_skill_references_do_not_enable_skills_and_missing_is_visible(self):
        account = {'revision': 'r'}
        skill = {'id': 'example', 'enabled': False, 'missing': []}
        value = profiles.blank()
        value['skill_ids'] = ['example']
        with patch.object(profiles.skills, 'catalog', return_value=[skill]):
            profiles.update(account, value, 0)
            self.assertFalse(profiles.projection(account)['inherited']['skills'][0]['enabled'])
        self.assertFalse(skill['enabled'])
        with patch.object(profiles.skills, 'catalog', return_value=[]):
            reference = profiles.projection(account)['inherited']['skills'][0]
            self.assertFalse(reference['exists'])
            with self.assertRaisesRegex(profiles.InvalidProfile, 'UNKNOWN_SKILL_REFERENCE'):
                profiles.update(account, value, 1)

    def test_input_limits_and_example_copies(self):
        bad_values = [{'role': 'x' * 81}, {'role': '\ud800'}, {'sources': ['a'] * 13},
                      {'boundaries': ['same', ' same ']}, {'deliverables': 'not a list'}]
        for change in bad_values:
            with self.assertRaises(profiles.InvalidProfile):
                profiles.validate(dict(profiles.blank(), **change))
        example = profiles.catalogue()[0]['profile']
        example['sources'].append('private')
        self.assertNotIn('private', profiles.catalogue()[0]['profile']['sources'])


if __name__ == '__main__':
    unittest.main()
