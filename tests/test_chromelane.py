"""Unit tests for chromelane. Run: python3 -m unittest discover -s tests"""

from __future__ import annotations

import contextlib
import io
import json
import struct
import subprocess
import sys
import tempfile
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


def session_file(*commands):
    """A Chrome session file holding (command id, payload) records."""
    return b"SNSS" + struct.pack("<i", 3) + b"".join(
        struct.pack("<HB", len(payload) + 1, command) + payload for command, payload in commands)


def window_type(window_id):
    return 9, struct.pack("<ii", window_id, 0)


class MacSessionTests(unittest.TestCase):
    def test_window_ids_are_read_from_window_records_only(self):
        data = session_file((6, struct.pack("<ii", 77, 0)), window_type(11), (0, b""), window_type(12))
        self.assertEqual(cl.session_window_ids(data), {11, 12})

    def test_truncated_or_foreign_data_is_tolerated(self):
        data = session_file(window_type(11), window_type(12))
        self.assertEqual(cl.session_window_ids(data[:-3]), {11})
        self.assertEqual(cl.session_window_ids(data + b"\0\0\0\0"), {11, 12})
        for bad in (b"", b"SNSS", b"nope" + data[4:]):
            self.assertEqual(cl.session_window_ids(bad), set())

    def write(self, root, profile, name, *ids):
        folder = Path(root, profile, "Sessions")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(session_file(*map(window_type, ids)))

    def test_windows_map_to_the_profile_that_recorded_them(self):
        with tempfile.TemporaryDirectory() as root:
            self.write(root, "Default", "Session_1", 11)
            self.write(root, "Default", "Session_2", 11, 12)
            self.write(root, "Profile 1", "Session_1", 21)
            self.write(root, "Profile 1", "Tabs_1", 31)
            self.assertEqual(cl.session_profiles(PROFILES, Path(root)),
                             {11: "Default", 12: "Default", 21: "Profile 1"})

    def test_id_recorded_by_two_profiles_is_unknown(self):
        with tempfile.TemporaryDirectory() as root:
            self.write(root, "Default", "Session_1", 11)
            self.write(root, "Profile 1", "Session_1", 11)
            self.assertIsNone(cl.session_profiles(PROFILES, Path(root)).get(11))

    def test_backend_fills_in_profiles_chrome_does_not_report(self):
        listed = [{"id": i, "name": None, "title": "Tab", "profile": {"name": None, "email": None}}
                  for i in ("11", "99")]
        listed.append({"id": "12", "name": None, "title": "Tab", "profile": {"email": "me@home.example"}})
        backend = cl.MacBackend()
        with mock.patch.object(backend, "_script", return_value=json.dumps(listed)), \
                mock.patch.object(cl, "session_profiles", return_value={11: "Default"}):
            self.assertEqual([w["profile"] for w in backend.windows(PROFILES)], ["Default", None, "Profile 1"])


@unittest.skipIf(sys.platform == "win32", "needs a POSIX shell")
class MacShimTests(unittest.TestCase):
    def run_shim(self, *argv, env=None):
        """Run the shim with stand-ins for Python and /usr/bin/open; return the command it ran."""
        with tempfile.TemporaryDirectory(prefix="with space ") as root:
            for name in ("python", "open"):
                Path(root, name).write_text(f'#!/bin/sh\necho {name}\nprintf "%s\\n" "$@"\n')
                Path(root, name).chmod(0o755)
            shim = Path(root, "shim")
            shim.write_text(cl.mac_shim(f"{root}/python", "/my dir/chromelane.py", f"{root}/open"))
            out = subprocess.run(["/bin/sh", str(shim), *argv], env=env or {}, check=True,
                                 capture_output=True, text=True).stdout
        return out.splitlines()

    def test_web_urls_go_to_chromelane_when_a_profile_is_set(self):
        for url in (URL, "http://localhost:8080/$(id)", "HTTPS://EXAMPLE.COM"):
            self.assertEqual(self.run_shim(url, env={"CHROME_PROFILE": "Work"}),
                             ["python", "/my dir/chromelane.py", "open", url])

    def test_everything_else_goes_to_the_real_open(self):
        work = {"CHROME_PROFILE": "Work"}
        for argv, env in (((URL,), {}), ((URL,), {"CHROME_PROFILE": ""}), (("a file.txt",), work),
                          (("file:///x",), work), (("-a", "Safari", URL), work), ((), work)):
            self.assertEqual(self.run_shim(*argv, env=env), ["open", *(argv or [""])])

    def test_install_and_uninstall(self):
        with tempfile.TemporaryDirectory() as root, \
                mock.patch.object(cl, "shim_path", return_value=Path(root, "chromelane", "bin", "open")), \
                mock.patch.object(cl.sys, "platform", "darwin"):
            for _ in range(2):  # installing again replaces the script
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(cl.main(["install"]), 0)
            shim = cl.shim_path()
            self.assertTrue(shim.stat().st_mode & 0o100)
            self.assertIn(f'export PATH="{shim.parent}:$PATH"', out.getvalue())
            self.assertIn(f'export BROWSER="{shim}"', out.getvalue())
            for _ in range(2):  # uninstalling twice is harmless
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cl.main(["uninstall"]), 0)
            self.assertFalse(shim.exists())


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
    def run_cli(self, *argv, windows=(), env=None, later=None, profile_timeout=0):
        """Run main() against a fake backend; return (exit code, stdout, stderr).

        The backend lists `windows` once, then `later` if given.
        """
        self.backend = mock.Mock()
        listings = iter([windows])
        self.backend.windows.side_effect = lambda profiles: list(
            next(listings, windows if later is None else later))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cl, "load_profiles", return_value=PROFILES), \
                mock.patch.object(cl, "get_backend", return_value=self.backend), \
                mock.patch.object(cl, "NEW_WINDOW_TIMEOUT", 0), \
                mock.patch.object(cl, "PROFILE_TIMEOUT", profile_timeout), \
                mock.patch.object(cl.time, "sleep"), \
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

    def test_open_waits_until_the_window_profile_is_known(self):
        code, _, err = self.run_cli("open", URL, "-p", "Home", "-w", "zoo", profile_timeout=60,
                                    windows=[window(1, "zoo", None)], later=[window(1, "zoo", "Profile 1")])
        self.assertEqual((code, err), (0, ""))
        self.backend.open_in_window.assert_called_once_with(1, PROFILES[1], URL)
        self.backend.launch.assert_not_called()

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

    def test_install_rejects_other_platforms(self):
        with mock.patch.object(cl.sys, "platform", "linux"), \
                mock.patch.object(cl, "register_browser") as register:
            for command in ("install", "uninstall"):
                self.assertEqual(self.run_cli(command)[0], 1)
        register.assert_not_called()

    def test_name_delegates_to_backend(self):
        self.assertEqual(self.run_cli("name", "42", "zoo")[0], 0)
        self.backend.name_window.assert_called_once_with("42", "zoo")


if __name__ == "__main__":
    unittest.main()
