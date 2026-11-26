"""ブラウザ版（Pyodide）用の入口。

スマホのブラウザの中で、サーバー版と同じ route()（API の処理）をそのまま呼ぶ。
データはブラウザの IndexedDB に保存した SQLite ファイルに入る（そのスマホの中だけ）。
みんレポなど他サイトからの取得はブラウザの制限でできないため、取得元は「テストデータ」と
「Excel/CSV アップロード」だけが使える。
"""
from __future__ import annotations

import json
import traceback
from urllib.parse import parse_qs, urlsplit

from .app import App
from .providers.base import PermanentFetchError


class BrowserApp(App):
    def provider_factory(self, store, settings):
        if store.get("provider") == "minrepo":
            raise PermanentFetchError(
                "ブラウザ版ではみんレポから取得できません（ブラウザの制限）。"
                "GitHub Actions の「みんレポ取得テスト」かサーバー版を使ってください。")
        return super().provider_factory(store, settings)


class Bridge:
    def __init__(self, data_dir: str, fixture_dir: str):
        self.app = BrowserApp.open(data_dir, fixture_dir)

    def call(self, method: str, path: str, body_json: str | None) -> str:
        from .server import ApiError, route
        u = urlsplit("/api/" + path.lstrip("/"))
        try:
            body = json.loads(body_json) if body_json else None
            res = route(self.app, method, u.path, parse_qs(u.query), body)
            return json.dumps({"status": 200, "body": res}, ensure_ascii=False, default=str)
        except ApiError as e:
            return json.dumps({"status": e.status, "body": {"error": str(e)}}, ensure_ascii=False)
        except (TypeError, ValueError) as e:
            return json.dumps({"status": 400, "body": {"error": f"入力が不正です: {e}"}}, ensure_ascii=False)
        except Exception as e:  # pragma: no cover
            traceback.print_exc()
            return json.dumps({"status": 500, "body": {"error": f"内部エラー: {e}"}}, ensure_ascii=False)
