"""A paused site must be rechecked once its pause ends, and a sign-out must ask the owner only when work waits."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from genealogy_harness.engine import ops_status, portal_status, session_guard

NOW = datetime(2030, 5, 1, 12, 0, tzinfo=timezone.utc)


def ago(**delta: float) -> str:
    return (NOW - timedelta(**delta)).isoformat(timespec="seconds")


class DueRecheckTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "project").mkdir()
        self.path = self.root / "project/portal-status.json"
        self.portals = {
            host: {"status": "ok", "checked_utc": ago(minutes=5), "ttl_hours": 6}
            for host, _label, _url in portal_status.PRIORITY_AUTH_PORTALS
        }

    def save(self, **records: dict) -> None:
        self.portals.update({k.replace("_", "."): v for k, v in records.items()})
        self.path.write_text(json.dumps({"portals": self.portals}), encoding="utf-8")

    def paused(self, minutes_since_end: float) -> dict:
        return {
            "status": "turnstile",
            "consecutive_turnstile_hits": 1,
            "checked_utc": ago(minutes=minutes_since_end + 15),
            "cooldown_until_utc": ago(minutes=minutes_since_end),
        }

    def need(self, now: datetime = NOW, **uses: int) -> None:
        counts = {k.replace("_", "."): {"uses": n, "only": n // 2} for k, n in uses.items()}
        portal_status.save_site_needs(counts, self.path, now=now)

    def test_finished_pause_is_due_then_held_after_the_grace_period(self) -> None:
        self.save(newspapers_com=self.paused(-5))
        self.assertEqual(portal_status.due_rechecks(self.path, now=NOW), [])
        for minutes, held in ((10, False), (240, True)):
            self.save(newspapers_com=self.paused(minutes))
            (row,) = portal_status.due_rechecks(self.path, now=NOW)
            self.assertEqual((row["origin"], row["kind"], row["held"]), ("newspapers.com", "turnstile_recheck", held))
            self.assertIn("bot check", row["reason"])

    def test_any_live_result_clears_the_recheck(self) -> None:
        for result in ("ok", "turnstile", "auth_expired"):
            self.save(newspapers_com=self.paused(240))
            portal_status.set_portal("newspapers.com", result, path=self.path)
            live = datetime.now(timezone.utc)
            origins = {r["origin"] for r in portal_status.due_rechecks(self.path, now=live)}
            self.assertNotIn("newspapers.com", origins, result)

    def test_putting_off_needs_a_reason_expires_and_yields_to_a_newer_sign_in(self) -> None:
        self.save(fold3_com={"status": "auth_expired", "checked_utc": ago(days=20)})
        self.need(fold3_com=2)
        with self.assertRaises(ValueError):
            portal_status.put_off_recheck("fold3.com", " ", path=self.path, now=NOW)
        with self.assertRaises(ValueError):
            portal_status.put_off_recheck("fold3.com", "later", hours=1000, path=self.path, now=NOW)
        portal_status.put_off_recheck("fold3.com", "no targets here", hours=6, path=self.path, now=NOW)
        (row,) = portal_status.due_rechecks(self.path, now=NOW)
        self.assertEqual((row["held"], row["put_off_reason"]), (False, "no targets here"))
        self.assertTrue(portal_status.due_rechecks(self.path, now=NOW + timedelta(hours=7))[0]["held"])
        portal_status.ack_signin("fold3.com", path=self.path, now=NOW + timedelta(minutes=1))
        (row,) = portal_status.due_rechecks(self.path, now=NOW + timedelta(hours=1))
        self.assertEqual((row["held"], row["reason"]), (True, "you reported signing in"))

    def test_lapsed_check_counts_only_when_targets_wait_and_blocks_are_never_due(self) -> None:
        self.save(
            press_example={"status": "ok", "checked_utc": ago(hours=10), "ttl_hours": 6},
            fold3_com={"status": "blocked", "checked_utc": ago(days=30), "cooldown_until_utc": ago(days=29)},
        )
        self.assertEqual(portal_status.due_rechecks(self.path, now=NOW), [])
        rows = portal_status.due_rechecks(self.path, waiting=["press.example", "fold3.com"], now=NOW)
        self.assertEqual([(r["origin"], r["kind"], r["held"]) for r in rows], [("press.example", "check_lapsed", True)])

    def test_recheck_is_not_required_when_nothing_queued_uses_the_site(self) -> None:
        self.save(newspapers_com=self.paused(240), fold3_com={"status": "auth_expired", "checked_utc": ago(days=20)})
        self.need(archion_de=5)
        self.assertEqual(portal_status.due_rechecks(self.path, now=NOW), [])
        self.need(newspapers_com=9)
        (row,) = portal_status.due_rechecks(self.path, now=NOW)
        self.assertEqual((row["origin"], row["waiting_targets"]), ("newspapers.com", 9))
        # A sign-in the owner just reported is always worth one look.
        portal_status.ack_signin("fold3.com", path=self.path, now=NOW)
        self.assertIn("fold3.com", {r["origin"] for r in portal_status.due_rechecks(self.path, now=NOW)})

    def test_sign_out_asks_the_owner_only_when_queued_work_uses_the_site(self) -> None:
        out = {"status": "auth_expired", "checked_utc": ago(minutes=5)}
        self.save(fold3_com=out, ancestry_com=out)

        def split() -> tuple[set[str], set[str]]:
            res = portal_status.auth_preflight(self.path, now=NOW)
            return {r["origin"] for r in res["action_required"]}, {r["origin"] for r in res["signed_out_idle"]}

        self.need(fold3_com=4)
        self.assertEqual(split(), ({"fold3.com"}, {"ancestry.com"}))
        self.need(ancestry_com=20)
        self.assertEqual(split(), ({"ancestry.com"}, {"fold3.com"}))
        # Without trustworthy counts, a priority site still asks and the others stay quiet.
        for stale in (lambda: self.need(now=NOW - timedelta(days=4), fold3_com=4),
                      lambda: (self.root / ".cache/site-needs.json").write_text("{broken", encoding="utf-8")):
            stale()
            self.assertEqual(split(), ({"ancestry.com"}, {"fold3.com"}))

    def test_desktop_notification_follows_the_same_rule(self) -> None:
        self.save()
        local = self.root / ".ledger/local"
        local.mkdir(parents=True)
        (local / "portals.json").write_text(
            json.dumps({"preferences": {"notifications": {"enabled": True}}}), encoding="utf-8"
        )
        live = datetime.now(timezone.utc)
        with mock.patch.object(session_guard, "notify_auth_expired", return_value={"sent": True}) as notify:
            self.need(now=live, archion_de=1)
            portal_status.set_portal("fold3.com", "auth_expired", path=self.path)
            notify.assert_not_called()
            self.need(now=live, fold3_com=1)
            portal_status.set_portal("fold3.com", "auth_expired", path=self.path)
            notify.assert_called_once()

    def test_recheck_due_command_reports_overdue_sites(self) -> None:
        # The command reads the real clock, so use a pause that ended long ago.
        old = "2020-01-01T00:00:00+00:00"
        self.save(newspapers_com={"status": "turnstile", "checked_utc": old, "cooldown_until_utc": old})
        out = io.StringIO()
        with redirect_stdout(out):
            code = portal_status.main(["recheck-due", "--path", str(self.path)])
        self.assertEqual(code, 2)
        self.assertIn("OVERDUE", out.getvalue())

    def banner(self) -> dict:
        power = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with mock.patch.object(session_guard, "power_status", return_value=power):
            return ops_status.collect_status(self.root, now=NOW)["banner"]

    def test_status_page_asks_for_needed_sign_ins_and_notes_the_rest(self) -> None:
        self.save(
            fold3_com={"status": "auth_expired", "checked_utc": ago(hours=2)},
            gedmatch_com={"status": "auth_expired", "checked_utc": ago(days=20)},
            newspapers_com=self.paused(240),
        )
        self.need(fold3_com=4, newspapers_com=9)
        banner = self.banner()
        self.assertEqual(banner["state"], "action_needed")
        (ask,) = [i for i in banner["items"] if i["severity"] == "action"]
        self.assertEqual(ask["title"], "Fold3 sign-in needed")
        self.assertIn("4 queued tasks can use it, and 2 have no other site.", ask["detail"])
        (idle,) = [i for i in banner["items"] if i["kind"] == "signed_out_idle"]
        self.assertEqual((idle["origin"], idle["severity"]), ("gedmatch.com", "info"))
        (due,) = [i for i in banner["items"] if i["kind"] == "turnstile_recheck"]
        self.assertEqual((due["origin"], due["severity"]), ("newspapers.com", "info"))

        portal_status.ack_signin("fold3.com", path=self.path, now=NOW)
        kinds = {i["origin"]: i["kind"] for i in self.banner()["items"]}
        self.assertEqual(kinds["fold3.com"], "signin_reported")

    def test_recheck_skipped_by_a_live_run_is_a_warning(self) -> None:
        self.save(newspapers_com=self.paused(240))
        ops_status.write_heartbeat(archive_root=self.root, run_id="demo-run", phase="research", now=NOW)
        banner = self.banner()
        (due,) = [i for i in banner["items"] if i["kind"] == "turnstile_recheck"]
        self.assertEqual((banner["state"], due["severity"]), ("warning", "warning"))
        self.assertIn("overdue", due["title"])


if __name__ == "__main__":
    unittest.main()
