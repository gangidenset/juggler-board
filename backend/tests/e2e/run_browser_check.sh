#!/usr/bin/env bash
# 管理画面と既存PWAを起動して browser_check.js を実行する。
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$(cd "$HERE/../.." && pwd)"
REPO="$(cd "$BACKEND/.." && pwd)"
OUT="${1:-$(mktemp -d)}"
WORK="$(mktemp -d)"
export JB_DATA_DIR="$WORK/data" JB_FIXTURE_DIR="$BACKEND/tests/fixtures"
cd "$BACKEND"
python3 -m jugglerboard add-store "デモ店舗（疑似データ）" --provider fixture --url fixture://demo_store >/dev/null
python3 -m jugglerboard collect --mode range --start 2026-09-01 --end 2026-10-30 >/dev/null
python3 -m jugglerboard export-pwa 1 "$WORK/export.json"
python3 - "$WORK/sample.xlsx" <<'PY'
import sys; sys.path.insert(0, "tests")
from test_excel_and_export import sample_xlsx_bytes
open(sys.argv[1], "wb").write(sample_xlsx_bytes())
PY
python3 -m jugglerboard serve --port 18765 --no-scheduler >/dev/null 2>&1 & S1=$!
(cd "$REPO/01_公開用_スマホ" && python3 -m http.server 18766 --bind 127.0.0.1 >/dev/null 2>&1) & S2=$!
trap 'kill $S1 $S2 2>/dev/null || true' EXIT
sleep 1.5
node "$HERE/browser_check.js" http://127.0.0.1:18765/ http://127.0.0.1:18766/index.html "$WORK/export.json" "$WORK/sample.xlsx" "$OUT"
