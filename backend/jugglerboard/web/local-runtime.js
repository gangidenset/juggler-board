/* ブラウザ版（スマホだけで動作確認するためのお試し版）の実行環境。
   - Pyodide（ブラウザで動く Python）でサーバー版と同じ Python のプログラムを動かす
   - データ（SQLite）はブラウザの IndexedDB に保存する（このスマホのこのブラウザの中だけ。外部には送らない）
   - 管理画面の api() はサーバーの代わりに window.jbLocalApi() を呼ぶ */
(function(){
  'use strict';
  var PYODIDE_BASE = window.JB_PYODIDE_BASE || 'https://cdn.jsdelivr.net/pyodide/v0.27.7/full/';
  var PKG_URL = window.JB_PKG_URL || 'jugglerboard.zip';
  var XL_URL = window.JB_XL_URL || 'openpyxl.zip';
  var DATA_DIR = '/jbdata';

  function status(msg){
    var el = document.getElementById('localStatus');
    if(el){ el.textContent = msg || ''; el.style.display = msg ? 'block' : 'none'; }
  }
  function loadScript(src){
    return new Promise(function(ok, ng){
      var s = document.createElement('script');
      s.src = src; s.onload = ok;
      s.onerror = function(){ ng(new Error('読み込みに失敗しました: ' + src + '（電波を確認して再読み込みしてください）')); };
      document.head.appendChild(s);
    });
  }

  var py = null, bridge = null, openpyxlReady = null;
  function syncfs(populate){
    return new Promise(function(ok, ng){ py.FS.syncfs(populate, function(err){ err ? ng(err) : ok(); }); });
  }

  window.jbLocalReady = (async function(){
    status('ブラウザ版を準備しています…（初回は 10〜20MB を読み込みます）');
    await loadScript(PYODIDE_BASE + 'pyodide.js');
    py = await window.loadPyodide({indexURL: PYODIDE_BASE});
    status('ブラウザ版を準備しています…（Python のプログラムを読み込み中）');
    await py.loadPackage(['sqlite3']);
    var res = await fetch(PKG_URL, {cache: 'no-cache'});
    if(!res.ok) throw new Error('プログラム本体を読み込めませんでした（' + res.status + '）');
    py.unpackArchive(await res.arrayBuffer(), 'zip', {extractDir: '/app'});
    py.FS.mkdirTree(DATA_DIR);
    py.FS.mount(py.FS.filesystems.IDBFS, {}, DATA_DIR);
    await syncfs(true);   // IndexedDB → メモリ（前回までのデータを復元）
    py.runPython(
      "import sys\n" +
      "sys.path.insert(0, '/app')\n" +
      "from jugglerboard.browser import Bridge\n" +
      "jb_bridge = Bridge('" + DATA_DIR + "', '/app/fixtures')\n");
    bridge = py.globals.get('jb_bridge');
    await syncfs(false);
    status('');
    return true;
  })().catch(function(e){ status('準備に失敗しました: ' + e.message); throw e; });

  function ensureOpenpyxl(){
    if(!openpyxlReady){
      status('Excel 読み込み部品を準備しています…（初回のみ）');
      openpyxlReady = (async function(){
        // Excel 読み込み部品は公開ファイルに同梱している（外部のパッケージ配布サイトには取りに行かない）
        var res = await fetch(XL_URL);
        if(!res.ok) throw new Error('HTTP ' + res.status);
        py.unpackArchive(await res.arrayBuffer(), 'zip', {extractDir: '/app'});
        py.runPython('import importlib; importlib.invalidate_caches(); import openpyxl');
        status('');
      })().catch(function(e){ openpyxlReady = null; status(''); throw new Error('Excel 読み込み部品を取得できませんでした: ' + e.message); });
    }
    return openpyxlReady;
  }

  var queue = Promise.resolve();
  window.jbLocalApi = function(method, path, body){
    // 1件ずつ順番に処理する（同時に DB を書き換えない）
    var run = queue.then(async function(){
      await window.jbLocalReady;
      if(path === 'import' && body && /\.xlsx?$/i.test(body.filename || '')) await ensureOpenpyxl();
      var out = JSON.parse(bridge.call(method, path, body ? JSON.stringify(body) : null));
      if(method !== 'GET') await syncfs(false);  // メモリ → IndexedDB（保存）
      if(out.status >= 400) throw new Error(out.body && out.body.error || ('エラー ' + out.status));
      return out.body;
    });
    queue = run.catch(function(){});
    return run;
  };

  window.jbLocalReset = async function(){
    if(!confirm('このスマホに保存したお試しデータ（店舗・台データ・設定）をすべて消去します。よろしいですか？')) return;
    try{ py && py.FS.unmount(DATA_DIR); }catch(e){}
    await new Promise(function(ok){ var r = indexedDB.deleteDatabase(DATA_DIR); r.onsuccess = r.onerror = r.onblocked = function(){ ok(); }; });
    location.reload();
  };
})();
