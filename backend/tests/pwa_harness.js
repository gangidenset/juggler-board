/* 01_公開用_スマホ/index.html の本体スクリプトを、画面なし（最小限の DOM の代用品）の Node で丸ごと起動する。
   使い方: node pwa_harness.js index.html シナリオ.json
   シナリオ: {storage: {キー: 値}, script: "式や文（最後の式の値を返す）"}。結果は JSON で標準出力に出す。
   関数の切り出しではなく全体を起動するので、宣言の順番による起動時エラーも検出できる。 */
const fs = require('fs');
const vm = require('vm');

const html = fs.readFileSync(process.argv[2], 'utf8');
const scenario = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const src = html.match(/<script>([\s\S]*?)<\/script>/)[1];

const elements = {};
function element(){
  return {
    value: '', innerHTML: '', textContent: '', checked: false, disabled: false,
    classList: {add(){}, remove(){}}, addEventListener(){}, insertAdjacentHTML(){}, click(){}, select(){}
  };
}
const store = new Map(Object.entries(scenario.storage || {}).map(([k, v]) => [k, typeof v === 'string' ? v : JSON.stringify(v)]));
const sandbox = {
  console, setTimeout, clearTimeout,
  alert(){}, confirm: () => true, prompt: () => null,
  localStorage: {
    getItem: k => store.has(k) ? store.get(k) : null,
    setItem: (k, v) => {
      if(scenario.storageFull) throw new Error('QuotaExceededError');
      store.set(k, String(v));
    },
    removeItem: k => store.delete(k),
    get length(){ return store.size; },
    key: i => [...store.keys()][i] ?? null
  },
  document: {getElementById: id => elements[id] || (elements[id] = element()), createElement: element, head: {appendChild(){}}},
  FileReader: class { readAsText(file){ this.onload({target: {result: file.text}}); } },
  saved: k => JSON.parse(store.get(k) || 'null')
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(src, sandbox, {filename: 'index.html'});
Promise.resolve(vm.runInContext(scenario.script, sandbox, {filename: 'scenario'}))
  .then(v => process.stdout.write(JSON.stringify(v === undefined ? null : v)))
  .catch(e => { console.error(e); process.exit(1); });
