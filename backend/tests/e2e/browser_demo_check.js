/* ブラウザ版（スマホだけで動作確認するお試し版）の実ブラウザ確認。
   使い方: node tests/e2e/browser_demo_check.js <サイトのURL（末尾/）> <サンプルxlsx> <スクリーンショット出力先>
   サイトのルートに既存PWA、/admin/ にブラウザ版がある構成（GitHub Pages と同じ）で確認する。
   環境変数 PYODIDE_BASE があればそれを Pyodide の読み込み元にする（CDN に届かない環境用）。 */
const { chromium, devices } = require('playwright');
const [,, site, sampleXlsx, outDir] = process.argv;
const results = [];
const ok = (name, cond, extra='') => { results.push(!!cond); console.log((cond ? 'PASS ' : 'FAIL ') + name + (extra ? ' : ' + extra : '')); };

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ ...devices['Pixel 7'] });
  if (process.env.PYODIDE_BASE) await ctx.addInitScript(b => { window.JB_PYODIDE_BASE = b; }, process.env.PYODIDE_BASE);
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  page.on('dialog', d => d.accept());

  // 1) 先に既存PWAを開いて Service Worker を有効にしておく（実際のスマホと同じ状態）
  await page.goto(site);
  await page.waitForFunction(() => navigator.serviceWorker && navigator.serviceWorker.controller, null, {timeout: 20000}).catch(() => {});
  ok('既存PWA: Service Worker が動いている', await page.evaluate(() => !!(navigator.serviceWorker && navigator.serviceWorker.controller)));

  // 2) ブラウザ版を開く
  const t0 = Date.now();
  await page.goto(site + 'admin/');
  await page.waitForFunction(() => window.jbLocalReady, null, {timeout: 10000});
  await page.evaluate(() => window.jbLocalReady);
  await page.waitForSelector('button:has-text("デモデータで試す")', {timeout: 60000});
  ok('ブラウザ版: 起動する', true, `${((Date.now()-t0)/1000).toFixed(1)}秒`);
  await page.screenshot({ path: `${outDir}/demo_start.png` });

  // 3) デモデータ読み込み → 収集・推測
  const t1 = Date.now();
  await page.click('button:has-text("デモデータで試す")');
  await page.waitForSelector('#toast:has-text("デモデータを読み込みました")', {timeout: 180000});
  const toastTxt = await page.locator('#toast').innerText();
  ok('ブラウザ版: デモデータの収集', /1,920件（60日分）/.test(toastTxt), `${toastTxt}（${((Date.now()-t1)/1000).toFixed(1)}秒）`);
  await page.waitForSelector('text=最新の設定推測');
  await page.screenshot({ path: `${outDir}/demo_dash.png`, fullPage: true });

  for (const t of ['rank', 'analysis', 'collect', 'stores', 'settings']) {
    await page.click(`nav button[data-tab="${t}"]`);
    if (t === 'rank') await page.waitForSelector('#rankBody .unit', {timeout: 30000});
    if (t === 'analysis') await page.waitForSelector('#anBody .tbl', {timeout: 30000});
    await page.waitForTimeout(500);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    ok(`ブラウザ版[${t}] 表示・横スクロールなし`, overflow <= 1 && !/読み込み中/.test(await page.locator('#main').innerText()), `overflow=${overflow}`);
    await page.screenshot({ path: `${outDir}/demo_${t}.png` });
  }

  // 4) 機種スペックの手入力
  await page.locator('summary:has-text("マイジャグラー")').first().click();
  await page.fill('#mr_my_juggler_6', '228.5');
  await page.click('button:has-text("この機種を保存") >> visible=true');
  await page.waitForSelector('#toast:has-text("保存しました")');
  ok('ブラウザ版: 機種スペックを保存できる', true);

  // 5) 自分のExcelを取り込む（店舗を作ってアップロード）
  await page.click('nav button[data-tab="stores"]');
  await page.fill('#sName', 'Excelテスト店');
  await page.click('button:has-text("登録")');
  await page.waitForSelector('text=Excelテスト店');
  await page.locator('details', {hasText: 'Excelテスト店'}).locator('summary').click().catch(() => {});
  const det = page.locator('.list > div', {hasText: 'Excelテスト店'});
  await det.locator('summary').click();
  await det.locator('input[type=file][accept=".xlsx,.csv"]').setInputFiles(sampleXlsx);
  try {
    await page.waitForSelector('#toast:has-text("取り込み:")', {timeout: 120000});
    const t = await page.locator('#toast').innerText();
    ok('ブラウザ版: Excel を取り込める', /新規8/.test(t), t.split('\n')[0]);
  } catch (e) {
    ok('ブラウザ版: Excel を取り込める', false, await page.locator('#toast').innerText().catch(() => '') + ' / ' + await page.locator('#localStatus').innerText().catch(() => ''));
  }

  // 6) 再読み込みしてもデータが残る（IndexedDB に保存されている）
  await page.reload();
  await page.evaluate(() => window.jbLocalReady);
  await page.click('nav button[data-tab="dash"]');
  await page.waitForSelector('text=蓄積データ');
  const kept = await page.evaluate(async () => (await window.jbLocalApi('GET', 'dashboard')).unit_days);
  const spec = await page.evaluate(async () => (await window.jbLocalApi('GET', 'models')).find(m => m.id === 'my_juggler').spec['6'].reg);
  ok('ブラウザ版: 再読み込み後もデータが残る', kept >= 1920 && spec === 228.5, `台データ${kept}件 REG6=1/${spec}`);

  // 7) 既存PWAが保存している index.html が管理画面で上書きされていない
  const cached = await page.evaluate(async () => {
    const keys = await caches.keys(); let txt = '';
    for (const k of keys) { const c = await caches.open(k); const r = await c.match('./index.html') || await c.match(location.origin + '/index.html'); if (r) txt = await r.text(); }
    return txt.slice(0, 2000);
  });
  ok('既存PWA: 保存版の index.html が上書きされていない', /ジャグラー設定推測ボード/.test(cached) && !/ブラウザ版/.test(cached));
  await page.goto(site);
  await page.waitForSelector('#dataCount');
  ok('既存PWA: 通常どおり開ける', /ジャグラー設定推測ボード/.test(await page.title()));

  ok('JSエラーなし', errors.length === 0, errors.join(' | '));
  await browser.close();
  const failed = results.filter(r => !r).length;
  console.log(`\n${results.length - failed}/${results.length} passed`);
  process.exit(failed ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
