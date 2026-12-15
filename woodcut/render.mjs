// Maakt van een houtsnede-film (werkmap met manifest.json en de beelden) een video zonder geluid.
//
//   node woodcut/render.mjs <werkmap> <uit.mp4> [--workers 4] [--fps 24] [--crf 23] [--preset medium] [--maxrate 10M]
//   node woodcut/render.mjs <werkmap> <uit.png> --still 12.5      één beeldje, om te bekijken
//
// Elke werker opent een eigen headless Chrome met woodcut/page/, laat die beeldje voor beeldje
// drukken (window.frame(t) geeft een JPEG als data-URL) en geeft de beeldjes aan een eigen ffmpeg.
// De stukken worden daarna zonder opnieuw te coderen aan elkaar geplakt. Ongeveer de aanpak van
// core/render/video.mjs in Lemo-Opuscar (MIT, zie LICENSE-lemo-opuscar.txt), zonder schermafdrukken.
//
// Chrome: WOODCUT_CHROME=/pad/naar/chrome, anders zoekt playwright er zelf een. Zonder GPU (zoals
// op GitHub) tekent WebGL met SwiftShader; WOODCUT_ANGLE=default laat Chrome zelf kiezen.
import { chromium } from 'playwright-core';
import fs from 'fs'; import http from 'http'; import os from 'os'; import path from 'path';
import { spawn } from 'child_process'; import { fileURLToPath } from 'url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const PAGE = path.join(HERE, 'page'), FONTS = path.resolve(HERE, '..', 'assets', 'fonts');
const args = process.argv.slice(2);
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const [workArg, outArg] = args.filter((a, i) => !a.startsWith('--') && !(i > 0 && args[i - 1].startsWith('--')));
if (!workArg || !outArg) { console.error('gebruik: node woodcut/render.mjs <werkmap> <uit.mp4|uit.png> [--workers N] [--fps 24] [--still t]'); process.exit(2); }
const WORK = path.resolve(workArg), OUT = path.resolve(outArg);
const manifest = JSON.parse(fs.readFileSync(path.join(WORK, 'manifest.json'), 'utf8'));
// crf 23 met een plafond van 10 Mbit/s: daarboven is er bij 1:1 bekijken geen verschil meer
// (gemeten: 60, 14 en 10 Mbit/s naast elkaar), en YouTube codeert het toch opnieuw.
const FPS = +opt('--fps', manifest.fps ?? 24), CRF = opt('--crf', '23'), PRESET = opt('--preset', 'medium');
const MAXRATE = opt('--maxrate', '10M');
const WK = Math.max(1, +opt('--workers', Math.min(4, os.cpus().length)));
const STILL = opt('--still', null);

const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.json': 'application/json',
  '.css': 'text/css', '.ttf': 'font/ttf', '.woff2': 'font/woff2', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
  '.png': 'image/png', '.webp': 'image/webp' };

function serve() {
  const roots = [['/work/', WORK], ['/fonts/', FONTS], ['/', PAGE]];
  const server = http.createServer((req, res) => {
    let url; try { url = decodeURIComponent(new URL(req.url, 'http://x').pathname); } catch { res.writeHead(400); return res.end(); }
    if (url === '/') url = '/index.html';
    const [prefix, root] = roots.find(([p]) => url.startsWith(p));
    const file = path.resolve(root, '.' + url.slice(prefix.length - 1));
    if (!file.startsWith(root + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { res.writeHead(404); return res.end(); }
    res.writeHead(200, { 'Content-Type': TYPES[path.extname(file).toLowerCase()] || 'application/octet-stream', 'Cache-Control': 'no-store' });
    fs.createReadStream(file).pipe(res);
  });
  return new Promise(r => server.listen(0, '127.0.0.1', () => r(server)));
}

// ffmpeg: WOODCUT_FFMPEG=/pad/naar/ffmpeg (yt-auto geeft de zijne mee), anders die in het PATH.
const FFMPEG = process.env.WOODCUT_FFMPEG || 'ffmpeg';
const ANGLE = process.env.WOODCUT_ANGLE || (process.platform === 'darwin' ? 'metal' : 'swiftshader');
const LAUNCH = {
  executablePath: process.env.WOODCUT_CHROME || undefined,
  args: [...(ANGLE === 'default' ? [] : [`--use-angle=${ANGLE}`]), ...(ANGLE === 'swiftshader' ? ['--enable-unsafe-swiftshader'] : []),
    '--enable-gpu', '--ignore-gpu-blocklist', '--font-render-hinting=none', '--force-color-profile=srgb'],
};

const browsers = new Set();
async function fail(msg) {
  console.error(`houtsnede: ${msg}`);
  await Promise.race([Promise.all([...browsers].map(b => b.close().catch(() => {}))), new Promise(r => setTimeout(r, 5000))]);
  process.exit(1);
}

async function openPage(port) {
  const browser = await chromium.launch(LAUNCH); browsers.add(browser);
  const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: 1 });
  page.on('pageerror', e => fail(`fout in de pagina: ${e.message}`));
  page.on('console', m => { if (m.type() === 'error') console.error('[pagina]', m.text().slice(0, 300)); });
  await page.goto(`http://127.0.0.1:${port}/index.html`);
  await page.waitForFunction(() => window.READY === true, null, { timeout: 180000 });
  return { browser, page };
}

