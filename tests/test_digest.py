import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock

from digest import capture, reconcile, feed_for, windows, publish, configuration, encoded, capture_health, health_report

REPO = 'example-org/project-board'
CONFIG = {
    'repository': REPO, 'timezone': 'America/Denver', 'reader_times': ['09:00', '15:00'],
    'publisher_lead_minutes': 23, 'overlap_minutes': 60,
    'labels': {'area:engineering': 'Engineering'}, 'default_area': 'General',
    'max_feed_bytes': 16000, 'state_branch': 'digest-state'
}
T0 = '2026-11-18T15:00:00+00:00'
T1 = '2026-11-18T21:38:00+00:00'


def issue(**kw):
    return {'id': 101, 'number': 1, 'title': 'Synthetic issue', 'body': 'Fictional text',
            'state': 'open', 'labels': [{'name': 'area:engineering'}],
            'assignees': [{'login': 'example-reviewer'}], 'updated_at': T0,
            'html_url': f'https://github.com/{REPO}/issues/1', **kw}


def mock_read(issues, comments=None, reviews=None, inline=None):
    def reader(repo, endpoint):
        if endpoint == 'issues?state=all':
            return issues
        if endpoint.startswith('issues/comments'):
            return comments or []
        if endpoint.startswith('pulls/') and endpoint.endswith('/reviews'):
            return reviews or []
        if endpoint.startswith('pulls/') and endpoint.endswith('/comments'):
            return inline or []
        raise AssertionError(endpoint)
    return reader


class PublisherTests(unittest.TestCase):
    def test_baseline_quiet_repeat_and_assignment_regression(self):
        first = capture(REPO, CONFIG, mock_read([issue()]))
        seed = reconcile({}, first, T0)
        self.assertEqual(seed['sequence'], 0)
        again = reconcile(seed, capture(REPO, CONFIG, mock_read([issue()])), T1)
        self.assertEqual(again['updates'], [])
        changed = capture(REPO, CONFIG, mock_read([issue(assignees=[{'login': 'example-new-reviewer'}])]))
        result = reconcile(again, changed, T1)
        self.assertEqual(result['updates'][0]['key'], 'issue:101')
        self.assertNotIn('Fictional text', json.dumps(result))

    def test_comment_edit_and_closure(self):
        original = issue()
        c = {'id': 201, 'body': 'Synthetic text', 'issue_url': 'https://api.github.com/issues/1',
             'html_url': f'https://github.com/{REPO}/issues/1#issuecomment-201', 'updated_at': T1}
        seed = reconcile({}, capture(REPO, CONFIG, mock_read([original])), T0)
        state = reconcile(seed, capture(REPO, CONFIG, mock_read([original], [c])), T1)
        self.assertEqual(state['updates'][0]['change'], 'new')
        c['body'] = 'Edited synthetic text'
        original['state'] = 'closed'
        new = reconcile(state, capture(REPO, CONFIG, mock_read([original], [c])), T1)
        self.assertEqual({x['key'] for x in new['updates'][1:]}, {'issue:101', 'comment:201'})
        self.assertNotIn('Edited synthetic text', json.dumps(new))

    def test_pr_head_and_review_revision(self):
        row = issue(pull_request={})
        pr = {'head': {'sha': 'abc123'}, 'merged_at': None, 'draft': False, 'base': {'ref': 'main'}}
        rev = {'id': 88, 'state': 'APPROVED', 'body': 'Synthetic approval', 'commit_id': 'abc123',
               'submitted_at': T1, 'html_url': f'https://github.com/{REPO}/pull/1#pullrequestreview-88'}
        current = capture(REPO, CONFIG, mock_read([row], reviews=[rev]), lambda *_: pr)
        seed = reconcile({}, capture(REPO, CONFIG, mock_read([row]), lambda *_: pr), T0)
        result = reconcile(seed, current, T1)
        self.assertEqual(result['updates'][0]['reviewed_sha'], 'abc123')
        self.assertEqual(result['updates'][0]['review_state'], 'APPROVED')

    def test_window_local_time_dst_and_lead(self):
        state = {'checked_at': '2026-03-08T14:38:00+00:00', 'coverage_started_at': '2026-03-07T00:00:00+00:00'}
        before, morning = windows(state, [], None, CONFIG)
        self.assertEqual(before['slot'], '2026-03-07T22:00:00+00:00')
        self.assertEqual(morning['slot'], '2026-03-08T15:00:00+00:00')
        self.assertTrue(morning['fresh'])
        state['checked_at'] = '2026-03-08T14:36:59+00:00'
        self.assertFalse(windows(state, [], None, CONFIG)[1]['fresh'])

    def test_overlap_and_partial(self):
        state = {'checked_at': T1, 'coverage_started_at': '2026-11-18T16:00:00+00:00'}
        entries = [{'sequence': 8, 'observed_at': '2026-11-18T20:00:00+00:00'},
                   {'sequence': 9, 'observed_at': '2026-11-18T21:00:00+00:00'}]
        result = windows(state, entries, '2026-11-18T19:00:00+00:00', CONFIG)
        self.assertEqual(result[0]['limits'], ['baseline', 'retention'])
        self.assertEqual(result[1]['first_sequence'], 8)
        self.assertEqual(result[1]['last_sequence'], 9)

    def test_budget_and_explicit_gap(self):
        state = {'checked_at': T1, 'coverage_started_at': T0, 'sequence': 100,
                 'dropped_through_at': None, 'updates': [
                     {'sequence': n, 'observed_at': T1, 'title': 'Fictional event '+ ('é' * 160)}
                     for n in range(1, 101)]}
        feed = feed_for(REPO, state, CONFIG)
        self.assertLessEqual(len(encoded(feed)), 16000)
        self.assertGreater(feed['oldest_sequence'], 1)
        self.assertIn('retention', feed['windows'][1]['limits'])

    def test_failed_api_keeps_state_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            (d / 'cursor.json').write_text('{}')
            (d / 'inbox.json').write_text('{}')
            def broken(*_):
                raise RuntimeError('synthetic API failure')
            with self.assertRaises(RuntimeError):
                publish(REPO, d, CONFIG, broken)
            self.assertEqual((d / 'cursor.json').read_text(), '{}')
            self.assertEqual((d / 'inbox.json').read_text(), '{}')

    def test_fictional_fixture(self):
        fixture = json.loads((Path(__file__).resolve().parents[1] / 'fixtures/example-issues.json').read_text())
        result = capture(REPO, CONFIG, mock_read(fixture['issues'], fixture['comments']))
        self.assertEqual(len(result), 2)
        self.assertNotIn('Fictional comment', json.dumps(result))

    def test_missing_conflicting_and_unregistered_areas(self):
        missing = issue(labels=[])
        unknown = issue(labels=[{'name':'area:new'}])
        conflicting = issue(labels=[{'name':'area:engineering'}, {'name':'area:design'}])
        cfg = {**CONFIG, 'labels': {'area:engineering':'Engineering','area:design':'Design'}}
        self.assertIn('missing_area', capture(REPO, cfg, mock_read([missing]))['issue:101']['area_warnings'])
        warnings = capture(REPO, cfg, mock_read([unknown]))['issue:101']['area_warnings']
        self.assertIn('unregistered_area', warnings)
        self.assertIn('conflicting_areas', capture(REPO, cfg, mock_read([conflicting]))['issue:101']['area_warnings'])
        registered = {**cfg, 'labels': {**cfg['labels'], 'area:new': 'New'}}
        self.assertNotIn('area_warnings', capture(REPO, registered, mock_read([unknown]))['issue:101'])

    def test_repository_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                publish('other-org/project', Path(temp), CONFIG)



