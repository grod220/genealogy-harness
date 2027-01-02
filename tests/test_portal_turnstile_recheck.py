"""Regression tests for progressive Turnstile backoff, canonical recheck URL, and top-of-summary visibility."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest

from genealogy_harness.engine import portal_status


class PortalTurnstileRecheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.psp = Path(self.tmp.name) / "portal-status.json"
        self.psp.write_text(json.dumps({"portals": {}}), encoding="utf-8")
        self.now = datetime(2026, 12, 13, 10, 0, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_research_portal_turnstile_ladder_30m_2h_12h_72h(self) -> None:
        for origin, canon in (
            ("ancestry.com", "https://www.ancestry.com/search/"),
            ("familysearch.org", "https://www.familysearch.org/en/search/"),
            ("archion.de", "https://www.archion.de/en/"),
        ):
            t = self.now
            expected_minutes = [30, 120, 720, 4320]
            for hit, mins in enumerate(expected_minutes, 1):
                rec = portal_status.record_usage(
                    origin, queries=1, owner=f"w{hit}", status="turnstile",
                    note="BOT_CHECK_DETECTED", path=self.psp, now=t,
                )
                expected_until = (t + timedelta(minutes=mins)).isoformat(timespec="seconds")
                self.assertEqual(rec["cooldown_until_utc"], expected_until, f"{origin} hit #{hit}")
                self.assertEqual(rec["recheck_after_utc"], expected_until)
                self.assertEqual(rec["canonical_recheck_url"], canon)
                self.assertEqual(rec["consecutive_turnstile_hits"], hit)
                self.assertFalse(
                    portal_status.evaluate_budget(origin, path=self.psp, now=t + timedelta(minutes=mins - 1))["allowed"]
                )
                t = t + timedelta(minutes=mins)
                b = portal_status.evaluate_budget(origin, path=self.psp, now=t)
                self.assertTrue(b["allowed"])
                self.assertEqual(b["status"], "turnstile_recheck")
                self.assertIn(canon, b["prompt_guardrail"])

    def test_back_to_back_familysearch_sessions_wait_for_the_10_minute_budget(self) -> None:
        def budget(minutes: int) -> dict:
            return portal_status.evaluate_budget(
                "familysearch.org", 5, path=self.psp, now=self.now + timedelta(minutes=minutes)
            )

        portal_status.record_usage("familysearch.org", queries=5, owner="w1", status="ok", path=self.psp, now=self.now)
        self.assertTrue(budget(2)["allowed"])
        portal_status.record_usage(
            "familysearch.org", queries=30, owner="w2", status="ok", path=self.psp, now=self.now + timedelta(minutes=3)
        )
        blocked = budget(11)
        self.assertFalse(blocked["allowed"])
        ready = (self.now + timedelta(minutes=13)).isoformat(timespec="seconds")
        self.assertTrue(any(ready in reason for reason in blocked["reasons"]), blocked["reasons"])
        self.assertTrue(budget(13)["allowed"])
        self.assertIn("more than 25 loads in any 10 minutes", budget(13)["prompt_guardrail"])

    def test_newspapers_uses_progressive_turnstile_ladder_and_strict_portals_keep_long_cooldowns(self) -> None:
        r_news = portal_status.record_usage(
            "newspapers.com", queries=1, owner="w1", status="turnstile", path=self.psp, now=self.now,
        )
        self.assertEqual(r_news["cooldown_until_utc"], (self.now + timedelta(minutes=15)).isoformat(timespec="seconds"))
        self.assertEqual(r_news["canonical_recheck_url"], "https://www.newspapers.com/search/")

        for origin, hours in (("gedmatch.com", 12), ("example-anubis.de", 6)):
            rec = portal_status.record_usage(
                origin, queries=1, owner="w1", status="turnstile", path=self.psp, now=self.now,
            )
            self.assertEqual(rec["cooldown_until_utc"], (self.now + timedelta(hours=hours)).isoformat(timespec="seconds"))

    def test_summary_surfaces_recheck_ready_at_top_and_quiet_banner_flags_recheck(self) -> None:
        past = datetime.now(timezone.utc) - timedelta(minutes=45)
        portal_status.record_usage("ancestry.com", queries=1, owner="w27", status="turnstile", path=self.psp, now=past)
        portal_status.record_usage("blocked-host.example", queries=1, owner="w1", status="blocked", path=self.psp, now=past)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = portal_status.main(["summary", "--path", str(self.psp)])
        self.assertEqual(rc, 0)
        lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
        self.assertTrue(lines[0].startswith("Portal Preflight — Ready"))
        self.assertTrue(lines[1].startswith("Recheck ready (single-probe):"))
        self.assertIn("ancestry.com (turnstile_recheck)", lines[1])

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = portal_status.main([
                "start-session", "ancestry.com", "--owner", "w28", "--queries", "5",
                "--quiet-banner", "--path", str(self.psp),
            ])
        self.assertEqual(rc2, 0)
        self.assertIn("TURNSTILE RECHECK: probe https://www.ancestry.com/search/ first", buf2.getvalue())

    def test_record_usage_cli_emits_wakeup_timer_hint_on_turnstile(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = portal_status.main([
                "record-usage", "familysearch.org", "--queries", "0", "--status", "turnstile",
                "--note", "BOT_CHECK_DETECTED", "--path", str(self.psp),
            ])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("TimerCondition='never'", out)
        self.assertIn("https://www.familysearch.org/en/search/", out)

    def test_prompt_guardrail_and_quiet_banner_warn_against_bot_keywords_in_click_scripts(self) -> None:
        b = portal_status.evaluate_budget("archion.de", path=self.psp, now=self.now)
        self.assertIn("NO BOT-CHECK REGEXES IN CLICK SCRIPTS", b["prompt_guardrail"])
        self.assertIn(".click()", b["prompt_guardrail"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = portal_status.main(["budget", "archion.de", "--quiet-banner", "--path", str(self.psp)])
        self.assertEqual(rc, 0)
        self.assertIn("NEVER put bot/CAPTCHA keywords in `.click()` scripts", buf.getvalue())

    def test_familysearch_guardrail_warns_catalog_first_over_personas_count_100(self) -> None:
        b = portal_status.evaluate_budget("familysearch.org", path=self.psp, now=self.now)
        self.assertIn("Catalog/film-first", b["prompt_guardrail"])
        self.assertIn("/service/search/hr/v2/personas", b["prompt_guardrail"])
        self.assertIn("count<=20", b["prompt_guardrail"])


if __name__ == "__main__":
    unittest.main()
