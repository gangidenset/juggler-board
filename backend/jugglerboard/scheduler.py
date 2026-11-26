"""サーバー常駐時の簡易スケジューラ（毎日決まった時刻に new モードで収集）。

アプリ（ブラウザ）を閉じていても、サーバー（このプロセス）が動いていれば実行される。
サーバーを常駐させない場合は、OS の cron / systemd timer / タスクスケジューラから
`python -m jugglerboard collect` を実行する（README 参照）。
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta

from . import db
from .collector import run_collection


def next_run_at(now: datetime, hhmm: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    t = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


class DailyScheduler(threading.Thread):
    def __init__(self, app, poll_sec: float = 30.0):
        super().__init__(daemon=True, name="jb-scheduler")
        self.app = app
        self.poll = poll_sec
        self._stop = threading.Event()
        self.last_run_date = None
        self.next_at: datetime | None = None

    def stop(self):
        self._stop.set()

    def tick(self, now: datetime | None = None) -> dict | None:
        now = now or datetime.now()
        with self.app.lock:
            enabled = db.get_setting(self.app.conn, "schedule.enabled")
            hhmm = db.get_setting(self.app.conn, "schedule.time") or "10:30"
        if not enabled:
            self.next_at = None
            return None
        h, m = (int(x) for x in hhmm.split(":"))
        due = now.replace(hour=h, minute=m, second=0, microsecond=0)
        self.next_at = next_run_at(now, hhmm)
        if now >= due and self.last_run_date != now.date():
            self.last_run_date = now.date()
            with self.app.lock:
                return run_collection(self.app.conn, self.app.registry, self.app.provider_factory, mode="new",
                                      trigger="schedule", inbox_dir=self.app.inbox_dir)
        return None

    def run(self):
        while not self._stop.wait(self.poll):
            try:
                self.tick()
            except Exception as e:  # 常駐スレッドは落とさない
                with self.app.lock:
                    self.app.conn.execute(
                        "INSERT INTO collect_logs(level,message,created_at) VALUES('error',?,?)",
                        (f"スケジューラでエラー: {e}", db.now_iso()))
                    self.app.conn.commit()
