import os
from datetime import datetime
from unittest import TestCase
from unittest.mock import MagicMock, patch

from storage import SupabaseSnapshotStore
from time_utils import SESSION_POLICY
from v4_acceptance import balance, coverage, render
from v4_members import member_data


class AcceptanceTests(TestCase):
    def test_schedule_only_in_member_cards_not_counted_as_prediction(self):
        from v4_members import member_html
        now = datetime.fromisoformat("2030-09-01T10:00:00+08:00")
        event = dict(event_id="fixture-1", sport="football", league="英超",
                     kickoff="2030-09-01T18:00Z", home="Home", away="Away")
        item = dict(event=event, schedule_observed_at=now.isoformat(), projection=None)
        snap = dict(sport="football", date_key="2030-09-01",
                    date_policy=SESSION_POLICY, events=[item])
        feed = member_data([dict(sport="football", date_key=snap["date_key"],
                                 automatic_payload=snap)], now)
        game, = feed["games"]
        self.assertTrue(game["schedule_seen_pregame"])
        self.assertFalse(game["verified"])
        self.assertIsNone(game["score"])
        self.assertEqual(coverage(feed, datetime(2030,9,2).date())[2]["賽前模型"], 0)
        html = member_html(feed)
        self.assertIn("已收錄，等候模型", html)
        self.assertNotIn('src="demo.js"', html)
        self.assertNotIn('src="lab.js"', html)

    def test_capture_time_not_query_time(self):
        now = datetime.fromisoformat("2030-09-02T15:00:00+08:00")
        events = []
        for i, stamp in enumerate(("2030-09-01T17:00Z", "2030-09-01T19:00Z", None)):
            events.append(dict(event=dict(event_id=str(i), kickoff="2030-09-01T18:00Z",
                                          sport="football", league="英超"),
                               captured_at=stamp, capture_schema=3))
        snap = dict(sport="football", date_key="2030-09-01", date_policy=SESSION_POLICY, events=events)
        feed = member_data([dict(sport="football", date_key=snap["date_key"], automatic_payload=snap)], now)
        rows = coverage(feed, now.date())
        self.assertEqual(rows[0]["快照場數"], "無資料")
        self.assertEqual(rows[2]["快照場數"], "3")
        self.assertEqual(rows[2]["保存時已開賽且缺模型"], 1)
        self.assertEqual(rows[2]["賽前缺模型"], 1)

    @patch("v4_acceptance.balance")
    def test_reject_non_admin(self, check):
        st, store = MagicMock(), MagicMock(spec=SupabaseSnapshotStore)
        st.session_state = {"role": "member"}
        render(st, store)
        st.error.assert_called_once()
        store._request.assert_not_called()
        check.assert_not_called()

    @patch("v4_acceptance.balance")
    def test_admin_preview_only_get(self, check):
        st, store = MagicMock(), MagicMock(spec=SupabaseSnapshotStore)
        st.session_state = {"role": "admin"}
        st.date_input.side_effect = lambda label, value, **kwargs: value
        st.button.side_effect = [True, False, False]
        store._request.return_value = []
        store.TABLE = "fixtures"
        render(st, store)
        store._request.assert_called_once()
        self.assertEqual(store._request.call_args.args, ("GET", "/fixtures"))
        st.iframe.assert_called_once()
        check.assert_not_called()

    @patch.dict(os.environ, {"THE_ODDS_API_KEY": "fixture", "API_FOOTBALL_KEY": "fixture"})
    @patch("v4_acceptance.urlopen")
    @patch("v4_acceptance._odds")
    def test_balance_headers_only(self, odds, request):
        odds.return_value = (0, [])
        self.assertEqual(balance("odds"), "剩餘 0 點")
        odds.assert_called_once_with("fixture")
        response = request.return_value.__enter__.return_value
        response.headers = {"X-RateLimit-Requests-Remaining": "51"}
        self.assertEqual(balance("football"), "剩餘 51 次／日")
        self.assertTrue(request.call_args.args[0].full_url.endswith("/status"))
        response.read.assert_not_called()
        odds.side_effect = ValueError("not for display")
        self.assertEqual(balance("odds"), "無法確認餘額")
