# macOS verification

Use this checklist to test the macOS code (`MacBackend` in `chromelane.py`).

## Results

| Date | macOS | Chrome | Result |
|---|---|---|---|
| 2026-12-17 | 26.6.1 | 158.0.8127.109 | Steps 1 to 7 pass. Step 8 not run |

## Assumptions

| Assumption | Basis | Step |
|---|---|---|
| `~/Library/Application Support/Google/Chrome/Local State` has the same format as on Windows | General knowledge | 1 |
| A window's `given name` can be read and written | [`scripting.sdef`](https://raw.githubusercontent.com/chromium/chromium/main/chrome/browser/ui/cocoa/applescript/scripting.sdef) on Chromium main | 2, 4 |
| A window's `profile` gives `name` and `email` | Same file. **False in Chrome 158 and 159**, so session files are used instead | 2 |
| `<profile>/Sessions/Session_*` records the ids of the windows of that profile | Confirmed on Chrome 158, about 3 seconds after a window opens | 2 |
| `open -na "Google Chrome" --args ...` hands over to the running Chrome | General knowledge | 3 |
| `--window-name` works | Confirmed on Windows | 3 |
| JXA `tabs.push(app.Tab({url}))` adds a tab to the given window | General knowledge | 5 |

## Steps

You need at least two profiles, each with an open window. Replace `<A>` and `<B>` with their names.

```sh
git clone https://github.com/jtfrom9/chromelane.git && cd chromelane
python3 --version                               # 3.9 or later
python3 -m unittest discover -s tests           # OK
alias cl='python3 chromelane.py'
```

macOS asks once whether the terminal may control Chrome. If you declined, allow it in System Settings > Privacy & Security > Automation.

1. **List profiles:** `cl profiles`
   - Names and accounts match Chrome's profile menu.
2. **List windows:** `cl windows`
   - Every window is listed, with the correct profile name in column 2.
   - If column 2 shows `?`, see [below](#if-the-profile-shows-).
3. **Create a named window:** `cl new cl-test -p <A> https://example.com; echo $?`
   - A window opens in `<A>` and the command prints `0`. Column 3 of `cl windows` shows `cl-test`.
   - Running it again fails with "already exists" and `1`.
4. **Name an existing window:** pick the id of an unnamed window from `cl windows`, then `cl name <id> cl-named`
   - `cl windows` shows `cl-named`.
5. **Open in a named window:** bring a `<B>` window to the front, then `cl open https://example.org -p <A> -w cl-test`
   - `cl-test` gets a new, selected tab and comes to the front. Try it with `cl-test` minimized too.
   - Bring `<B>` to the front again and run `cl open -p <A> -w cl-test`. `cl-test` comes to the front with no new tab. Try it minimized too.
6. **Same name in two profiles:** run `cl new cl-test -p <B>`, then repeat step 5
   - The page always opens in the `cl-test` window of `<A>`.
7. **Environment variables:** `CHROME_PROFILE=<A> CHROME_WINDOW=cl-env python3 chromelane.py open https://example.com`
   - A window named `cl-env` opens in `<A>`.
8. **Chrome not running:** quit Chrome first
   - `cl windows` prints nothing and does not start Chrome.
   - `cl open https://example.com -p <A>` starts Chrome in `<A>`.

### If the profile shows `?`

chromelane first asks Chrome for the window's `profile`, then looks for the window id in each profile's `Sessions/Session_*` files. `?` is expected for:

- an incognito window, which Chrome does not record
- a window opened in the last few seconds. `open` waits up to 5 seconds for it

If other windows show `?`, the format of the session files may have changed. See `session_window_ids` in `chromelane.py`.

chromelane never targets a window whose profile is unknown, because it could belong to the wrong account. With a URL, `open` prints a warning and chooses by profile only. Without a URL, it fails.

## What to record

- macOS and Chrome versions
- Each failed step, with the command and the full error

The output of `profiles` and `windows` contains email addresses and page titles. This repository is public, so remove them before posting.

Add a row to [Results](#results). When step 8 passes, remove the exception in the README requirements.

## Links from other programs

The Windows approach is not expected to work, because macOS passes the default browser only the URL, not the terminal's environment variables. `chromelane install` writes a script that serves both as `open` on `PATH` and as `BROWSER`.

Checked on 2026-12-17 with `CHROME_PROFILE` and `CHROME_WINDOW` set:

| Caller | `PATH` only | `BROWSER` only |
|---|---|---|
| `open <URL>` | Caught | - |
| `gh` 2.106.0 | Caught | Caught |
| Node `open` package (used by `firebase`) | Caught | Not checked |
| Python `webbrowser` 3.9 and 3.14 | Not caught: it uses AppleScript | Caught |

Codex CLI contains the Rust `webbrowser` crate's macOS code, so it is probably not caught. This has not been tested.
