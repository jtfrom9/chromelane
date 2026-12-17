#!/usr/bin/env python3
"""List, name and target Chrome profiles and windows from the terminal."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import struct
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

TITLE_SUFFIX = " - Google Chrome"
NEW_WINDOW_TIMEOUT = 10  # seconds
PROFILE_TIMEOUT = 5  # seconds


class Error(Exception):
    """A problem to report to the user without a traceback."""


# --- profiles ---------------------------------------------------------------

def parse_profiles(state):
    section = state["profile"]
    return [
        {
            "dir": directory,
            "name": info.get("name", ""),
            "email": info.get("user_name", ""),
            "last_used": directory == section.get("last_used"),
        }
        for directory, info in section["info_cache"].items()
    ]


def user_data_dir():
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"], "Google", "Chrome", "User Data")
    return Path.home() / "Library" / "Application Support" / "Google" / "Chrome"


def load_profiles():
    path = user_data_dir() / "Local State"
    try:
        return parse_profiles(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError) as e:
        raise Error(f"cannot read Chrome profiles from {path}: {e}")


def resolve_profile(profiles, key):
    found = [p for p in profiles if key in (p["name"], p["email"], p["dir"])]
    if len(found) == 1:
        return found[0]
    if found:
        dirs = ", ".join(p["dir"] for p in found)
        raise Error(f"profile '{key}' is ambiguous; use one of these directories: {dirs}")
    raise Error(f"no profile '{key}'; run 'chromelane profiles' to list them")


def profile_from_app_id(profiles, app_id):
    """Map a window's AppUserModelID to a profile directory, or None."""
    # shortcut: assumes the machine-wide stable install, extend if other channels are needed
    for p in profiles:
        suffix = "" if p["dir"] == "Default" else ".UserData." + re.sub(r"[^A-Za-z0-9]", "", p["dir"])
        if app_id == "Chrome" + suffix:
            return p["dir"]
    return None


def profile_from_mac(profiles, info):
    """Map AppleScript's window profile to a profile directory, or None if unsure."""
    for key in ("email", "name"):
        value = (info or {}).get(key)
        found = [p for p in profiles if value and p[key] == value]
        if len(found) == 1:
            return found[0]["dir"]
    return None


def session_window_ids(data):
    """Window ids recorded in one of Chrome's Session_* files."""
    # "SNSS", an int32 version, then records: uint16 size, uint8 command, payload of size - 1 bytes.
    ids = set()
    if data[:4] != b"SNSS":
        return ids
    pos = 8
    while pos + 3 <= len(data):
        size, command = struct.unpack_from("<HB", data, pos)
        end = pos + 2 + size
        if size == 0 or end > len(data):  # Chrome may still be writing the last record
            break
        if command == 9 and size >= 5:  # kCommandSetWindowType, written once per window
            ids.add(struct.unpack_from("<i", data, pos + 3)[0])
        pos = end
    return ids


def session_profiles(profiles, root):
    """Map window ids to the directory of the profile that recorded them, or None if several did."""
    owners = {}
    for p in profiles:
        for path in (root / p["dir"] / "Sessions").glob("Session_*"):
            try:
                ids = session_window_ids(path.read_bytes())
            except OSError:  # Chrome deletes old files at any time
                continue
            for window_id in ids:
                owners[window_id] = p["dir"] if owners.get(window_id, p["dir"]) == p["dir"] else None
    return owners


def name_from_title(title):
    """Chrome shows only the given name as the title of a named window."""
    return None if TITLE_SUFFIX in title else title


# --- Windows ----------------------------------------------------------------