class CaptureHealthTests(unittest.TestCase):
    def test_initial_snapshot_has_no_artificial_lag(self):
        seed = reconcile({}, {'issue:1': {'key': 'issue:1', 'fingerprint': 'a'}}, T0)
        self.assertEqual(seed['capture_health'], {'samples': [], 'silent': []})
        self.assertEqual(health_report(seed, [])['status'], 'insufficient_data')

    def test_new_change_records_late_capture(self):
        before = {'checked_at': '2026-11-18T15:00:00Z'}
        row = {'source_time': '2026-11-18T15:01:00Z'}
        result = capture_health(before, [(row, 'new')], '2026-11-18T15:20:00Z')
        self.assertEqual(result['samples'][0]['late'], 1)
        state = {'capture_health': result, 'records': {}}
        self.assertEqual(health_report(state, [])['findings'][0]['code'], 'capture_lag')

    def test_updated_record_with_old_timestamp_not_a_false_alarm(self):
        before = {'checked_at': '2026-11-18T15:00:00Z'}
        row = {'source_time': '2026-11-18T14:00:00Z'}
        self.assertEqual(capture_health(before, [(row, 'updated')], T1)['samples'], [])
        self.assertEqual(capture_health(before, [(row, 'new')], T1)['samples'][0]['late'], 1)

    def test_quiet_gap_is_not_publisher_silence(self):
        prior = {'checked_at': '2026-11-18T15:00:00Z'}
        later = '2026-11-20T17:00:00Z'
        self.assertEqual(capture_health(prior, [], later)['silent'], [])
        active = {'source_time': '2026-11-20T16:59:00Z'}
        self.assertEqual(capture_health(prior, [(active, 'new')], later)['silent'], [later])

    def test_history_expires_after_seven_days(self):
        previous = {'checked_at': '2026-11-25T15:00:00Z',
                    'capture_health': {'samples': [{'observed_at': T0, 'count': 1, 'late': 1}],
                                       'silent': [T0]}}
        result = capture_health(previous, [], '2026-12-04T15:00:00Z')
        self.assertEqual(result, {'samples': [], 'silent': []})

    def test_health_respects_schema_and_retention(self):
        seed = reconcile({}, {}, T0)
        for schema in (2, 3):
            cfg = {**CONFIG, 'feed_schema': schema}
            feed = feed_for(REPO, seed, cfg)
            self.assertEqual(feed['schema'], schema)
            self.assertIn('health', feed)
            self.assertLessEqual(len(encoded(feed)), cfg['max_feed_bytes'])
        sample = {'capture_health': {'samples': [], 'silent': []}, 'records': {}}
        health = health_report(sample, [{'limits': ['retention']}])
        self.assertEqual(health['findings'][0]['code'], 'retention')


if __name__ == '__main__':
    unittest.main()