# chromelane

ターミナルから Chrome のプロファイル（アカウント）とウィンドウを一覧し、指定した場所で URL を開く CLI と Claude Code プラグイン。

URL を普通に開くと、最後に使った Chrome に表示される。chromelane は、ターミナルごとに開き先を決められるようにする。

## 動作要件

- Google Chrome（stable）
- Python 3.9 以上（標準ライブラリのみ）
- Windows 11（動作確認済み）/ macOS（実装済み・**未確認**。[確認手順](docs/mac-verification.md)）

## インストール

CLI:

```sh
pipx install git+https://github.com/jtfrom9/chromelane.git
```

Claude Code プラグイン:

```sh
claude plugin marketplace add jtfrom9/chromelane
claude plugin install chromelane@chromelane
```

## 使い方

```sh
chromelane profiles                     # プロファイルとアカウント（* は最後に使ったもの）
chromelane windows                      # ID、プロファイル、ウィンドウ名、タイトル
chromelane new zoo -p Work [URL]        # 名前付きウィンドウを開く
chromelane open <URL> -p Work -w zoo    # zoo に開く。なければ作る
chromelane open -p Work -w zoo          # タブを増やさず zoo を前面に出す。なければ作る
chromelane name <id> zoo                # 既存ウィンドウに名前を付ける（macOS のみ）
```

`profiles` と `windows` は `--json` を付けられる。`-p` にはプロファイル名・メールアドレス・ディレクトリ名のどれかを指定する。

`-p` / `-w` の代わりに環境変数でも指定できる。

```powershell
$env:CHROME_PROFILE = "Work"
$env:CHROME_WINDOW  = "zoo"    # 省略可
chromelane open https://example.com
```

## 制限

- 他の CLI が `login` などで開くブラウザには、まだ割り込まない。今は `chromelane open` で開いた URL だけが対象。
- Windows では既存のウィンドウに外から名前を付けられない。Chrome の「その他のツール」→「ウィンドウに名前を付ける」を使う。
- Windows では対象ウィンドウを前面に出してから URL を開く。前面に出せなかったときは警告し、同じプロファイルの別ウィンドウに開くことがある。

## テスト

```sh
python3 -m unittest discover -s tests
```
