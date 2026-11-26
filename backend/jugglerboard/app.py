"""アプリ全体の組み立て（DB接続・機種マスタ・取得元の選択・パス）。"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from pathlib import Path

from . import db
from .models import ModelRegistry, default_registry
from .providers.base import PermanentFetchError, Provider
from .providers.files import FixtureProvider
from .providers.minrepo import MinRepoProvider


def default_data_dir() -> Path:
    return Path(os.environ.get("JB_DATA_DIR") or (Path.cwd() / "jb_data"))


@dataclass
class App:
    data_dir: Path
    conn: object = None
    registry: ModelRegistry = None
    fixture_dir: Path | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "jugglerboard.sqlite3"

    @property
    def inbox_dir(self) -> Path:
        return self.data_dir / "inbox"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @classmethod
    def open(cls, data_dir: str | Path | None = None, fixture_dir: str | Path | None = None, memory=False) -> "App":
        d = Path(data_dir) if data_dir else default_data_dir()
        d.mkdir(parents=True, exist_ok=True)
        app = cls(data_dir=d, fixture_dir=Path(fixture_dir) if fixture_dir else
                  (Path(os.environ["JB_FIXTURE_DIR"]) if os.environ.get("JB_FIXTURE_DIR") else None))
        if app.db_path.exists() and os.environ.get("JB_BACKUP_ON_OPEN"):
            db.copy_file_backup(app.db_path)
        app.conn = db.connect(":memory:" if memory else app.db_path)
        app.registry = default_registry()
        db.init_db(app.conn, app.registry)
        app.inbox_dir.mkdir(exist_ok=True)
        return app

    def provider_factory(self, store: dict, settings: dict) -> Provider:
        p = store.get("provider")
        if p == "minrepo":
            return MinRepoProvider(settings)
        if p == "fixture":
            if not self.fixture_dir:
                raise PermanentFetchError("テストデータのフォルダ（JB_FIXTURE_DIR）が設定されていません")
            return FixtureProvider(self.fixture_dir)
        raise PermanentFetchError(f"取得方法 {p} は自動収集に対応していません")
