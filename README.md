# ジャグラー設定推測ボード

ジャグラーシリーズの台データ（G数・BB・RB・差枚）から設定を推測・検証するツールです。
データはすべて端末内（ブラウザ／アプリ内）に保存され、外部には送信されません。

- **Web版（PWA）**: https://gangidenset.github.io/juggler-board/
  - iPhone: Safariで開く → 共有 → 「ホーム画面に追加」
  - Android: Chromeで開く → ︙ → 「ホーム画面に追加」
- **Android版（APK）**: [最新版をダウンロード](https://github.com/gangidenset/juggler-board/releases/latest/download/juggler-board.apk)

## 翌日の候補の選び方
- **前日の差枚が低い候補（メイン）**: 対象日の前日にマイナスだった台を、差枚の低い順に上位3台表示します。前日のデータがない日は候補を出さず、警告を表示します（それより前の日では代用しません）
- **参考: 差枚数が低い候補**: 直近1〜4週間の差枚合計が低い台
- 日付末尾が5・7・8の日は「狙い目の日」と表示します（順位の計算には使いません）

「期間まとめて成績検証」で、それぞれの成績を全台平均と比べられます。候補は差枚の傾向をもとにしたもので、実際の設定を示すものではありません。

「AI相談用テキスト」も同じ判定方法で作ります。推定設定と日付末尾の実績は補足として載せ、対象日の実績は「含める」を選んだときだけ載せます。

## 構成
| パス | 内容 |
|---|---|
| `01_公開用_スマホ/` | アプリ本体（`index.html`）とPWA用ファイル。GitHub Pagesでそのまま公開 |
| `android-app/` | Androidアプリ化の設定（Capacitor）とアイコン |
| `.github/workflows/pages.yml` | push時にGitHub Pagesへ公開（`admin/` に管理画面のブラウザ版も置く） |
| `.github/workflows/android.yml` | push時にAPKを作成し、Releasesに置く |
| `backend/` | 店舗データの自動収集・蓄積・設定推測・分析を行うサーバーとスマホ用管理画面（任意。[説明](backend/README.md)） |
| `.github/workflows/backend-tests.yml` | backend のテスト |
| `.github/workflows/minrepo-check.yml` | みんレポから1ページだけ取得して読み取り結果を確認（手動実行） |

## 更新手順
1. `01_公開用_スマホ/index.html` を更新
2. `01_公開用_スマホ/sw.js` の `CACHE_VERSION` を上げる（PWAの古いキャッシュを入れ替えるため）
3. commit → push すると、Web版とAndroid版が自動で更新される

## 自動収集・分析サーバー（backend/）
店舗を登録しておくと、毎日自動で台データを蓄積し、設定推測と高設定候補ランキングまで更新するサーバーです。
PC・NAS・VPS など常時動かせる場所で `python -m jugglerboard serve` を実行し、スマホのブラウザから操作します。
スマホだけで試せるブラウザ版: https://gangidenset.github.io/juggler-board/admin/ （データはそのスマホの中だけに保存）。
このアプリ（`01_公開用_スマホ/`）は単体でこれまでどおり使えます（`sw.js` に管理画面を対象外にする1行を追加したのみ）。詳しくは [backend/README.md](backend/README.md)。
