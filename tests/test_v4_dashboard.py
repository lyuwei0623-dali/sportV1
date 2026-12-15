from unittest import TestCase
from unittest.mock import MagicMock
from v4_workspace import schedule_board


class Dashboard(TestCase):
    def test_saved_only_and_escaped_team_names(self):
        st = MagicMock()
        event = {"away":"<img src=x>", "home":"Arsenal","kickoff":"2099-01-01T01:00:00Z"}
        rows = [{"event":event}, {"event":event,"projection":{"home_win":.65},
                 "market":{"spread_line":0,"total_line":2.5}}]
        schedule_board(st, {"events":rows}, "歐洲足球")
        content = st.html.call_args.args[0]
        self.assertIn("已收錄<strong>2",content)
        self.assertIn("已有模型<strong>1",content)
        self.assertIn("待補模型",content)
        self.assertIn("已有雙盤",content)
        self.assertIn("阿森納",content)
        self.assertNotIn("<img",content)

    def test_no_snapshot_does_not_claim_zero_games(self):
        st = MagicMock()
        schedule_board(st,None,"NBA")
        self.assertIn("沒有快照不代表沒有比賽",st.html.call_args.args[0])