class WindowsBackend:
    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ct, self.wt = ctypes, wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        for fn in ("SetForegroundWindow", "IsIconic", "IsWindowVisible"):
            getattr(self.user32, fn).argtypes = [wintypes.HWND]
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
        self.user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]

        class GUID(ctypes.Structure):
            _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16),
                        ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

        class PropertyKey(ctypes.Structure):
            _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]

        class PropVariant(ctypes.Structure):
            _fields_ = [("vt", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3),
                        ("ptr", ctypes.c_void_p), ("extra", ctypes.c_void_p)]

        self.PropVariant = PropVariant
        # IID_IPropertyStore and PKEY_AppUserModel_ID
        self.iid = GUID(0x886D8EEB, 0x8CF2, 0x4446,
                        (ctypes.c_ubyte * 8)(0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99))
        self.key = PropertyKey(GUID(0x9F4C2855, 0x9F79, 0x4B39,
                                    (ctypes.c_ubyte * 8)(0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3)), 5)
        self.get_store = ctypes.WinDLL("shell32").SHGetPropertyStoreForWindow
        self.get_store.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p]
        self.clear = ctypes.WinDLL("ole32").PropVariantClear
        self.clear.argtypes = [ctypes.c_void_p]
        ctypes.WinDLL("ole32").CoInitialize(None)

    def _text(self, fn, hwnd):
        buf = self.ct.create_unicode_buffer(1024)
        fn(hwnd, buf, len(buf))
        return buf.value

    def _app_id(self, hwnd):
        ct = self.ct
        store = ct.c_void_p()
        if self.get_store(hwnd, ct.byref(self.iid), ct.byref(store)) != 0:
            return None
        vtable = ct.cast(store, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
        value = self.PropVariant()
        # IPropertyStore vtable: 2 = Release, 5 = GetValue
        get_value = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, ct.c_void_p, ct.c_void_p)(vtable[5])
        release = ct.WINFUNCTYPE(ct.c_ulong, ct.c_void_p)(vtable[2])
        try:
            if get_value(store, ct.byref(self.key), ct.byref(value)) != 0 or value.vt != 31:  # VT_LPWSTR
                return None
            return ct.wstring_at(value.ptr)
        finally:
            self.clear(ct.byref(value))
            release(store)

    def windows(self, profiles):
        found = []

        def visit(hwnd, _):
            if (self.user32.IsWindowVisible(hwnd)
                    and self._text(self.user32.GetClassNameW, hwnd).startswith("Chrome_WidgetWin")):
                # Other Chromium apps and Chrome's own popups have no matching id.
                profile = profile_from_app_id(profiles, self._app_id(hwnd))
                if profile:
                    title = self._text(self.user32.GetWindowTextW, hwnd)
                    found.append({"id": hwnd, "name": name_from_title(title),
                                  "title": title, "profile": profile})
            return True

        callback = self.ct.WINFUNCTYPE(self.wt.BOOL, self.wt.HWND, self.wt.LPARAM)(visit)
        self.user32.EnumWindows(callback, 0)
        return found

    def launch(self, args):
        import winreg

        key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                exe = winreg.QueryValue(hive, key)
                break
            except OSError:
                continue
        else:
            raise Error("Google Chrome is not installed")
        subprocess.Popen([exe, *args], creationflags=subprocess.DETACHED_PROCESS)

    def _focus(self, hwnd):
        u = self.user32
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)  # SW_RESTORE
        if not u.SetForegroundWindow(hwnd) or u.GetForegroundWindow() != hwnd:
            # Windows blocks focus changes from background processes; borrow the
            # foreground thread's input state to be allowed.
            me = self.kernel32.GetCurrentThreadId()
            front = u.GetWindowThreadProcessId(u.GetForegroundWindow(), None)
            u.AttachThreadInput(me, front, True)
            u.SetForegroundWindow(hwnd)
            u.AttachThreadInput(me, front, False)
        for _ in range(20):
            if u.GetForegroundWindow() == hwnd:
                time.sleep(0.2)  # let Chrome record the window as last active
                return True
            time.sleep(0.05)
        return False

    def focus(self, window_id):
        if not self._focus(window_id):
            raise Error("Windows did not allow focusing the window")

    def open_in_window(self, window_id, profile, url):
        # Chrome has no option to pick a window: it uses the profile's last active one.
        if not self._focus(window_id):
            warn("could not focus the window; the page may open in another window of the same profile")
        self.launch(["--profile-directory=" + profile["dir"], url])

    def name_window(self, window_id, name):
        raise Error("Windows cannot name an existing Chrome window from outside. Use the Chrome menu: "
                    "More tools > Name window, or create one with 'chromelane new'.")


PROG_ID = "chromelane.url"
PROG_KEY = r"Software\Classes" + "\\" + PROG_ID
CLIENT_KEY = r"Software\Clients\StartMenuInternet\chromelane"
REGISTERED_APPS_KEY = r"Software\RegisteredApplications"


def icon_path():
    """The icon sits next to this file in a checkout, or under sys.prefix when pip-installed."""
    for base in (Path(__file__).resolve().parent / "assets", Path(sys.prefix) / "share" / "chromelane"):
        if (base / "chromelane.ico").exists():
            return base / "chromelane.ico"
    raise Error("chromelane.ico not found; reinstall chromelane")


