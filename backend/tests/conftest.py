import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FIXTURES = Path(__file__).parent / "fixtures"

from jugglerboard.app import App  # noqa: E402


@pytest.fixture
def app(tmp_path):
    a = App.open(tmp_path / "data", fixture_dir=FIXTURES)
    yield a
    a.conn.close()


@pytest.fixture
def demo_store(app):
    from jugglerboard.store import create_store, get_store
    sid = create_store(app.conn, "デモ店舗", "fixture", "fixture://demo_store")
    return get_store(app.conn, sid)
