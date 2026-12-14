"""Isolated engineering drills. No product database or real CI connection."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/release/controller"))
from state import ReleaseState


PLAN = {"repository": "test/runtime", "version": "0.10.0", "source": "a" * 40}
REQUEST = ("original", "CI", "unique-request", {"source": PLAN["source"]})
RECEIPT = {"run": 47, "attempt": 1}


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.directory = self.root / "state"

    def test_R02_two_clients_only_one_dispatch_then_reconcile_after_disconnect(self):
        ready = Barrier(2)
        accepted = []

        def client():
            ready.wait(timeout=10)
            with closing(ReleaseState(self.directory)) as state:
                state.begin("original", PLAN)
                if state.claim(*REQUEST):
                    accepted.append((REQUEST[2], PLAN["source"], RECEIPT))
                    # Disconnect between remote acceptance and our local commit.
                    return True
                return False

        with ThreadPoolExecutor(2) as pool:
            claims = list(pool.map(lambda _: client(), range(2)))
        self.assertCountEqual(claims, [True, False])
        self.assertEqual(len(accepted), 1)

        with closing(ReleaseState(self.directory)) as state:
            state.check("original", PLAN)
            self.assertTrue(state.has_intent("original", "CI"))
            self.assertIsNone(state.receipt("original", "CI"))
            pending, = state.status("original")["pending"]
            self.assertFalse(state.claim(*REQUEST))
            matches = [result for request, sha, result in accepted if
                       (request, sha) == (pending["requestId"], pending["binding"]["source"])]
            original, = matches
            state.reconcile(*REQUEST, original)
            state.reconcile(*REQUEST, original)
            self.assertEqual(state.status("original")["eventCount"], 3)

        with closing(ReleaseState(self.directory)) as state:
            self.assertFalse(state.claim(*REQUEST))
            self.assertEqual(state.receipt("original", "CI"), RECEIPT)
            self.assertEqual(state.status("original")["pending"], [])

    def test_R02_no_rebinding_or_duplicate_import(self):
        with closing(ReleaseState(self.directory)) as state:
            state.begin("original", PLAN)
            state.begin("original", dict(reversed(list(PLAN.items()))))
            self.assertEqual(state.status("original")["eventCount"], 1)
            with self.assertRaises(ValueError):
                state.begin("other", dict(PLAN, repository="TEST/runtime"))
            with self.assertRaises(ValueError):
                state.begin("original", dict(PLAN, source="b" * 40))
            with self.assertRaises(ValueError):
                state.check("original", dict(PLAN, extra=True))
            with self.assertRaises(ValueError):
                state.reconcile(*REQUEST, RECEIPT)
            self.assertTrue(state.claim(*REQUEST))
            for change in [("CI", "new-request", REQUEST[3]),
                           ("publish", REQUEST[2], REQUEST[3]),
                           ("CI", REQUEST[2], {"source": "b" * 40})]:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    state.claim("original", *change)
            state.reconcile(*REQUEST, RECEIPT)
            with self.assertRaises(ValueError):
                state.reconcile(*REQUEST, dict(RECEIPT, attempt=2))
            self.assertEqual(state.receipt("original", "CI"), RECEIPT)

    def test_R05_read_only_status_has_no_side_effects(self):
        with self.assertRaises(FileNotFoundError):
            ReleaseState(self.directory, read_only=True)
        self.assertFalse(self.directory.exists())
        with closing(ReleaseState(self.directory)) as state:
            state.begin("original", PLAN)
            state.record("original", "S1", {"tests": 32})
            path = state.path
        before = path.read_bytes()
        with closing(ReleaseState(self.directory, read_only=True)) as state:
            state.check("original", PLAN)
            self.assertEqual(state.status("original")["latest"]["data"], {"tests": 32})
            with self.assertRaises(ValueError):
                state.claim(*REQUEST)
            with self.assertRaises(ValueError):
                state.record("original", "S1", {})
        self.assertEqual(path.read_bytes(), before)

    def test_R05_ledger_snapshot_survives_interleaved_actions(self):
        ledger = {"state": "RUNNING", "activeStage": "rc", "stages": {"checks": {"tests": 32}}}
        with closing(ReleaseState(self.directory)) as state:
            state.begin("original", PLAN)
            self.assertIsNone(state.status("original")["latestState"])
            state.record("original", "checks", {"state": "RUNNING"})
            state.record("original", "rc", ledger)
            state.claim(*REQUEST)
            self.assertEqual(state.status("original")["latestState"], ledger)
            state.reconcile(*REQUEST, RECEIPT)
        with closing(ReleaseState(self.directory, read_only=True)) as restarted:
            view = restarted.status("original")
            self.assertEqual(view["latestState"], ledger)
            self.assertEqual(view["latest"]["kind"], "receipt")
            self.assertEqual(view["latest"]["data"], RECEIPT)

    def test_R05_lost_receipt_or_tampering_blocks_resume(self):
        for i, sql in enumerate([
            "DELETE FROM events WHERE kind='receipt'",
            "UPDATE events SET data='{}' WHERE kind='intent'",
            "UPDATE events SET stage='S5' WHERE kind='plan'",
            "UPDATE runs SET plan=replace(plan,'source','altered')",
        ]):
            directory = self.directory / str(i)
            with self.subTest(sql=sql):
                with closing(ReleaseState(directory)) as state:
                    state.begin("original", PLAN)
                    state.claim(*REQUEST)
                    state.reconcile(*REQUEST, RECEIPT)
                with closing(sqlite3.connect(state.path)) as db:
                    db.execute(sql)
                    db.commit()
                with closing(ReleaseState(directory)) as resumed:
                    with self.assertRaises(ValueError):
                        resumed.status("original")
                    with self.assertRaises(ValueError):
                        resumed.claim(*REQUEST)

    def test_R05_never_reinitialize_a_lost_or_truncated_journal(self):
        for reason in ("lost", "truncated"):
            directory = self.directory / reason
            with closing(ReleaseState(directory)) as state:
                state.begin("original", PLAN)
                state.claim(*REQUEST)
            if reason == "lost":
                state.path.unlink()
            else:
                state.path.write_bytes(b"")
            with self.assertRaises(ValueError):
                ReleaseState(directory)
            self.assertFalse(state.path.exists() and state.path.stat().st_size)

    def test_R05_only_private_external_state(self):
        self.directory.mkdir(mode=0o700)
        self.directory.chmod(0o755)
        with self.assertRaises(ValueError):
            ReleaseState(self.directory)
        self.directory.chmod(0o700)
        alias = self.root / "linked-state"
        alias.symlink_to(self.directory, target_is_directory=True)
        with self.assertRaises(ValueError):
            ReleaseState(alias)
        with self.assertRaises(ValueError):
            ReleaseState(Path(__file__).resolve().parents[2])

    def test_R09_open_client_must_stop_after_schema_upgrade(self):
        with closing(ReleaseState(self.directory)) as old:
            old.begin("original", PLAN)
            with closing(sqlite3.connect(old.path)) as db:
                db.execute("PRAGMA user_version=2")
                db.commit()
            before = old.path.read_bytes()
            with self.assertRaisesRegex(ValueError, "schema"):
                old.claim(*REQUEST)
            self.assertEqual(old.path.read_bytes(), before)

    def test_R09_isolated_upgrade_restart_and_restore_after_failed_migration(self):
        # Synthetic next-schema reader in a disposable clone. The original
        # controller must never start on or write to upgraded SQLite bytes.
        with closing(ReleaseState(self.directory)) as old:
            old.begin("original", PLAN)
            old.claim(*REQUEST)
            old.reconcile(*REQUEST, RECEIPT)
            source = old.path
        original = source.read_bytes()
        snapshot = self.root / "snapshot"
        shutil.copytree(self.directory, snapshot)
        for failure in (False, True):
            isolated = self.root / ("failed" if failure else "upgraded")
            shutil.copytree(snapshot, isolated)
            upgraded = isolated / source.name
            with closing(sqlite3.connect(upgraded)) as db:
                db.execute("PRAGMA user_version=2")
                db.execute("ALTER TABLE events ADD COLUMN revision INTEGER DEFAULT 2")
                db.commit()
                if failure:
                    with self.assertRaises(sqlite3.OperationalError):
                        db.execute("UPDATE missing_table SET id=2")
            migrated = upgraded.read_bytes()
            self.assertNotEqual(migrated, original)
            with closing(sqlite3.connect(upgraded.as_uri() + "?mode=ro", uri=True)) as restarted:
                row = restarted.execute("SELECT revision,stage FROM events WHERE kind='receipt'").fetchone()
                self.assertEqual(row, (2, "CI"))
            with self.assertRaisesRegex(ValueError, "schema"):
                ReleaseState(isolated)
            self.assertEqual(upgraded.read_bytes(), migrated)
            restored = self.root / ("restored-" + isolated.name)
            shutil.copytree(snapshot, restored)
            with closing(ReleaseState(restored)) as recovered:
                recovered.check("original", PLAN)
                self.assertEqual(recovered.receipt("original", "CI"), RECEIPT)
                self.assertFalse(recovered.claim(*REQUEST))
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual((restored / source.name).read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