function ffmpeg(cwd, file) {
  const ff = spawn(FFMPEG, ['-y', '-loglevel', 'error', '-f', 'image2pipe', '-framerate', String(FPS), '-c:v', 'mjpeg', '-i', '-',
    '-c:v', 'libx264', '-preset', PRESET, '-crf', String(CRF), '-maxrate', MAXRATE, '-bufsize', `${parseInt(MAXRATE) * 2}M`,
    '-pix_fmt', 'yuv420p', '-r', String(FPS), file],
  { cwd, stdio: ['pipe', 'inherit', 'inherit'] });
  const closed = new Promise(r => { ff.on('close', code => r(code)); ff.on('error', () => r(-1)); });
  ff.stdin.on('error', () => {});
  return { ff, closed };
}

const server = await serve();
const { port } = server.address();
process.on('exit', () => server.close());

// Eén beeldje uit de pagina, als bytes.
async function grab(page, t, type = 'image/jpeg', q = .92) {
  const url = await page.evaluate(([t, type, q]) => window.frame(t, type, q), [t, type, q]);
  return Buffer.from(url.slice(url.indexOf(',') + 1), 'base64');
}

if (STILL !== null) {
  const { browser, page } = await openPage(port);
  fs.writeFileSync(OUT, await grab(page, +STILL, OUT.endsWith('.png') ? 'image/png' : 'image/jpeg', .95));
  await browser.close(); server.close();
  console.log(`houtsnede: ${OUT}`);
  process.exit(0);
}

const TOTAL = Math.round(manifest.total * FPS), per = Math.ceil(TOTAL / WK), start = Date.now();
fs.mkdirSync(path.dirname(OUT), { recursive: true });
const segDir = fs.mkdtempSync(path.join(path.dirname(OUT), '.houtsnede-'));
let gedaan = 0;
try {
  await Promise.all([...Array(WK)].map(async (_, w) => {
    const a = w * per, b = Math.min(TOTAL, a + per);
    if (a >= b) return;
    const { browser, page } = await openPage(port);
    const { ff, closed } = ffmpeg(segDir, `deel-${w}.mp4`);
    for (let f = a; f < b; f++) {
      const buf = await grab(page, f / FPS);
      if (!ff.stdin.write(buf)) await new Promise(r => ff.stdin.once('drain', r));
      if (++gedaan % 480 === 0) {
        const s = (Date.now() - start) / 1000;
        console.log(`houtsnede: ${gedaan}/${TOTAL} beeldjes, ${s.toFixed(0)} s (nog ~${(s / gedaan * (TOTAL - gedaan) / 60).toFixed(0)} min)`);
      }
    }
    ff.stdin.end();
    const code = await closed;
    await browser.close(); browsers.delete(browser);
    if (code !== 0) throw new Error(`ffmpeg stopte met code ${code} bij werker ${w}`);
  }));
} catch (e) { await fail(String(e.message || e).split('\n')[0]); }

const delen = [...Array(WK).keys()].map(w => `deel-${w}.mp4`).filter(n => fs.existsSync(path.join(segDir, n)));
fs.writeFileSync(path.join(segDir, 'delen.txt'), delen.map(n => `file '${n}'\n`).join(''));
const code = await new Promise(r => {
  const ff = spawn(FFMPEG, ['-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', 'delen.txt', '-c', 'copy', OUT], { cwd: segDir, stdio: 'inherit' });
  ff.on('close', r); ff.on('error', () => r(-1));
});
fs.rmSync(segDir, { recursive: true, force: true });
server.close();
if (code !== 0) await fail('de stukken aan elkaar plakken mislukte');
console.log(`houtsnede: ${TOTAL} beeldjes in ${((Date.now() - start) / 60000).toFixed(1)} min → ${OUT}`);