def registry_values(python, script, icon):
    """(HKCU key, value name, data) triples that make chromelane selectable as a browser."""
    capabilities = CLIENT_KEY + r"\Capabilities"
    return [
        (PROG_KEY, "", "chromelane URL"),
        (PROG_KEY, "URL Protocol", ""),
        (PROG_KEY + r"\DefaultIcon", "", f"{icon},0"),
        (PROG_KEY + r"\Application", "ApplicationName", "chromelane"),
        (PROG_KEY + r"\Application", "ApplicationIcon", f"{icon},0"),
        (PROG_KEY + r"\shell\open\command", "", f'"{python}" "{script}" open "%1"'),
        (CLIENT_KEY, "", "chromelane"),
        (CLIENT_KEY + r"\DefaultIcon", "", f"{icon},0"),
        (capabilities, "ApplicationName", "chromelane"),
        (capabilities, "ApplicationIcon", f"{icon},0"),
        (capabilities, "ApplicationDescription", "Opens links in the Chrome profile chosen by the terminal"),
        (capabilities + r"\URLAssociations", "http", PROG_ID),
        (capabilities + r"\URLAssociations", "https", PROG_ID),
        (REGISTERED_APPS_KEY, "chromelane", capabilities),
    ]


def notify_association_change():
    import ctypes
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED


def register_browser():
    import winreg

    # pythonw runs without flashing a console window on every link.
    python = Path(sys.executable).with_name("pythonw.exe")
    if not python.exists():
        raise Error(f"{python} not found")
    for key, name, data in registry_values(python, Path(__file__).resolve(), icon_path()):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, data)
    notify_association_change()


def unregister_browser():
    import winreg

    def delete_tree(key):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                children = [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
        except FileNotFoundError:
            return
        for child in children:
            delete_tree(key + "\\" + child)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)

    delete_tree(PROG_KEY)
    delete_tree(CLIENT_KEY)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTERED_APPS_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, "chromelane")
    except FileNotFoundError:
        pass
    notify_association_change()


def is_default_browser():
    import ctypes
    from ctypes import wintypes

    for scheme in ("http", "https"):
        buf = ctypes.create_unicode_buffer(260)
        size = wintypes.DWORD(len(buf))
        # ASSOCSTR_PROGID
        ctypes.windll.shlwapi.AssocQueryStringW(0, 20, scheme, None, buf, ctypes.byref(size))
        if buf.value == PROG_ID:
            return True
    return False


def message_box(message):
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, str(message), "chromelane", 0x10)  # MB_ICONERROR


# --- macOS ------------------------------------------------------------------

class MacBackend:
    LIST = """
function run() {
  const app = Application("Google Chrome");
  if (!app.running()) return "[]";
  const get = f => { try { return f(); } catch (e) { return null; } };
  return JSON.stringify(app.windows().map(w => ({
    id: w.id(), name: get(() => w.givenName()) || null, title: w.name(),
    profile: {name: get(() => w.profile().name()), email: get(() => w.profile().email())},
  })));
}"""
    OPEN = """
function run([id, url]) {
  const app = Application("Google Chrome");
  const w = app.windows.byId(id);
  w.tabs.push(app.Tab({url: url}));
  w.activeTabIndex = w.tabs.length;
}"""
    FOCUS = """
function run([id]) {
  const app = Application("Google Chrome");
  const w = app.windows.byId(id);
  w.minimized = false;
  w.index = 1;
  app.activate();
}"""
    NAME = """
function run([id, name]) {
  Application("Google Chrome").windows.byId(id).givenName = name;
}"""

    def _script(self, source, *args):
        result = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", source, *args],
                                capture_output=True, text=True, encoding="utf-8")
        if result.returncode != 0:
            raise Error("Chrome automation failed (check System Settings > Privacy & Security > "
                        "Automation): " + result.stderr.strip())
        return result.stdout

    def windows(self, profiles):
        found = json.loads(self._script(self.LIST))
        # Chrome 159 does not report a window's profile yet, so look the id up in the session files.
        recorded = session_profiles(profiles, user_data_dir()) if found else {}
        for w in found:
            w["profile"] = profile_from_mac(profiles, w["profile"]) or recorded.get(int(w["id"]))
        return found

    def launch(self, args):
        # Absolute path: an 'open' shim on PATH may be what called us.
        if subprocess.run(["/usr/bin/open", "-na", "Google Chrome", "--args", *args]).returncode != 0:
            raise Error("could not start Google Chrome")

    def open_in_window(self, window_id, profile, url):
        self._script(self.OPEN, str(window_id), url)
        self.focus(window_id)

    def focus(self, window_id):
        self._script(self.FOCUS, str(window_id))

    def name_window(self, window_id, name):
        self._script(self.NAME, window_id, name)


