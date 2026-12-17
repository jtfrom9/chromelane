<img src="assets/icon.svg" width="96" alt="">

# chromelane

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Open links in the right Chrome profile and window, chosen per terminal.

When a CLI opens a login page, Chrome shows it in whichever profile you used last. If that was your personal profile, your work passwords are not there. With chromelane you set the profile once in the terminal, and links opened from that terminal go there.

```powershell
$env:CHROME_PROFILE = "Work"
gh auth login          # opens in the Work profile, whatever Chrome window you used last
```

chromelane is a CLI and a [Claude Code](https://claude.com/code) plugin.

## Requirements

- Google Chrome (stable)
- Python 3.9 or later, standard library only
- Windows 11, or macOS (tested on macOS 26 with Chrome 158, except starting Chrome when it is not running; see [macOS verification](docs/mac-verification.md))

## Install

The CLI, with [pipx](https://pipx.pypa.io/):

```sh
pipx install git+https://github.com/jtfrom9/chromelane.git
```

The Claude Code plugin:

```sh
claude plugin marketplace add jtfrom9/chromelane
claude plugin install chromelane@chromelane
```

## Commands

```sh
chromelane profiles                     # profiles and accounts (* = last used)
chromelane windows                      # id, profile, window name, title
chromelane new zoo -p Work [URL]        # open a new window named zoo
chromelane open <URL> -p Work           # open in a profile
chromelane open <URL> -p Work -w zoo    # open in the window zoo, created if missing
chromelane open -p Work -w zoo          # focus zoo without opening a tab, created if missing
chromelane name <id> zoo                # name an existing window (macOS only)
chromelane install                      # catch links from other programs
chromelane uninstall                    # undo install
```

`profiles` and `windows` accept `--json`. `-p` takes a profile name, email address or directory name.

Instead of `-p` and `-w` you can set environment variables:

| Variable | Meaning |
|---|---|
| `CHROME_PROFILE` | Profile name, email address or directory name |
| `CHROME_WINDOW` | Window name, optional. Needs `CHROME_PROFILE` |

A window name is the one you set in Chrome with **More tools > Name window**. It is not the page title.

## Catch links from other programs

### Windows

1. Run `chromelane install`. It writes only to `HKEY_CURRENT_USER` and needs no administrator rights.
2. In **Settings > Apps > Default apps**, choose chromelane for HTTP and HTTPS. Windows requires you to do this step yourself.

Windows then starts `chromelane open <URL>` for each link, and it exits once the link is handed to Chrome. Nothing stays running. Links from programs without `CHROME_PROFILE` go to Chrome as before.

Windows stores the paths of Python, `chromelane.py` and the icon. If any of them moves, run `install` again. Do not run `install` from the Claude Code plugin's folder, because that path changes with each update.

To undo, choose another default browser first, then run `chromelane uninstall`.

### macOS

1. Run `chromelane install`. It writes one small script, `~/.local/share/chromelane/bin/open`.
2. Add the two lines it prints to the end of your shell settings, then open a new terminal. They put the script first on `PATH` and set `BROWSER` to it.

In a terminal with `CHROME_PROFILE`, the script sends http(s) links to `chromelane open`. Everything else goes to `/usr/bin/open` as before. Your default browser does not change.

The script contains the paths of Python and `chromelane.py`. If either moves, run `install` again. Do not run it from the Claude Code plugin's folder.

To undo, run `chromelane uninstall` and remove the two lines. Remove both: programs cannot open links while `BROWSER` names a missing file.

## Limitations

- These links are not redirected:
  - links from programs that start Chrome directly, or open URLs through `explorer.exe`, which drops the environment variables
  - URLs a CLI only prints. Clicking one opens it from the terminal app, which does not have your shell's variables
  - links from programs running on a remote machine over SSH
- On macOS, programs that use neither the `open` command nor `BROWSER` are not caught. That includes programs that run `/usr/bin/open` by its full path or call the system directly.
- On macOS, Chrome does not report which profile a window belongs to, so chromelane looks it up in Chrome's session files. Their format is undocumented and may change. Incognito windows are not recorded there and show `?`.
- On Windows, an existing window cannot be named from outside Chrome.
- On Windows, chromelane focuses the window before opening the URL. If Windows refuses, the page can open in another window of the same profile.

## Development

```sh
python3 -m unittest discover -s tests
```

## License

[MIT](LICENSE). Not affiliated with Google. Chrome is a trademark of Google LLC.
