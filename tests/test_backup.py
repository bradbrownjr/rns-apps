"""Verify the BBS backup restores committed LoRD data from an active WAL."""
import importlib.util
from contextlib import closing
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('apps_backup', ROOT / 'tools' / 'backup.py')
backup_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup_module)


class BackupTests(unittest.TestCase):
    def test_lord_wal_is_snapshotted_and_restorable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            apps = root / 'apps'
            state = apps / 'rns-lord' / 'state'
            state.mkdir(parents=True)
            (state / 'lord.ldy').write_text('event configuration')
            (apps / 'users.json').write_text('{}')
            files = root / 'files'
            files.mkdir()
            (files / 'example.txt').write_text('example')
            db = sqlite3.connect(state / 'lord.db')
            try:
                db.execute('PRAGMA journal_mode=WAL')
                db.execute('PRAGMA wal_autocheckpoint=0')
                db.execute('CREATE TABLE player (name TEXT, gold INTEGER)')
                db.execute('INSERT INTO player VALUES (?, ?)', ('Knight', 405))
                db.commit()
                self.assertTrue((state / 'lord.db-wal').exists())
                with mock.patch.object(backup_module, 'APPS', str(apps)), \
                     mock.patch.object(backup_module, 'FILES', str(files)):
                    archive, _ = backup_module.backup(str(root / 'backups'), 7)
                db.execute('UPDATE player SET gold = 1')
                db.commit()
                with tarfile.open(archive, 'r:gz') as tar:
                    names = tar.getnames()
                    self.assertEqual(names.count(backup_module.LORD_DB), 1)
                    self.assertNotIn(backup_module.LORD_DB + '-wal', names)
                    self.assertNotIn(backup_module.LORD_DB + '-shm', names)
                    self.assertIn('apps/rns-lord/state/lord.ldy', names)
                    self.assertIn('apps/users.json', names)
                    self.assertIn('files/example.txt', names)
                    restored = root / 'restored.db'
                    restored.write_bytes(tar.extractfile(backup_module.LORD_DB).read())
                with closing(sqlite3.connect(restored)) as copy:
                    self.assertEqual(copy.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
                    self.assertEqual(copy.execute('SELECT name, gold FROM player').fetchone(), ('Knight', 405))
            finally:
                db.close()

    def test_backup_without_lord_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            apps = root / 'apps'
            apps.mkdir()
            (apps / 'users.json').write_text('{}')
            with mock.patch.object(backup_module, 'APPS', str(apps)), \
                 mock.patch.object(backup_module, 'FILES', str(root / 'missing')):
                archive, _ = backup_module.backup(str(root / 'backups'), 7)
            with tarfile.open(archive, 'r:gz') as tar:
                self.assertIn('apps/users.json', tar.getnames())
                self.assertNotIn(backup_module.LORD_DB, tar.getnames())


if __name__ == '__main__':
    unittest.main()
