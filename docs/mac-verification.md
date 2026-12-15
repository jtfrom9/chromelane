# macOS 動作確認

macOS 用のコード（`chromelane.py` の `MacBackend`）は Windows 上で書いたもので、実機では一度も動かしていない。この手順で確認する。

## 前提にしていること

| 前提 | 根拠 | 確認 |
|---|---|---|
| `~/Library/Application Support/Google/Chrome/Local State` が Windows 版と同じ形式 | 一般知識 | 手順 1 |
| ウィンドウの `given name` を読み書きできる | Chromium main の [`scripting.sdef`](https://raw.githubusercontent.com/chromium/chromium/main/chrome/browser/ui/cocoa/applescript/scripting.sdef) | 手順 2、4 |
| ウィンドウの `profile` から `name` / `email` を取れる | 同上。**インストール済みの版にあるかは不明** | 手順 2 |
| `open -na "Google Chrome" --args …` が起動中の Chrome に引き渡される | 一般知識 | 手順 3 |
| `--window-name` が使える | Windows で確認済み | 手順 3 |
| JXA の `tabs.push(app.Tab({url}))` で指定ウィンドウにタブを追加できる | 一般知識 | 手順 5 |

## 手順

プロファイルを 2 つ以上用意し、両方のウィンドウを開いておく。`<A>` と `<B>` は実際のプロファイル名に置き換える。

```sh
git clone https://github.com/jtfrom9/chromelane.git && cd chromelane
python3 --version                               # 3.9 以上
python3 -m unittest discover -s tests           # OK
alias cl='python3 chromelane.py'
```

初回は、ターミナルが Chrome を制御する許可を求められる。拒否した場合は「システム設定 → プライバシーとセキュリティ → オートメーション」で許可する。

1. **プロファイル一覧** — `cl profiles`
   - 期待: Chrome のプロファイルメニューと名前・アカウントが一致する
2. **ウィンドウ一覧** — `cl windows`
   - 期待: 全ウィンドウが出て、2 列目が正しいプロファイル名になる
   - 2 列目が `?` なら、下の「`?` になったとき」へ
3. **名前付きウィンドウを作る** — `cl new cl-test -p <A> https://example.com; echo $?`
   - 期待: `<A>` のウィンドウが開き、`0` が出る。`cl windows` の 3 列目が `cl-test`
   - もう一度実行すると「already exists」で `1`
4. **既存ウィンドウに名前を付ける** — `cl windows` で名前のないウィンドウの ID を選び、`cl name <id> cl-named`
   - 期待: `cl windows` に `cl-named` が出る
5. **指定ウィンドウに開く** — `<B>` のウィンドウを前面にしてから `cl open https://example.org -p <A> -w cl-test`
   - 期待: `cl-test` に新しいタブが増え、そのタブが選択され、ウィンドウが前面に出る
   - `cl-test` を最小化した状態でも試す
   - 続けて `<B>` を前面に戻し、URL なしで `cl open -p <A> -w cl-test`。期待: タブは増えず、`cl-test` が前面に出る（最小化した状態でも試す）
6. **別プロファイルに同名がある場合** — `cl new cl-test -p <B>` のあと、手順 5 をもう一度
   - 期待: 必ず `<A>` の `cl-test` に開く
7. **環境変数** — `CHROME_PROFILE=<A> CHROME_WINDOW=cl-env python3 chromelane.py open https://example.com`
   - 期待: `<A>` に `cl-env` が作られて開く
8. **Chrome を終了した状態** — `cl windows` は何も出さず、Chrome も起動しない。`cl open https://example.com -p <A>` は `<A>` で起動する

### `?` になったとき

次の結果を確認する。エラーなら、その Chrome の AppleScript に `profile` がない。値が出るなら、`profiles` の名前・メールアドレスと一致しない理由を調べる（同じ名前や同じアカウントのプロファイルが複数ある場合は、意図的に `?` にしている）。

```sh
osascript -e 'tell application "Google Chrome" to get {name, email} of profile of window 1'
```

プロファイルが不明なウィンドウは、別アカウントで開くのを避けるため対象にしない。`open` は警告を出し、プロファイルだけを指定して開く。

## 記録すること

- macOS と Chrome のバージョン
- 失敗した手順、実行したコマンド、エラー全文

`profiles` / `windows` の出力にはメールアドレスや閲覧中のページ名が含まれる。このリポジトリは公開なので、issue などに貼る前に伏せる。

全部通ったら、README の「未確認」とこのファイル冒頭の記述を更新する。

## 次の段階: 他の CLI の `login` に割り込む（未実装）

macOS では、既定のブラウザに URL だけが渡り、ターミナルの環境変数は届かない見込み。そのため、次の 2 つを併用する案。

- `open` という名前のスクリプトを PATH の先頭に置き、http(s) の URL だけを `chromelane open` に渡し、それ以外は `/usr/bin/open` に渡す
- `BROWSER` 変数に対応する CLI では、`chromelane open` を呼ばせる

`/usr/bin/open` を絶対パスで呼ぶ CLI には、前者は効かない。`MacBackend` は `/usr/bin/open` を絶対パスで呼ぶので、差し替えても無限ループしない。

実機で、普段使う CLI がどちらで拾えるかを調べておくと設計を決められる。
