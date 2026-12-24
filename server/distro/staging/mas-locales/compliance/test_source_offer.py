# Copyright (c) 2026 GUDUUOS INC. SPDX-License-Identifier: AGPL-3.0-only
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import prepare
from install_notice import install


class SourceOfferTests(unittest.TestCase):
    def archive(self, path, member=None):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w:gz') as tar:
            info = tarfile.TarInfo(member or f'matrix-authentication-service-{prepare.COMMIT}/LICENSE')
            body = b'upstream license fixture'
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
        path.write_bytes(data.getvalue())
        return prepare.digest(data.getvalue())

    def test_private_files_are_excluded_and_output_is_reproducible(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/prepare.REL).mkdir(parents=True)
            (root/prepare.REL/'source-files.json').write_text(json.dumps({'files':['public.txt']}))
            (root/'public.txt').write_text('public patch')
            (root/'private.env').write_text('private deployment settings must not ship')
            archive = root/'upstream.tgz'
            checksum = self.archive(archive)
            with patch.object(prepare, 'ARCHIVE_SHA256', checksum):
                files = prepare.collect(root, archive)
            packed = prepare.pack(files)
            self.assertEqual(packed, prepare.pack(files))
            with tarfile.open(fileobj=io.BytesIO(packed)) as tar:
                self.assertNotIn('private.env', tar.getnames())
                self.assertEqual(tar.extractfile('public.txt').read(), b'public patch')
            self.assertNotIn(b'private deployment', packed)

    def test_rejects_tampered_upstream_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary)/'source.tgz'
            self.archive(archive)
            with self.assertRaisesRegex(ValueError, 'checksum'):
                prepare.upstream_files(archive)

    def test_rejects_archive_traversal_even_with_matching_checksum(self):
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary)/'source.tgz'
            checksum = self.archive(archive, f'matrix-authentication-service-{prepare.COMMIT}/../private')
            with patch.object(prepare, 'ARCHIVE_SHA256', checksum):
                with self.assertRaises(ValueError):
                    prepare.upstream_files(archive)

    def test_rejects_allowlisted_symlink_to_private_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary);(root/prepare.REL).mkdir(parents=True)
            (root/prepare.REL/'source-files.json').write_text(json.dumps({'files':['public.txt']}))
            (root/'private.env').write_text('private fixture')
            (root/'public.txt').symlink_to(root/'private.env')
            archive=root/'source.tgz';checksum=self.archive(archive)
            with patch.object(prepare, 'ARCHIVE_SHA256', checksum):
                with self.assertRaisesRegex(ValueError, 'Unsafe'):
                    prepare.collect(root,archive)

    def test_upgrade_keeps_old_urls_without_recursive_source_bundles(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/prepare.REL).mkdir(parents=True)
            for name in ('AGPL-3.0.txt', 'NOTICES.txt', 'Apache-2.0.txt'):
                (root/prepare.REL/name).write_text('license fixture')
            files = {'patch.txt': (b'current source', False)}
            old = root/'old'; old.mkdir()
            old_data = prepare.pack({'patch.txt': (b'previous source', False)})
            old_name = 'source-' + prepare.digest(old_data) + '.tar.gz'
            (old/old_name).write_bytes(old_data)
            (old/'private.env').write_text('never retain unrelated data')
            store = root/'persistent'; output = root/'new'
            with patch.object(prepare, 'collect', return_value=files):
                sha = prepare.prepare(root, root/'unused', output, old, store)
            current = 'source-' + sha + '.tar.gz'
            self.assertEqual((output/'_legal'/old_name).read_bytes(), old_data)
            self.assertEqual(set(p.name for p in store.iterdir()), {old_name, current})
            self.assertEqual(json.loads((output/'_legal/source.json').read_text())['file'], current)
            self.assertFalse((output/'_legal/private.env').exists())
            with tarfile.open(output/'_legal'/current) as tar:
                self.assertEqual(tar.getnames(), ['patch.txt'])
            # A later deployment still preserves history even without the old container.
            with patch.object(prepare, 'collect', return_value=files):
                prepare.prepare(root, root/'unused', root/'next', archive_store=store)
            self.assertEqual((root/'next/_legal'/old_name).read_bytes(), old_data)

    def test_history_rejects_tampering_and_symlinks_before_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); old = root/'old'; old.mkdir()
            name = 'source-' + prepare.digest(b'original') + '.tar.gz'
            (old/name).write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                prepare.prepare(root, root/'unused', root/'output', old)
            self.assertFalse((root/'output').exists())
            (old/name).unlink(); (root/'secret').write_bytes(b'original')
            (old/name).symlink_to(root/'secret')
            with self.assertRaisesRegex(ValueError, 'Unsafe'):
                prepare.retained_offers(old)

    def test_immutable_archive_is_idempotent_and_cannot_overwrite(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            prepare.write_immutable(root, 'archive', b'first')
            prepare.write_immutable(root, 'archive', b'first')
            with self.assertRaisesRegex(ValueError, 'Conflicting'):
                prepare.write_immutable(root, 'archive', b'changed')
            self.assertEqual((root/'archive').read_bytes(), b'first')
            self.assertEqual([p.name for p in root.iterdir()], ['archive'])

    def test_both_page_shells_offer_source_outside_account_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            (root/'base.html').write_text('<footer><span>© GUDUUOS INC.</span></footer>')
            (root/'app.html').write_text('<head></head><body><div id="root"></div></body>')
            install(root, 'a' * 64)
            for name in ('base.html','app.html'):
                self.assertIn('/assets/guduu/legal/index.html?v=' + 'a' * 64,(root/name).read_text())
            text=(root/'app.html').read_text()
            self.assertLess(text.index('guduu-source-offer'),text.index('id="root"'))
            with self.assertRaises(ValueError):install(root, 'a' * 64)


if __name__ == '__main__':
    unittest.main()
