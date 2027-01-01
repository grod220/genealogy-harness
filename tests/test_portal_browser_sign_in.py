"""Each assistant's browser has its own sign-in, and an alert must name the one that needs it."""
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
SITE = "fold3.com"
CHROME = "your regular Chrome (used by Claude)"


def ago(**delta: float) -> str:
    return (NOW - timedelta(**delta)).isoformat(timespec="seconds")


class BrowserSignInTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "project").mkdir()
        (self.root / ".ledger/local").mkdir(parents=True)
        self.path = self.root / "project/portal-status.json"
        prefs = {
            "browser_mode": "antigravity",
            "enforce_single_browser_owner": True,
            "cooperative_browser_handoff": True,
            "notifications": {"enabled": True},
        }
        (self.root / ".ledger/local/portals.json").write_text(json.dumps({"preferences": prefs}), encoding="utf-8")
        self.save({})
        portal_status.save_site_needs({SITE: {"uses": 4, "only": 1}}, self.path, now=NOW)
        self.macos = self.enterContext(
            mock.patch.object(session_guard, "_send_macos_notification", return_value=(True, "ok"))
        )

    def save(self, record: dict) -> None:
        portals = {
            host: {"status": "ok", "checked_utc": ago(minutes=5), "ttl_hours": 6}
            for host, _label, _url in portal_status.PRIORITY_AUTH_PORTALS
        }
        self.path.write_text(json.dumps({"portals": {**portals, **({SITE: record} if record else {})}}), encoding="utf-8")

    def record(self) -> dict:
        return portal_status.load_status(self.path)["portals"][SITE]

    def report(self, owner: str, status: str, minutes: float) -> dict:
        when = NOW + timedelta(minutes=minutes)
        return portal_status.record_usage(SITE, 0, owner=owner, status=status, path=self.path, now=when)

    def budget(self, owner: str, minutes: float = 30, **kw: str) -> dict:
        return portal_status.evaluate_budget(SITE, path=self.path, now=NOW + timedelta(minutes=minutes), owner=owner, **kw)

    def asks(self, minutes: float = 30) -> list[str]:
        res = portal_status.auth_preflight(self.path, now=NOW + timedelta(minutes=minutes))
        return [r["browser"] for r in res["action_required"] if r["origin"] == SITE]

    def banner(self, minutes: float = 30) -> list[dict]:
        power = {"supported": True, "on_ac": True, "battery_pct": 100, "charging": False, "warning": None}
        with mock.patch.object(session_guard, "power_status", return_value=power):
            snap = ops_status.collect_status(self.root, now=NOW + timedelta(minutes=minutes))
        return [i for i in snap["banner"]["items"] if i.get("origin") == SITE]

    def test_codex_signed_out_leaves_claude_admitted_and_raises_no_alert(self) -> None:
        self.report("codex-w1", "auth_expired", 0)
        self.report("claude-w1", "ok", 5)
        self.assertFalse(self.budget("codex-w2")["allowed"])
        self.assertTrue(portal_status.evaluate_portals([SITE], path=self.path, now=NOW, owner="codex")["needs_user"])
        self.assertEqual((self.asks(), self.banner()), ([], []))
        self.assertEqual(self.record()["browsers"]["codex"]["status"], "auth_expired")
        slot = portal_status.start_session(SITE, "claude-w2", 2, path=self.path, now=NOW + timedelta(minutes=30))
        self.assertTrue(slot["allowed"])
        # Order does not matter: a later Codex sign-out while Claude holds the site changes nothing either.
        portal_status.set_portal(SITE, "auth_expired", path=self.path, owner="codex")
        self.assertEqual(self.record()["status"], "auth_expired")
        self.assertEqual((self.asks(31), self.banner(31)), ([], []))

    def test_claude_signed_out_names_the_regular_chrome_everywhere(self) -> None:
        self.report("claude-w1", "auth_expired", 0)
        self.assertIn(CHROME, self.macos.call_args.args[1])
        (ask,) = self.banner()
        self.assertEqual((ask["severity"], ask["owner"], ask["owner_label"]), ("action", "claude", CHROME))
        self.assertIn(f"Sign in with {CHROME}. 4 queued tasks", ask["detail"])
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(portal_status, "datetime", wraps=datetime) as clock:
            clock.now.return_value = NOW + timedelta(minutes=30)
            portal_status.main(["auth-preflight", "--path", str(self.path)])
        self.assertIn(f"in {CHROME}: https://www.fold3.com/", out.getvalue())
        # An idle site asks nobody.
        portal_status.save_site_needs({}, self.path, now=NOW)
        self.assertEqual((self.asks(), [i["severity"] for i in self.banner()]), ([], ["info"]))

    def test_unchecked_browser_gets_one_live_check_and_is_never_signed_out(self) -> None:
        self.report("claude-w1", "auth_expired", 0)
        res = self.budget("codex-w1")
        self.assertEqual((res["allowed"], res["status"]), (True, "unknown"))
        self.assertIn("SIGN-IN NOT CHECKED IN THIS BROWSER", res["prompt_guardrail"])
        # A day later the site falls back to its configured owner, which nobody has checked.
        later = portal_status.auth_preflight(self.path, now=NOW + timedelta(hours=24))
        self.assertEqual([r["browser"] for r in later["verify_live"] if r["origin"] == SITE], [])
        self.assertEqual(portal_status.browsers_in_use(
            SITE, self.record(), portal_status._browser_scope(self.path, NOW + timedelta(hours=24)), NOW + timedelta(hours=24)
        ), ["antigravity"])

    def test_signed_in_report_belongs_to_the_named_browser_until_it_is_checked(self) -> None:
        self.report("codex-w1", "auth_expired", 0)
        self.report("claude-w1", "auth_expired", 5)
        ack = portal_status.ack_signin(SITE, path=self.path, now=NOW + timedelta(minutes=10))
        self.assertEqual(ack["browser_label"], CHROME)
        self.assertEqual(self.record()["browsers"]["codex"]["status"], "auth_expired")
        self.report("codex-w1", "ok", 20)
        self.assertEqual(self.record()["browsers"]["claude"]["status"], "auth_recheck")
        (due,) = portal_status.due_rechecks(self.path, now=NOW + timedelta(minutes=30))
        self.assertEqual((due["browser"], due["reason"]), ("claude", "you reported signing in"))
        self.assertEqual(portal_status.due_rechecks(self.path, now=NOW + timedelta(minutes=30), owner="codex-w1"), [])
        self.assertEqual([i["kind"] for i in self.banner()], ["signin_reported"])
        self.report("claude-w1", "ok", 40)
        self.assertEqual(portal_status.due_rechecks(self.path, now=NOW + timedelta(minutes=50)), [])
        with self.assertRaises(ValueError):
            portal_status.ack_signin(SITE, browser="netscape", path=self.path, now=NOW)

    def test_both_browsers_are_named_when_both_are_needed_and_signed_out(self) -> None:
        out = {"status": "auth_expired", "checked_utc": ago(minutes=5)}
        self.save({
            **out,
            "browsers": {"claude": dict(out), "codex": dict(out)},
            "active_session": {"owner": "claude-w1", "expires_utc": ago(minutes=-60)},
            "wait_queue": [{"owner": "codex-w1", "service": "codex", "ts_utc": ago(minutes=1)}],
        })
        self.assertEqual(self.asks(1), ["claude", "codex"])
        self.assertEqual([i["owner"] for i in self.banner(1)], ["claude", "codex"])

    def test_alerts_are_deduplicated_per_browser(self) -> None:
        for owner, minutes, sent in (("claude-w1", 0, 1), ("claude-w2", 1, 1), ("codex-w1", 2, 2), ("codex-w2", 3, 2)):
            self.report(owner, "auth_expired", minutes)
            self.assertEqual(self.macos.call_count, sent, owner)

    def test_old_records_describe_the_browser_that_last_worked_the_site(self) -> None:
        old = {"status": "auth_expired", "checked_utc": ago(minutes=5), "auth_alert_sent_utc": ago(minutes=5)}
        self.save({**old, "last_owner_service": "claude"})
        self.assertEqual(self.asks(0), ["claude"])
        self.assertFalse(self.budget("claude-w1")["allowed"])
        self.assertTrue(self.budget("codex-w1")["allowed"])
        # The first new report keeps what the old record knew.
        self.report("codex-w1", "ok", 1)
        browsers = {f: b["status"] for f, b in self.record()["browsers"].items()}
        self.assertEqual(browsers, {"claude": "auth_expired", "codex": "ok"})
        # Without a last owner, the configured owner is the best guess.
        self.save(old)
        self.assertEqual(self.asks(0), ["antigravity"])

    def test_shared_rate_limit_stops_every_browser(self) -> None:
        for owner in ("claude-w1", "codex-w1", "agy-w1"):
            self.report(owner, "ok", 0)
        self.report("codex-w1", "rate_limited", 1)
        for owner in ("claude-w1", "codex-w1", "agy-w1"):
            res = self.budget(owner, 2)
            self.assertEqual((res["allowed"], res["status"]), (False, "rate_limited"), owner)
        # A browser that was signed out before the pause is still signed out after it.
        self.save({
            "status": "rate_limited", "checked_utc": ago(hours=2), "cooldown_until_utc": ago(hours=1),
            "browsers": {"codex": {"status": "auth_expired", "checked_utc": ago(hours=3)},
                         "claude": {"status": "ok", "checked_utc": ago(hours=3)}},
        })
        self.assertEqual([self.budget(o, 0)["allowed"] for o in ("codex-w1", "claude-w1")], [False, True])

    def test_signed_in_command_reports_the_browser(self) -> None:
        self.report("claude-w1", "auth_expired", 0)
        out = io.StringIO()
        with redirect_stdout(out):
            code = portal_status.main(["signed-in", SITE, "--browser", "chrome", "--path", str(self.path)])
        self.assertEqual(code, 0)
        self.assertIn(CHROME, out.getvalue())
        self.assertEqual(self.record()["browsers"]["claude"]["status"], "auth_recheck")


if __name__ == "__main__":
    unittest.main()