def shim_path():
    return Path.home() / ".local" / "share" / "chromelane" / "bin" / "open"


def mac_shim(python, script, real_open="/usr/bin/open"):
    """A stand-in for 'open' that sends web links to chromelane when the terminal chose a profile."""
    python, script, real_open = (shlex.quote(str(x)) for x in (python, script, real_open))
    return f"""#!/bin/sh
# Written by 'chromelane install'. Remove with 'chromelane uninstall'.
if [ -n "$CHROME_PROFILE" ] && [ $# -eq 1 ]; then
  case $1 in
    [Hh][Tt][Tt][Pp]://*|[Hh][Tt][Tt][Pp][Ss]://*) exec {python} {script} open "$1" ;;
  esac
fi
exec {real_open} "$@"
"""


def install_shim():
    path = shim_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(mac_shim(sys.executable, Path(__file__).resolve()), encoding="utf-8")
        path.chmod(0o755)
    except OSError as e:
        raise Error(f"cannot write {path}: {e}")


def uninstall_shim():
    try:
        shim_path().unlink()
    except FileNotFoundError:
        pass
    except OSError as e:
        raise Error(f"cannot remove {shim_path()}: {e}")


# --- commands ---------------------------------------------------------------

def get_backend():
    if sys.platform == "win32":
        return WindowsBackend()
    if sys.platform == "darwin":
        return MacBackend()
    raise Error(f"unsupported platform: {sys.platform}")


def warn(message):
    print(f"chromelane: {message}", file=sys.stderr)


def check_url(url):
    if urlsplit(url).scheme not in ("http", "https"):
        raise Error(f"not an http(s) URL: {url}")


def windows_named(backend, profiles, profile, name):
    """Return (windows of this profile, windows whose profile is unknown) with this name."""
    same = [w for w in backend.windows(profiles) if w["name"] == name]
    return ([w for w in same if w["profile"] == profile["dir"]],
            [w for w in same if w["profile"] is None])


def new_window_args(profile, name):
    return ["--profile-directory=" + profile["dir"], "--new-window", "--window-name=" + name]


def cmd_profiles(args):
    profiles = load_profiles()
    if args.json:
        print(json.dumps(profiles))
        return
    for p in profiles:
        print("*" if p["last_used"] else " ", p["name"], p["email"] or "-", p["dir"], sep="\t")


def cmd_windows(args):
    profiles = load_profiles()
    windows = get_backend().windows(profiles)
    if args.json:
        print(json.dumps(windows))
        return
    names = {p["dir"]: p["name"] for p in profiles}
    for w in windows:
        print(w["id"], names.get(w["profile"], "?"), w["name"] or "-", w["title"], sep="\t")


def cmd_new(args):
    if not args.profile:
        raise Error("choose a profile with -p or CHROME_PROFILE")
    if args.url:
        check_url(args.url)
    profiles = load_profiles()
    profile = resolve_profile(profiles, args.profile)
    backend = get_backend()
    if windows_named(backend, profiles, profile, args.name)[0]:
        raise Error(f"window '{args.name}' already exists in profile '{profile['name']}'")
    backend.launch(new_window_args(profile, args.name) + ([args.url] if args.url else []))
    deadline = time.monotonic() + NEW_WINDOW_TIMEOUT
    while not windows_named(backend, profiles, profile, args.name)[0]:
        if time.monotonic() >= deadline:
            raise Error(f"Chrome was started but window '{args.name}' did not appear")
        time.sleep(0.3)


