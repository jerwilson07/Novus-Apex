"""Registration-only Bingo retirement regression checks."""
import ast
from pathlib import Path
import unittest
import bingo_registration
import bot

class RegistrationOnlyTests(unittest.TestCase):
    def test_signup_import_and_notification_survive_retirement(self):
        self.assertTrue(callable(bingo_registration.run))
        self.assertTrue(callable(bingo_registration.planning_destination))
        self.assertTrue(callable(bot.post_bingo_registration_milestones))
        self.assertTrue(callable(bot.render_bingo_registration_dashboard))
        tree = ast.parse(Path(bot.__file__).read_text())
        imports = {a.name for n in ast.walk(tree) if isinstance(n,ast.Import) for a in n.names}
        imports.update(n.module for n in ast.walk(tree) if isinstance(n,ast.ImportFrom))
        self.assertFalse(imports.intersection({"bingo_v4","bingo_v4_scoring","onyx_strategy_demo"}))
        self.assertFalse(hasattr(bot,"onyx_sandbox"))
        self.assertFalse(hasattr(bot,"OnyxPanel"))
        ready = next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="on_ready")
        source = ast.unparse(ready)
        self.assertIn("run_bingo_registration(bot, store)",source)
        self.assertIn("post_bingo_registration_milestones()",source)
        self.assertIn("run_bingo_skill_review(bot, store)",source)
        self.assertNotIn("mark_offline",source)

    def test_skill_entries_use_current_eligible_names(self):
        import json
        from bingo_skill_review import eligible_entries, report_filename
        rows = [
            {"normalized_rsn":"current","submitted_at":"12/01/2026 10:00:00","response_key":"a","response_json":json.dumps({"rsn":"old","pvm_rating":"5"})},
            {"normalized_rsn":"current","submitted_at":"12/02/2026 10:00:00","response_key":"b","response_json":json.dumps({"rsn":"old","pvm_rating":"8"})},
        ]
        self.assertEqual(eligible_entries(rows),[{"rsn":"current","pvm_rating":"8"}])
        self.assertEqual(report_filename(40),"novus_bingo_skill_milestone_40.png")
    def test_docker_manifest_keeps_reports_not_gameplay(self):
        docker = Path(bot.__file__).with_name("Dockerfile").read_text()
        self.assertIn("bingo_registration.py",docker)
        self.assertIn("bingo_skill_review.py",docker)
        for name in ("onyx_strategy_demo.py","bingo_v4.py","bingo_v4_scoring.py"):
            self.assertNotIn(name,docker)


class SheetOnlySignupTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_sheet_rows_count_and_old_exclusions_do_not_apply(self):
        import asyncio
        import aiosqlite
        from types import SimpleNamespace
        async with aiosqlite.connect(":memory:") as db:
            db.row_factory=aiosqlite.Row
            async def all_rows(sql):
                async with db.execute(sql) as cursor:
                    return await cursor.fetchall()
            async def one_row(sql):
                async with db.execute(sql) as cursor:
                    return await cursor.fetchone()
            store=SimpleNamespace(conn=db,lock=asyncio.Lock(),all=all_rows,one=one_row)
            await db.execute("CREATE TABLE bingo_registration_membership (response_key TEXT PRIMARY KEY,wom_player_id INTEGER,status TEXT,checked_at TEXT)")
            await db.execute("INSERT INTO bingo_registration_membership VALUES ('b',NULL,'unverified_rsn','old')")
            await db.execute("INSERT INTO bingo_registration_membership VALUES ('c',123,'not_current_member','old')")
            await db.commit()
            rows=[("a","current","t","{}"),("b","old name","t","{}"),("c","former","t","{}"),("d","current","t","{}")]
            await bingo_registration.store_snapshot(store,rows)
            meta=await one_row("SELECT * FROM bingo_registration_sync")
            self.assertEqual((meta["response_count"],meta["unique_count"],meta["duplicate_count"]),(4,3,1))
            self.assertEqual(len(await all_rows("SELECT * FROM bingo_registrations WHERE active=1")),4)
            self.assertEqual((await one_row("SELECT status FROM bingo_registration_membership WHERE response_key='b'"))["status"],"unverified_rsn")
            await bingo_registration.store_snapshot(store,rows[:2])
            self.assertEqual(len(await all_rows("SELECT * FROM bingo_registrations WHERE active=1")),2)
            self.assertEqual((await one_row("SELECT unique_count FROM bingo_registration_sync"))["unique_count"],2)
            with self.assertRaises(ValueError):
                await bingo_registration.store_snapshot(store,[])
            self.assertEqual((await one_row("SELECT unique_count FROM bingo_registration_sync"))["unique_count"],2)

    def test_normalize_duplicate_names_and_no_roster_dependency(self):
        self.assertEqual(bingo_registration.normalize_rsn(" TEOC "),bingo_registration.normalize_rsn("teoc"))
        self.assertEqual(bingo_registration.normalize_rsn("P_P"),"p p")
        self.assertFalse(hasattr(bingo_registration,"get_membership_roster"))
        self.assertFalse(hasattr(bingo_registration,"classify_records"))
