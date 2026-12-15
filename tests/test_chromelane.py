"""Unit tests for chromelane. Run: python3 -m unittest discover -s tests"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import chromelane as cl  # noqa: E402

STATE = {
    "profile": {
        "last_used": "Profile 1",
        "info_cache": {
            "Default": {"name": "Work", "user_name": "me@work.example"},
            "Profile 1": {"name": "Home", "user_name": "me@home.example"},
            "Profile 5": {"name": "Guest", "user_name": ""},
        },
    }
}
PROFILES = cl.parse_profiles(STATE)
URL = "https://example.com/login?a=1&b=2"


def window(id, name, profile):
    return {"id": id, "name": name, "title": name or "Tab", "profile": profile}


class ProfileTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(
            PROFILES[1],
            {"dir": "Profile 1", "name": "Home", "email": "me@home.example", "last_used": True},
        )

    def test_resolve_by_name_email_or_dir(self):
        for key in ("Work", "me@work.example", "Default"):
            self.assertEqual(cl.resolve_profile(PROFILES, key)["dir"], "Default")

    def test_unknown_profile_is_an_error(self):
        with self.assertRaises(cl.Error):
            cl.resolve_profile(PROFILES, "nope")

    def test_ambiguous_profile_is_an_error(self):
        with self.assertRaises(cl.Error):
            cl.resolve_profile(PROFILES + [dict(PROFILES[0], dir="Profile 9")], "Work")


class WindowsParsingTests(unittest.TestCase):
    def test_app_id_maps_to_profile(self):
        self.assertEqual(cl.profile_from_app_id(PROFILES, "Chrome"), "Default")
        self.assertEqual(cl.profile_from_app_id(PROFILES, "Chrome.UserData.Profile1"), "Profile 1")
        self.assertIsNone(cl.profile_from_app_id(PROFILES, "Chrome._crx_abc"))
        self.assertIsNone(cl.profile_from_app_id(PROFILES, None))

    def test_name_from_title(self):
        self.assertEqual(cl.name_from_title("zoo"), "zoo")
        self.assertIsNone(cl.name_from_title("Gmail - Google Chrome"))


class MacParsingTests(unittest.TestCase):
    def test_profile_matches_by_email_then_name(self):
        self.assertEqual(cl.profile_from_mac(PROFILES, {"email": "me@home.example"}), "Profile 1")
        self.assertEqual(cl.profile_from_mac(PROFILES, {"name": "Guest", "email": None}), "Profile 5")

    def test_unknown_or_ambiguous_profile_is_none(self):
        twins = PROFILES + [dict(PROFILES[0], dir="Profile 9")]
        self.assertIsNone(cl.profile_from_mac(PROFILES, None))
        self.assertIsNone(cl.profile_from_mac(twins, {"name": "Work", "email": "me@work.example"}))


class RegistrationTests(unittest.TestCase):
    def test_values(self):
        values = cl.registry_values(r"C:\My Py\pythonw.exe", r"C:\My Dir\chromelane.py", r"C:\i.ico")
        self.assertIn(
            (cl.PROG_KEY + r"\shell\open\command", "",
             r'"C:\My Py\pythonw.exe" "C:\My Dir\chromelane.py" open "%1"'), values)
        self.assertIn((cl.PROG_KEY + r"\DefaultIcon", "", r"C:\i.ico,0"), values)
        self.assertIn((cl.CLIENT_KEY + r"\Capabilities", "ApplicationIcon", r"C:\i.ico,0"), values)
        for scheme in ("http", "https"):
            self.assertIn((cl.CLIENT_KEY + r"\Capabilities\URLAssociations", scheme, cl.PROG_ID), values)

    def test_icon_is_found(self):
        self.assertEqual(cl.icon_path().read_bytes()[:4], b"\0\0\1\0")

    def test_windowless_error_is_shown(self):
        with mock.patch.object(cl.sys, "stderr", None), mock.patch.object(cl, "message_box") as box, \
                mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(cl.main(["open", "file:///x"]), 1)
        box.assert_called_once()


class CommandTests(unittest.TestCase):
    def run_cli(self, *argv, windows=(), env=None):
        """Run main() against a fake backend; return (exit code, stdout, stderr)."""
        self.backend = mock.Mock()
        self.backend.windows.side_effect = lambda profiles: list(windows)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cl, "load_profiles", return_value=PROFILES), \
                mock.patch.object(cl, "get_backend", return_value=self.backend), \
                mock.patch.object(cl, "NEW_WINDOW_TIMEOUT", 0), \
                mock.patch.dict("os.environ", env or {}, clear=True), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cl.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_windows_json(self):
        wins = [window(1, "zoo", "Profile 1")]
        code, out, _ = self.run_cli("windows", "--json", windows=wins)
        self.assertEqual((code, json.loads(out)), (0, wins))

    def test_open_without_settings_is_plain_chrome(self):
        self.assertEqual(self.run_cli("open", URL)[0], 0)
        self.backend.launch.assert_called_once_with([URL])

    def test_open_uses_env_profile(self):
        self.run_cli("open", URL, env={"CHROME_PROFILE": "Work"})
        self.backend.launch.assert_called_once_with(["--profile-directory=Default", URL])

    def test_option_overrides_env(self):
        self.run_cli("open", URL, "-p", "Home", env={"CHROME_PROFILE": "Work"})
        self.backend.launch.assert_called_once_with(["--profile-directory=Profile 1", URL])

    def test_open_targets_window_of_the_right_profile(self):
        wins = [window(1, "zoo", "Default"), window(2, "zoo", "Profile 1")]
        env = {"CHROME_PROFILE": "Home", "CHROME_WINDOW": "zoo"}
        self.run_cli("open", URL, windows=wins, env=env)
        self.backend.open_in_window.assert_called_once_with(2, PROFILES[1], URL)
        self.backend.launch.assert_not_called()

    def test_open_creates_missing_window(self):
        env = {"CHROME_PROFILE": "Home", "CHROME_WINDOW": "zoo"}
        self.run_cli("open", URL, windows=[window(1, "zoo", "Default")], env=env)
        self.backend.launch.assert_called_once_with(
            ["--profile-directory=Profile 1", "--new-window", "--window-name=zoo", URL])

    def test_open_never_uses_window_of_unknown_profile(self):
        env = {"CHROME_PROFILE": "Home", "CHROME_WINDOW": "zoo"}
        code, _, err = self.run_cli("open", URL, windows=[window(1, "zoo", None)], env=env)
        self.assertEqual(code, 0)
        self.assertIn("zoo", err)
        self.backend.open_in_window.assert_not_called()
        self.backend.launch.assert_called_once_with(["--profile-directory=Profile 1", URL])

    def test_open_without_url_focuses_window(self):
        wins = [window(1, "zoo", "Default"), window(2, "zoo", "Profile 1")]
        self.assertEqual(self.run_cli("open", "-p", "Home", "-w", "zoo", windows=wins)[0], 0)
        self.backend.focus.assert_called_once_with(2)
        self.backend.open_in_window.assert_not_called()
        self.backend.launch.assert_not_called()

    def test_open_without_url_creates_missing_window(self):
        self.run_cli("open", "-p", "Home", "-w", "zoo")
        self.backend.launch.assert_called_once_with(
            ["--profile-directory=Profile 1", "--new-window", "--window-name=zoo"])

    def test_open_without_url_fails_when_window_profile_is_unknown(self):
        wins = [window(1, "zoo", None)]
        self.assertEqual(self.run_cli("open", "-p", "Home", "-w", "zoo", windows=wins)[0], 1)
        self.backend.focus.assert_not_called()
        self.backend.launch.assert_not_called()

    def test_open_needs_url_or_window(self):
        self.assertEqual(self.run_cli("open", "-p", "Home")[0], 1)
        self.backend.launch.assert_not_called()

    def test_window_without_profile_is_an_error(self):
        self.assertEqual(self.run_cli("open", URL, env={"CHROME_WINDOW": "zoo"})[0], 1)
        self.backend.launch.assert_not_called()

    def test_only_web_urls_reach_chrome(self):
        for bad in ("file:///etc/passwd", "javascript:alert(1)", "example.com"):
            self.assertEqual(self.run_cli("open", bad)[0], 1)
            self.backend.launch.assert_not_called()

    def test_new_refuses_duplicate_name(self):
        wins = [window(1, "zoo", "Profile 1")]
        self.assertEqual(self.run_cli("new", "zoo", "-p", "Home", windows=wins)[0], 1)
        self.backend.launch.assert_not_called()

    def test_new_reports_when_no_window_appears(self):
        code, _, err = self.run_cli("new", "zoo", "-p", "Home")
        self.backend.launch.assert_called_once_with(
            ["--profile-directory=Profile 1", "--new-window", "--window-name=zoo"])
        self.assertEqual(code, 1)
        self.assertIn("zoo", err)

    def test_uninstall_refuses_while_default_browser(self):
        with mock.patch.object(cl, "is_default_browser", return_value=True), \
                mock.patch.object(cl, "unregister_browser") as unregister, \
                mock.patch.object(cl.sys, "platform", "win32"):
            self.assertEqual(self.run_cli("uninstall")[0], 1)
        unregister.assert_not_called()

    def test_install_is_windows_only(self):
        with mock.patch.object(cl.sys, "platform", "darwin"), \
                mock.patch.object(cl, "register_browser") as register:
            self.assertEqual(self.run_cli("install")[0], 1)
        register.assert_not_called()

    def test_name_delegates_to_backend(self):
        self.assertEqual(self.run_cli("name", "42", "zoo")[0], 0)
        self.backend.name_window.assert_called_once_with("42", "zoo")


if __name__ == "__main__":
    unittest.main()
