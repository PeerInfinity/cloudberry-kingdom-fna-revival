// loader.js: stores a built site (the ZIP from scripts/build_wasm_zip.sh) in Cache Storage under ./play/, where
// sw.js serves it; the site's own page then runs exactly as it was built.
import { readZip } from './zip.js';

const CACHE = 'ck-build';
const META = 'ck-build-meta';
const PLAY = new URL('./play/', location.href);
const TYPES = { html: 'text/html; charset=utf-8', js: 'text/javascript', mjs: 'text/javascript', json: 'application/json',
  wasm: 'application/wasm', css: 'text/css', png: 'image/png', svg: 'image/svg+xml', txt: 'text/plain; charset=utf-8' };
const REQUIRED = ['index.html', 'main.js', 'build-info.json', 'content-manifest.json', '_framework/dotnet.js'];
const $ = (id) => document.getElementById(id);

const swReady = ('serviceWorker' in navigator)
  ? navigator.serviceWorker.register('sw.js').then(() => navigator.serviceWorker.ready)
  : Promise.reject(new Error('This browser has no service workers (a private window in some browsers, or not https).'));

function mb(n) { return (n / 1048576).toFixed(1) + ' MB'; }

async function showStored() {
  const meta = await (await caches.open(META)).match('meta').then((r) => r && r.json());
  const ok = !!meta;
  $('play').setAttribute('aria-disabled', String(!ok));
  $('forget').hidden = !ok;
  $('status').textContent = ok
    ? `Stored build ${meta.build || '(no id)'}: ${meta.files} files, ${mb(meta.bytes)}, from ${meta.zipName}, added ${new Date(meta.added).toLocaleString()}.`
    : 'No build stored in this browser yet.';
}

async function store(file) {
  $('error').textContent = '';
  const entries = await readZip(file);
  const names = new Set(entries.map((e) => e.name));
  // The site may sit at the ZIP's root or inside one folder.
  const index = entries.map((e) => e.name).filter((n) => /(^|\/)index\.html$/.test(n) && names.has(n.replace(/index\.html$/, '_framework/dotnet.js')));
  if (index.length !== 1) {
    if ([...names].some((n) => n.endsWith('Game/MainClass/CloudberryKingdom.cs')))
      throw new Error('This is the game\'s SOURCE. Build it first: scripts/build_wasm_zip.sh <this zip> cloudberry-build.zip');
    throw new Error('This ZIP has no built site in it (expected index.html next to _framework/dotnet.js).');
  }
  const prefix = index[0].slice(0, -'index.html'.length);
  const missing = REQUIRED.filter((r) => !names.has(prefix + r));
  if (missing.length) throw new Error('The build is incomplete; missing: ' + missing.join(', '));
  const files = entries.filter((e) => e.name.startsWith(prefix));
  const total = files.reduce((n, e) => n + e.size, 0);

  await caches.delete(CACHE);
  await caches.delete(META);
  const cache = await caches.open(CACHE);
  const bar = $('progress'); bar.hidden = false; bar.max = total; bar.value = 0;
  let done = 0, build = null;
  for (const e of files) {
    const rel = e.name.slice(prefix.length);
    const data = await e.data();
    const ext = rel.split('.').pop().toLowerCase();
    await cache.put(new URL(rel, PLAY).href, new Response(data, { headers: { 'Content-Type': TYPES[ext] || 'application/octet-stream', 'Content-Length': String(data.length) } }));
    if (rel === 'build-info.json') { try { build = JSON.parse(new TextDecoder().decode(data)).build; } catch (err) { /* shown as no id */ } }
    done += e.size; bar.value = done;
    $('status').textContent = `Storing ${files.length} files: ${mb(done)} of ${mb(total)}…`;
  }
  bar.hidden = true;
  await (await caches.open(META)).put('meta', new Response(JSON.stringify({ build, files: files.length, bytes: total, zipName: file.name, added: Date.now() })));
  if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {});
}

async function take(file) {
  if (!file) return;
  try { await swReady; await store(file); } catch (err) { $('error').textContent = err.message || String(err); $('progress').hidden = true; }
  await showStored();
}

const drop = $('drop');
drop.addEventListener('click', () => $('file').click());
drop.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('file').click(); } });
$('file').addEventListener('change', (e) => take(e.target.files[0]));
for (const t of ['dragenter', 'dragover']) drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add('over'); });
for (const t of ['dragleave', 'drop']) drop.addEventListener(t, () => drop.classList.remove('over'));
drop.addEventListener('drop', (e) => { e.preventDefault(); take(e.dataTransfer.files[0]); });
// Dropping anywhere else must not navigate away to the ZIP.
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => { e.preventDefault(); if (e.target !== drop && !drop.contains(e.target)) take(e.dataTransfer.files[0]); });

$('fps').addEventListener('change', () => { $('play').href = $('fps').checked ? 'play/?fps=1' : 'play/'; });
$('forget').addEventListener('click', async () => { await caches.delete(CACHE); await caches.delete(META); await showStored(); });

swReady.catch((err) => { $('error').textContent = err.message; });
showStored();
