"""ブラウザ版（お試し版）の静的ファイルを作る。GitHub Pages の公開時に実行される。

  python backend/tools/build_web_demo.py <出力フォルダ>

出力:
  index.html        管理画面（ブラウザ版の設定を埋め込んだもの）
  local-runtime.js  Pyodide の起動・IndexedDB 保存
  jugglerboard.zip  Python のプログラム本体＋デモ用の疑似データ
  openpyxl.zip      Excel 読み込み部品（openpyxl / et_xmlfile。MIT ライセンス。Excel を取り込むときだけ読み込む）
"""
import hashlib
import io
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
PKG = BACKEND / "jugglerboard"
DEMO = BACKEND / "tests" / "fixtures" / "demo_store"


OPENPYXL_REQ = ["openpyxl==3.1.5", "et_xmlfile==2.0.0"]


def build_openpyxl_zip(out: Path) -> bytes:
    """pip で純 Python の wheel を取得し、パッケージ部分とライセンスだけを zip にまとめる。"""
    with tempfile.TemporaryDirectory() as td:
        subprocess.run([sys.executable, "-m", "pip", "download", "--no-deps", "--only-binary=:all:",
                        "-d", td, *OPENPYXL_REQ], check=True, stdout=subprocess.DEVNULL)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for whl in sorted(Path(td).glob("*.whl")):
                with zipfile.ZipFile(whl) as w:
                    for n in w.namelist():
                        top = n.split("/")[0]
                        if top in ("openpyxl", "et_xmlfile") or ("dist-info" in top and "LICENCE" in n.upper().replace("LICENSE", "LICENCE")):
                            z.writestr(n, w.read(n))
    data = buf.getvalue()
    (out / "openpyxl.zip").write_bytes(data)
    return data


def build(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(PKG.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and p.suffix in (".py", ".json"):
                z.write(p, Path("jugglerboard") / p.relative_to(PKG))
        for p in sorted(DEMO.glob("*.json")):
            z.write(p, Path("fixtures") / "demo_store" / p.name)
    data = buf.getvalue()
    (out / "jugglerboard.zip").write_bytes(data)
    xl = build_openpyxl_zip(out)
    runtime = (PKG / "web" / "local-runtime.js").read_bytes()
    (out / "local-runtime.js").write_bytes(runtime)
    ver = hashlib.sha256(data + xl + runtime).hexdigest()[:10]
    html = (PKG / "web" / "index.html").read_text(encoding="utf-8")
    inject = (f'<script>window.JB_LOCAL_MODE = true; window.JB_PKG_URL = "jugglerboard.zip?v={ver}"; window.JB_XL_URL = "openpyxl.zip?v={ver}";</script>\n'
              f'<script src="local-runtime.js?v={ver}"></script>\n')
    marker = "<script>\n'use strict';"
    assert marker in html
    html = html.replace("<title>設定推測 自動収集</title>", "<title>設定推測 自動収集（ブラウザ版）</title>")
    html = html.replace(marker, inject + marker, 1)
    (out / "index.html").write_text(html, encoding="utf-8")
    print(f"built {out} (zip {len(data)//1024}KB, v={ver})")


if __name__ == "__main__":
    build(Path(sys.argv[1] if len(sys.argv) > 1 else "web_demo"))
