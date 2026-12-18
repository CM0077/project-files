"""Ensure reinstalling from the template cannot restore evening scans."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "ops/workflow-templates/private-run.yml"


class RunTemplateTests(unittest.TestCase):
    def test_daytime_schedules_only(self):
        source = TEMPLATE.read_text(encoding="utf-8")
        crons = re.findall(r"(?m)^ *- cron: '([^']+)'", source)
        self.assertCountEqual(crons, [
            "19 3 * * 1-5", "04 10 * * 1-5", "27 10 * * 1-5",
            "40 10 * * 1-5", "12 11 * * 1-5",
        ])
        self.assertNotRegex(source, r"(?m)^ *OWNER_INTRADAY_CADENCE:")
        self.assertIn('ref: ${{ github.sha }}', source)
        self.assertIn('DAILY_SCAN_PRIVATE_ORIGIN: ${{ secrets.DAILY_SCAN_PRIVATE_ORIGIN }}', source)

    def test_cutoff_before_feed_work(self):
        source = TEMPLATE.read_text(encoding="utf-8")
        start = source.index('          hhmm="$(TZ=Asia/Kolkata date +%H%M)"')
        end = source.index('          d="$(mktemp -d)"', start)
        self.assertLess(end, source.index('python provider_schedule.py'))
        self.assertLess(end, source.index('python provider_owner_scan.py'))
        self.assertIn('10#$hhmm >= 1700', source[start:end])
        self.assertIn('exit 0', source[start:end])
        self.assertIn('if: github.ref == format(\'refs/heads/{0}\', github.event.repository.default_branch)', source)
