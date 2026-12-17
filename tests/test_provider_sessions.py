from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import Mock, patch

from test_provider_owner_scan import DAY, HOLIDAYS, KEYS, Market, stamp
import provider_owner_scan as scan
from provider_schedule import skip_reason
from provider_verify import due_session, confirmed, release_check, summary
from provider_data import FeedError


class SessionChecks(TestCase):
    def test_after_midnight_targets_last_elapsed_check(self):
        late = stamp('2026-12-17 00:54')
        for opening in [True, False]:
            self.assertEqual(due_session(late, opening).date(), DAY)
        self.assertEqual(due_session(stamp('2026-12-17 09:24'), True).day, 17)
        self.assertEqual(due_session(stamp('2026-12-17 09:24'), False).day, 16)
        self.assertEqual(due_session(stamp('2026-12-17 14:37:59'), False).day, 16)
        self.assertEqual(due_session(stamp('2026-12-17 14:38'), False).day, 17)
        self.assertEqual(due_session(stamp('2026-12-21 07:00'), False).day, 18)

    def test_never_substitute_good_day_for_missing_receipts(self):
        job = Mock()
        slots = {str(i): 'ok' for i in range(560, 871, 5)}
        event = dict(type='OWNER_AUDIT', days={str(DAY): slots})
        job.state.return_value = dict(events=[event])
        target = due_session(stamp('2026-12-17 00:54'), False)
        self.assertTrue(confirmed(job, target, False, lambda _: None))
        self.assertFalse(confirmed(job, stamp('2026-12-17 14:38'), False, lambda _: None))
        slots.update({'560':'late', '565':'WAIT', '570':'publish error', '999':'ok'})
        del slots['575']
        self.assertFalse(confirmed(job, target, False, lambda _: None))
        self.assertIn('59/63 on time, 1 late, 1 WAIT, 2 unconfirmed', summary(job.state(), DAY))

    def test_partial_session_is_labelled_on_report_and_snapshot(self):
        prior = dict(healthy_scan_session=str(DAY), events=[
            dict(type='OWNER_AUDIT', days={str(DAY):{'560':'ok', '565':'WAIT'}})])
        with patch('provider_owner_report.pdf', return_value={}) as pdf:
            result = scan.closing_pass(Market(), KEYS, stamp('2026-12-16 15:35'), HOLIDAYS, prior)
        self.assertEqual(pdf.call_args.kwargs['coverage'], dict(timely=1, late=0, wait=1, missing=61))
        self.assertIn('Partial session',result['metrics']['reason'])
        self.assertEqual(result['entry_hit_rate']['measured'], 0)
        self.assertNotIn('private_pdf', scan.closing_pass(Market(), KEYS, stamp('2026-12-16 15:35'), HOLIDAYS, {}))

    def test_delayed_cron_does_not_occupy_runner_or_publish_yesterday(self):
        job = Mock()
        job.state.return_value = {}
        def skipped(mode, clock):
            return skip_reason(mode, stamp('2026-12-16 '+clock), HOLIDAYS, job)
        for mode in ('intraday', 'close', 'delivery'):
            self.assertTrue(skipped(mode, '05:16'))
        self.assertTrue(skipped('intraday', '14:31'))
        self.assertTrue(skipped('close', '15:31'))
        self.assertTrue(skipped('delivery', '15:49'))
        for clock in ['08:49','09:12','09:21','14:25']:
            self.assertIsNone(skipped('intraday', clock))
        job.state.assert_not_called()
        self.assertIsNone(skipped('close','15:34'))
        self.assertIsNone(skipped('delivery','16:10'))
        job.state.return_value = {'report_files': ['upstox_intraday_2026-12-16.pdf']}
        self.assertTrue(skipped('close','15:42'))
        self.assertIsNone(skipped('delivery', '16:18'))
        self.assertTrue(skip_reason('intraday',stamp('2026-12-25 09:12'),HOLIDAYS,job))
        with self.assertRaises(ValueError):
            skip_reason('intraday',stamp('2027-01-04 09:12'),HOLIDAYS,job)

    def test_release_is_read_only_and_requires_both_reports_and_fresh_benchmark(self):
        job = Mock()
        reports = [f'upstox_{mode}_{DAY}.pdf' for mode in ('intraday','delivery')]
        job.state.return_value = dict(report_files=reports)
        now = stamp('2026-12-17 03:00')
        with patch('provider_verify.Client') as client, redirect_stdout(StringIO()):
            candles = client.return_value.candles
            candles.return_value = [(stamp('2026-12-16 00:00'),)]
            with self.assertRaisesRegex(FeedError,'benchmark'):
                release_check(job, now, HOLIDAYS)
            candles.return_value = [(stamp('2026-12-15 00:00'),)]
            with self.assertRaisesRegex(FeedError,'benchmark'):
                release_check(job, now, HOLIDAYS)
            prior = [(stamp('2026-12-15 00:00'),)]
            daily = [(stamp('2026-12-16 00:00'),)]
            full = [(stamp(f'2026-12-16 {m//60:02d}:{m%60:02d}'),) for m in range(555,930,5)]
            candles.side_effect = [prior, daily, full]
            release_check(job, now, HOLIDAYS)
            candles.side_effect = [prior, [], daily, full]
            release_check(job, now, HOLIDAYS)
            candles.side_effect = [prior, [], [], full]
            with self.assertRaisesRegex(FeedError, 'benchmark'):
                release_check(job, now, HOLIDAYS)
            candles.side_effect = [daily, full[:-1], [], full[-1:]]
            with self.assertRaisesRegex(FeedError, 'benchmark'):
                release_check(job, now, HOLIDAYS)
            candles.side_effect = [daily, [], full]
            release_check(job, now, HOLIDAYS)
            self.assertEqual(candles.call_args.args[-2:],(DAY,DAY))
            candles.side_effect = [daily, [], [], full]
            release_check(job, now, HOLIDAYS)
            self.assertEqual(len(candles.call_args.args), 3)
            reports.pop()
            with self.assertRaisesRegex(FeedError,'delivery'):
                release_check(job, now, HOLIDAYS)
        job.publish.assert_not_called()

    def test_delayed_archive_cannot_become_yesterdays_baseline(self):
        now = stamp('2026-12-16 09:20')
        previous = stamp('2026-12-15').date()
        class Lagged(Market):
            ready = False
            def candles(self, key, unit, interval, start=None, end=None):
                rows = super().candles(key, unit, interval, start, end)
                if end and not self.ready:
                    return [r for r in rows if r[0].date() < previous]
                return rows
        upstream = Lagged()
        client = scan.SessionHistory(upstream, previous)
        scan.warm_history(client, list(KEYS), KEYS, DAY, now, lambda: now-scan.intra.CANDLE)
        result = scan.intraday_pass(client, list(KEYS), KEYS, now, HOLIDAYS)
        self.assertEqual(result['status'], 'WAIT')
        self.assertIn('2026-12-15', result['metrics']['reason'])
        self.assertFalse(result['signals'])
        upstream.ready = True
        result = scan.intraday_pass(client, list(KEYS), KEYS, now, HOLIDAYS)
        self.assertEqual(result['status'], 'DO NOT BUY')
        self.assertEqual(result['metrics']['received'], 1)

    def test_missing_equity_history_has_bounded_retry(self):
        previous = stamp('2026-12-15').date()
        reader = Mock()
        reader.candles.return_value = []
        feed = scan.SessionHistory(reader, previous)
        for _ in range(8):
            self.assertEqual(scan.completed_history(feed, KEYS["RELIANCE"], DAY), [])
        self.assertEqual(reader.candles.call_count, 2)