def cmd_open(args):
    if args.url:
        check_url(args.url)
    elif not args.window:
        raise Error("give a URL, or a window to focus with -w or CHROME_WINDOW")
    if not args.profile:
        if args.window:
            raise Error("CHROME_WINDOW / -w also needs CHROME_PROFILE / -p")
        get_backend().launch([args.url])
        return
    profiles = load_profiles()
    profile = resolve_profile(profiles, args.profile)
    backend = get_backend()
    if args.window:
        # On macOS Chrome records a new window's profile only after a few seconds.
        deadline = time.monotonic() + PROFILE_TIMEOUT
        while True:
            mine, unknown = windows_named(backend, profiles, profile, args.window)
            if mine or not unknown or time.monotonic() >= deadline:
                break
            time.sleep(0.3)
        if mine:
            if args.url:
                backend.open_in_window(mine[0]["id"], profile, args.url)
            else:
                backend.focus(mine[0]["id"])
            return
        if not unknown:
            backend.launch(new_window_args(profile, args.window) + ([args.url] if args.url else []))
            return
        if not args.url:
            raise Error(f"cannot tell which profile window '{args.window}' belongs to")
        warn(f"cannot tell which profile window '{args.window}' belongs to; opening by profile only")
    backend.launch(["--profile-directory=" + profile["dir"], args.url])


def cmd_name(args):
    get_backend().name_window(args.id, args.name)


def require_install_support():
    if sys.platform not in ("win32", "darwin"):
        raise Error(f"unsupported platform: {sys.platform}")


def cmd_install(args):
    require_install_support()
    if sys.platform == "darwin":
        install_shim()
        print("Installed. Now add these lines at the end of ~/.zshrc (zsh) or ~/.bash_profile (bash),\n"
              "then open a new terminal:\n\n"
              f'export PATH="{shim_path().parent}:$PATH"\n'
              f'export BROWSER="{shim_path()}"\n\n'
              "Run 'install' again if you move chromelane or Python.")
        return
    register_browser()
    print("Registered. Now choose chromelane for HTTP and HTTPS in\n"
          "Settings > Apps > Default apps. Run 'install' again if you move chromelane or Python.")


def cmd_uninstall(args):
    require_install_support()
    if sys.platform == "darwin":
        uninstall_shim()
        print("Uninstalled. Also remove the PATH and BROWSER lines that 'install' told you to add\n"
              "to your shell settings: programs cannot open links while BROWSER names a missing file.")
        return
    if is_default_browser():
        raise Error("chromelane is still the default browser, so removing it would break links. "
                    "Choose another browser for HTTP and HTTPS in Settings > Apps > Default apps first.")
    unregister_browser()
    print("Unregistered.")


def nonempty(value):
    if not value.strip():
        raise argparse.ArgumentTypeError("must not be empty")
    return value


def build_parser():
    parser = argparse.ArgumentParser(prog="chromelane", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    env_profile = os.environ.get("CHROME_PROFILE")

    p = sub.add_parser("profiles", help="list profiles and their accounts (* = last used)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_profiles)

    p = sub.add_parser("windows", help="list open windows: id, profile, name, title")
    p.add_argument("--json", action="store_true")
    p.set_defaults(run=cmd_windows)

    p = sub.add_parser("new", help="open a new named window")
    p.add_argument("name", type=nonempty)
    p.add_argument("url", nargs="?")
    p.add_argument("-p", "--profile", default=env_profile, help="name, email or directory (default: $CHROME_PROFILE)")
    p.set_defaults(run=cmd_new)

    p = sub.add_parser("name", help="name an existing window (macOS only)")
    p.add_argument("id")
    p.add_argument("name", type=nonempty)
    p.set_defaults(run=cmd_name)

    p = sub.add_parser("open", help="open a URL in the chosen profile and window, or just focus the window")
    p.add_argument("url", nargs="?", help="omit to focus the window without opening a tab")
    p.add_argument("-p", "--profile", default=env_profile, help="name, email or directory (default: $CHROME_PROFILE)")
    p.add_argument("-w", "--window", default=os.environ.get("CHROME_WINDOW"),
                   help="window name, created if missing (default: $CHROME_WINDOW)")
    p.set_defaults(run=cmd_open)

    p = sub.add_parser("install", help="send other programs' links through 'open'")
    p.set_defaults(run=cmd_install)

    p = sub.add_parser("uninstall", help="undo 'install'")
    p.set_defaults(run=cmd_uninstall)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        args.run(args)
    except Error as e:
        if sys.stderr is None:  # started by Windows through pythonw
            message_box(e)
        else:
            warn(e)
        return 1
    return 0


def entry():
    for stream in (sys.stdout, sys.stderr):
        if stream:
            stream.reconfigure(encoding="utf-8")
    sys.exit(main())


if __name__ == "__main__":
    entry()
