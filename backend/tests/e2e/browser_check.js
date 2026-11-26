/* 実ブラウザ確認（Playwright / Chromium）。
   使い方: node tests/e2e/browser_check.js <管理画面URL> <既存PWAのURL> <書き出しJSON> <サンプルxlsx> <スクリーンショット出力先>
   1) 管理画面: iPhone 相当の画面幅で全タブを開き、JSエラー・横スクロールが無いか確認
   2) 既存PWA: 起動時のJSエラーが無いか、バックエンドが書き出したJSONを「JSONバックアップから復元（マージ）」で
      取り込めるか、既存のExcel読み込み（SheetJS）が動くかを確認 */
const { chromium, devices } = require('playwright');
const [,, adminUrl, pwaUrl, exportJson, sampleXlsx, outDir] = process.argv;
const results = [];
const ok = (name, cond, extra='') => { results.push({name, ok: !!cond, extra}); console.log((cond ? 'PASS ' : 'FAIL ') + name + (extra ? ' : ' + extra : '')); };

(async () => {
  const browser = await chromium.launch();
  // ---------- 管理画面 ----------
  const ctx = await browser.newContext({ ...devices['iPhone 13'] });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  await page.goto(adminUrl);
  const tabs = ['dash','stores','collect','rank','analysis','settings'];
  for (const t of tabs) {
    await page.click(`nav button[data-tab="${t}"]`);
    await page.waitForFunction(() => !document.querySelector('#main .empty') || !/読み込み中/.test(document.querySelector('#main').innerText), null, {timeout: 15000});
    if (t === 'analysis') await page.waitForSelector('#anBody .tbl');
    if (t === 'rank') await page.waitForSelector('#rankBody .unit');
    await page.waitForTimeout(400);
    const overflow = await page.evaluate(() => Math.max(document.documentElement.scrollWidth - window.innerWidth,
      ...[...document.querySelectorAll('#main input, #main select')].map(e => { const r = e.getBoundingClientRect(), c = e.closest('.card'); return c ? r.right - c.getBoundingClientRect().right : 0; })));
    ok(`管理画面[${t}] 横スクロールなし`, overflow <= 1, `overflow=${overflow}px`);
    await page.screenshot({ path: `${outDir}/admin_${t}.png`, fullPage: t !== 'settings' });
  }
  // ランキングの根拠を開いた状態
  await page.click('nav button[data-tab="rank"]');
  await page.waitForSelector('.unit');
  const cards = await page.$$eval('.unit', els => els.length);
  ok('設定推測: 候補カードが表示される', cards > 0, `cards=${cards}`);
  await page.click('.unit details summary');
  await page.waitForTimeout(200);
  await page.locator('.unit').first().screenshot({ path: `${outDir}/admin_rank_evidence.png` });
  const firstTxt = await page.locator('.unit').first().innerText();
  ok('設定推測: 設定1〜6の確率と根拠が表示される', /設1/.test(firstTxt) && /設6/.test(firstTxt) && /事前確率/.test(firstTxt));
  // 機種スペックの手入力（設定6のREGを書き換えて保存 → 版が上がる）
  await page.click('nav button[data-tab="settings"]');
  await page.waitForSelector('#mr_my_juggler_6', {state: 'attached'});
  await page.locator('summary:has-text("マイジャグラー")').first().click();
  await page.fill('#mr_my_juggler_6', '228.5');
  await page.click('button:has-text("この機種を保存")>> visible=true');
  await page.waitForSelector('#toast:has-text("保存しました")');
  const v = await page.evaluate(async () => (await (await fetch('/api/models')).json()).find(m => m.id === 'my_juggler'));
  ok('機種スペック: 画面から手入力で保存できる', v.spec['6'].reg === 228.5 && v.version >= 3, `REG6=1/${v.spec['6'].reg} v${v.version}`);
  await page.screenshot({ path: `${outDir}/admin_model_edit.png` });
  ok('管理画面 JSエラーなし', errors.length === 0, errors.join(' | '));
  await ctx.close();

  // ---------- 既存PWA ----------
  // Service Worker 経由の取得は page.route で差し替えられないため、検証時だけ SW を無効にする
  const ctx2 = await browser.newContext({ ...devices['Pixel 7'], serviceWorkers: process.env.XLSX_LOCAL ? 'block' : 'allow' });
  const p2 = await ctx2.newPage();
  const errs2 = [];
  // サンドボックス等で cdnjs に届かない場合は、同じ版の SheetJS（npm パッケージ xlsx@0.18.5 の dist）を差し替えて使う
  if (process.env.XLSX_LOCAL) {
    await p2.route('https://cdnjs.cloudflare.com/ajax/libs/xlsx/0.18.5/xlsx.full.min.js',
      r => r.fulfill({ path: process.env.XLSX_LOCAL, contentType: 'application/javascript' }));
  }
  p2.on('pageerror', e => errs2.push(String(e)));
  await p2.goto(pwaUrl);
  await p2.waitForSelector('#dataCount');
  ok('既存PWA: 起動時JSエラーなし', errs2.length === 0, errs2.join(' | '));
  const before = await p2.evaluate(() => DATA.length);
  // JSONバックアップから復元 → confirm は「キャンセル（マージ）」、alert は OK
  p2.on('dialog', d => d.type() === 'confirm' ? d.dismiss() : d.accept());
  await p2.setInputFiles('#jsonImportInput', exportJson);
  await p2.waitForFunction(b => DATA.length > b, before, {timeout: 10000});
  const after = await p2.evaluate(() => ({n: DATA.length, types: [...new Set(DATA.map(r => r.machineType))], saved: JSON.parse(localStorage.getItem('juggler_data_v2')).length}));
  const expected = require(exportJson).data.length;
  ok('既存PWA: 書き出しJSONをマージで取り込める', after.n === before + expected && after.saved === after.n, `取り込み ${after.n - before}/${expected}件 機種=${after.types.join(',')}`);
  // 取り込んだデータで既存の推測ロジックが動く
  const d = require(exportJson).data.map(r => r.date).sort().pop();
  await p2.fill('#verifyDate', d);
  await p2.dispatchEvent('#verifyDate', 'change');
  await p2.waitForTimeout(800);
  const verifyTxt = await p2.locator('#tabVerify').innerText();
  ok('既存PWA: 日付指定検証が動く', verifyTxt.length > 50 && errs2.length === 0, errs2.join(' | '));
  // 既存のExcel読み込み（SheetJS を CDN から読み込む）
  await p2.setInputFiles('#fileInput', sampleXlsx);
  try {
    await p2.waitForFunction(() => /合計 正常/.test(document.getElementById('importLog').innerText), null, {timeout: 20000});
    const log = await p2.locator('#importLog').innerText();
    ok('既存PWA: 既存Excel読み込みが動く', /合計 正常: 8/.test(log), log.split('\n').filter(l => /合計/.test(l)).join(' / '));
  } catch (e) {
    const log = await p2.locator('#importLog').innerText();
    ok('既存PWA: 既存Excel読み込みが動く', false, 'importLog=' + log.slice(0, 200));
  }
  await p2.screenshot({ path: `${outDir}/pwa_after_import.png` });
  await browser.close();
  const failed = results.filter(r => !r.ok).length;
  console.log(`\n${results.length - failed}/${results.length} passed`);
  process.exit(failed ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
