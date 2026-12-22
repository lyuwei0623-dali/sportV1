import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from storage import LocalSnapshotStore, StorageError
from app_test_helpers import login_page
from membership import MemberError


class AppSmoke(unittest.TestCase):
    def test_v4_layout_is_the_native_login_not_a_demo(self):
        with patch.dict(os.environ,{"APP_ADMIN_PASSWORD":"test-admin-only"}), patch(
                "membership_ui.browser_device",return_value="a"*64):
            at=login_page()
            self.assertFalse(at.exception)
            content="".join(x.proto.body for x in at.get("html"))
            self.assertIn("掌握每一場",content)
            self.assertIn("開賽前的變化",content)
            self.assertIn("vd-brandbar",content)
            self.assertIn("data:image/webp;base64,",content)
            self.assertNotIn("一鍵填入",content)
            self.assertEqual(len(at.text_input),2)
            self.assertEqual(at.text_input[1].proto.type,1)

    def test_admin_member_and_secret_rotation(self):
        with tempfile.TemporaryDirectory() as root:
            store=LocalSnapshotStore(str(Path(root)/"db"))
            members=MagicMock()
            members.login.return_value={"id":"test-id","session":"b"*64}
            members.validate.return_value={"ok":True,"label":"測試會員","expires_at":"2099-01-01T00:00:00Z"}
            with patch.dict(os.environ,{"APP_ADMIN_PASSWORD":"test-admin-only","APP_MEMBER_PASSWORD":"test-member-only"}),patch("storage.create_store",return_value=(store,"測試資料庫")),patch("membership_ui.repository",return_value=members),patch("membership.MemberRepository",return_value=members),patch("membership_ui.browser_device",return_value="a"*64):
                at=login_page()
                self.assertEqual(len(at.exception),0)
                at.radio[0].set_value("管理員").run();at.text_input[0].set_value("test-admin-only");at.button[0].click().run()
                self.assertEqual(len(at.exception),0)
                self.assertEqual(at.session_state["role"],"admin")
                self.assertTrue(any(x.value == "快照工作台" for x in at.header))
                self.assertTrue(any("維大力體育管理中心" in x.proto.body for x in at.get("html")))
                self.assertTrue(any("data:image/webp;base64," in x.proto.body for x in at.get("html")))
                os.environ["APP_ADMIN_PASSWORD"]="rotated-test-admin"
                at.run()
                self.assertEqual(at.radio[0].label,"登入身分")
                at.radio[0].set_value("會員").run();at.text_input[0].set_value("VD-000000000001");at.text_input[1].set_value("test-member-only");at.button[0].click().run()
                self.assertEqual(len(at.exception),0)
                self.assertEqual(at.session_state["role"],"member")
                dashboard = at.get("bidi_component")[0].proto
                self.assertIn("每日台灣時間中午 12:00", dashboard.js_content)
                self.assertNotIn("歷史快照表格", dashboard.js_content)
                self.assertFalse(at.radio)
                self.assertFalse(any("建立並保存" in b.label for b in at.button))
                members.validate.return_value=None
                at.run()
                self.assertFalse(at.date_input)
                self.assertEqual(at.radio[0].label,"登入身分")

    def test_v4_login_roles_and_short_member_credentials(self):
        with tempfile.TemporaryDirectory() as root:
            store=LocalSnapshotStore(str(Path(root)/"db"))
            members=MagicMock()
            members.login.return_value={"id":"test-id","session":"b"*64}
            members.validate.return_value={"ok":True,"label":"測試會員","expires_at":"2099-01-01T00:00:00Z"}
            with patch.dict(os.environ,{"APP_ADMIN_PASSWORD":"test-admin-only"}), patch(
                "storage.create_store",return_value=(store,"test")
            ), patch("membership_ui.repository",return_value=members), patch(
                "membership.MemberRepository",return_value=members
            ), patch("membership_ui.browser_device",return_value="a"*64):
                at=login_page()
                self.assertEqual(at.subheader[0].value,"會員登入")
                at.radio[0].set_value("管理員").run()
                self.assertEqual(at.subheader[0].value,"管理員登入")
                self.assertEqual([f.label for f in at.text_input],["登入密碼"])
                at.text_input[0].set_value("unused-test-admin-entry").run()
                at.radio[0].set_value("會員").run()
                self.assertEqual(at.text_input[1].value,"")
                at.text_input[0].set_value("ABCD2345")
                at.text_input[1].set_value("Pa55Word")
                at.button[0].click().run()
                self.assertFalse(at.exception)
                members.login.assert_called_once_with("ABCD2345","Pa55Word","a"*64)
                self.assertEqual(at.session_state["role"],"member")
                with patch("v4_members.render_dashboard", return_value=MagicMock(logout=True)):
                    at.run()
                self.assertFalse(at.exception or at.query_params or at.text_input)
                members.logout.assert_called_once_with(members.login.return_value)
                for key in ("role", "member_session", "_browser_device", "member_info", "_show_login"):
                    self.assertNotIn(key, at.session_state)
                import json
                self.assertTrue(json.loads(at.get("bidi_component")[0].proto.json)["guest"])

    def test_missing_credentials_fail_closed(self):
        with patch.dict(os.environ,{"APP_ADMIN_PASSWORD":"","APP_MEMBER_PASSWORD":""}):
            at=login_page()
            self.assertEqual(len(at.exception),0)
            self.assertTrue(at.error)
            self.assertFalse(at.date_input)

    def test_storage_failure_keeps_admin_diagnostic_and_skips_providers(self):
        store = MagicMock()
        store.check_read_access.side_effect = StorageError("資料庫驗證失敗", code="STORAGE_AUTH")
        with patch.dict(os.environ,{"APP_ADMIN_PASSWORD":"test-admin-only","APP_MEMBER_PASSWORD":"test-member-only"}), patch("storage.create_store",return_value=(store,"Supabase 已設定（連線及寫入尚未驗證）")), patch("service.build_nba_snapshot") as builder:
            at=login_page()
            at.radio[0].set_value("管理員").run();at.text_input[0].set_value("test-admin-only");at.button[0].click().run()
            self.assertEqual(len(at.exception),0)
            self.assertTrue(any("STORAGE_AUTH" in c.value for c in at.caption))
            self.assertEqual(at.session_state["last_diagnostic"]["code"], "STORAGE_AUTH")
            self.assertTrue(at.get("download_button"))
            self.assertFalse(any("建立並保存" in b.label for b in at.button))
            builder.assert_not_called()
            store.get_automatic_snapshot.assert_not_called()

    def test_member_storage_failure_shows_safe_tracking_code(self):
        store = MagicMock()
        store.get_member_snapshot.side_effect = StorageError("資料庫網路失敗", code="STORAGE_NETWORK")
        members = MagicMock()
        members.login.return_value = {"id": "test-id", "session": "b"*64}
        members.validate.return_value = {"ok": True, "label": "測試會員", "expires_at": "2099-01-01T00:00:00Z"}
        with patch.dict(os.environ,{"APP_ADMIN_PASSWORD":"test-admin-only"}), patch("storage.create_store",return_value=(store,"test")), patch("membership_ui.repository",return_value=members), patch("membership.MemberRepository",return_value=members), patch("membership_ui.browser_device",return_value="a"*64):
            at=login_page()
            at.text_input[0].set_value("VD-000000000001");at.text_input[1].set_value("test-member-only");at.button[0].click().run()
            self.assertEqual(len(at.exception),0)
            self.assertTrue(any("STORAGE_NETWORK" in c.value for c in at.caption))
            self.assertFalse(at.get("download_button"))

    def test_membership_error_uses_safe_fallback_diagnostic(self):
        members = MagicMock()
        members.overview.side_effect = MemberError("會員資料庫尚未就緒")
        with patch.dict(os.environ, {"APP_ADMIN_PASSWORD": "test-admin-only"}), patch("storage.create_store", return_value=(MagicMock(), "test")), patch("membership.MemberRepository", return_value=members):
            at = login_page()
            at.radio[0].set_value("管理員").run()
            at.text_input[0].set_value("test-admin-only"); at.button[0].click().run()
            next(r for r in at.radio if r.label == "功能").set_value("會員管理").run()
            self.assertEqual(len(at.exception), 0)
            self.assertTrue(any("MEMBERSHIP_UNAVAILABLE" in c.value for c in at.caption))
            self.assertTrue(at.get("download_button"))

    def test_member_render_failure_does_not_expose_exception_text(self):
        store, members = MagicMock(), MagicMock()
        store.get_member_snapshot.side_effect = RuntimeError("sensitive-test-only-payload")
        members.login.return_value = {"id": "test-id", "session": "b"*64}
        members.validate.return_value = {"ok": True, "label": "測試會員", "expires_at": "2099-01-01T00:00:00Z"}
        with patch.dict(os.environ, {"APP_ADMIN_PASSWORD": "test-admin-only"}), patch("storage.create_store", return_value=(store, "test")), patch("membership_ui.repository", return_value=members), patch("membership.MemberRepository", return_value=members), patch("membership_ui.browser_device", return_value="a"*64):
            at = login_page()
            at.text_input[0].set_value("VD-000000000001")
            at.text_input[1].set_value("test-member-only"); at.button[0].click().run()
            self.assertEqual(len(at.exception), 0)
            self.assertTrue(any("追蹤碼" in e.value for e in at.error))
            self.assertFalse(any("sensitive-test-only-payload" in e.value for e in at.error))

