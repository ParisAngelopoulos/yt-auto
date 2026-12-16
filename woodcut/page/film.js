// Houtsnede: een lange video als een reeks houtsnedes.
//
// Elk beeld uit de video wordt in code tot een houtsnede: lichte delen worden
// brede witte sneden, donkere delen blijven zwart hout, en de sneden lopen met
// de vormen mee. Elke plaat snijdt zichzelf eerst uit (licht eerst, grof naar
// fijn), daarna beweegt de camera langzaam over de prent. De papieren rand
// blijft stil; daarin staat de tekst als boekdruk. Een nieuwe plaat binnen een
// hoofdstuk is een harde snede (een nieuwe afdruk, twee beeldjes verschoven);
// een nieuw hoofdstuk begint doordat het vel van de vorige prent wordt
// afgetrokken.
//
// De snijmotor (engine/, core/lib.js) en het aftrekken van het vel (trans.js)
// komen uit Lemo-Opuscar van LemoLab, MIT; drukker.js is afgeleid van hun
// engine/print.js. Zie ../LICENSE-lemo-opuscar.txt. De film staat in
// /work/manifest.json, geschreven door src/ytauto/video/woodcut.py.
import * as WC from './engine/index.js';
import { makePress } from './drukker.js';
import { curl, peelState } from './trans.js';
import { clamp, lerp, ss, eo } from '/core/lib.js';

const S = 1.15;                                   // de plaat is iets groter dan het venster, zodat de camera kan bewegen
// Liggend (lange video): de prent met onderaan een rand van 132 px voor de tekst.
// Staand (Short, manifest.size [1080, 1920]): de prent bovenaan in 4:5, de
// ondertitels groot in het papier eronder. Alles hangt aan layout().
let W = 1920, H = 1080, TS = 1;                   // TS: hoeveel groter de tekst is
let IMG = { x: 36, y: 36, w: 1848, h: 912 };
let WIN = [IMG.x, IMG.y, IMG.w, IMG.h];
let PW = Math.round(IMG.w * S), PH = Math.round(IMG.h * S);
let CUR, cur, TXT, txt, OUT, out;

function layout(size) {
  [W, H] = size || [1920, 1080];
  if (H > W) {
    // Staand (Short): de prent hoog in beeld en de tekst er direct onder, op
    // ~71 % van de hoogte, boven waar YouTube titel en knoppen over het beeld legt.
    const w = W - 96, h = Math.round(w * 1.2);
    IMG = { x: 48, y: Math.round(H * .05), w, h }; TS = 2;
  } else {
    IMG = { x: 36, y: 36, w: W - 72, h: H - 168 }; TS = 1;
  }
  WIN = [IMG.x, IMG.y, IMG.w, IMG.h];
  PW = Math.round(IMG.w * S); PH = Math.round(IMG.h * S);
  [CUR, cur] = WC.canvas(PW, PH);                 // de plaat terwijl er nog gesneden wordt
  [TXT, txt] = WC.canvas(W, H);                   // de tekst in de marge
  [OUT, out] = WC.canvas(W, H);                   // voor de beeldjes met het aftrekken
}
const PEEL = 1.6;                                 // seconden dat het aftrekken van het vel duurt
const KLEUR_MAX = .06;                            // hoogstens 6 % van de prent in kleur

let F = null, P = null;
const platen = new Map();                         // index → uitgesneden plaat
const vellen = new Map();                         // index → laatste afdruk (voor het aftrekken)
const op = { plaat: null, versie: -1, kleur: null, tekst: null };   // wat er nu in de pers ligt

export async function init() {
  F = await (await fetch('/work/manifest.json')).json();
  layout(F.size);
  P = makePress(W, H, PW, PH, { seed: F.seed ?? 7 });
  await Promise.all([
    document.fonts.load('400 42px "IM Fell English"'),
    document.fonts.load('400 42px "IM Fell English SC"'),
  ]);
}

export const duration = () => F.total;

function plateAt(t) {
  const L = F.plates;
  let lo = 0, hi = L.length - 1;
  while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (L[mid].t0 <= t) lo = mid; else hi = mid - 1; }
  return lo;
}

async function loadImage(src) {
  const im = new Image(); im.src = src; await im.decode(); return im;
}

// Waar het zwart en het wit van dit beeld liggen, zodat elk beeld het hele
// bereik van de sneden gebruikt, ook een donker of een flets beeld. De gamma
// tilt een donker beeld op, zodat de middentonen sneden krijgen en de prent
// niet bijna helemaal zwart blijft.
function levels(img) {
  const w = 160, h = Math.max(8, Math.round(160 * img.naturalHeight / img.naturalWidth));
  const [cv, g] = WC.canvas(w, h); g.drawImage(img, 0, 0, w, h);
  const d = g.getImageData(0, 0, w, h).data, L = [];
  for (let i = 0; i < d.length; i += 4) L.push((.2126 * d[i] + .7152 * d[i + 1] + .0722 * d[i + 2]) / 255);
  L.sort((a, b) => a - b);
  const q = f => L[Math.min(L.length - 1, Math.floor(f * L.length))];
  const black = clamp(q(.05) + .02, 0, .5), white = clamp(q(.97), black + .25, 1);
  const mid = clamp((q(.5) - black) / (white - black), .02, .98);
  const gamma = clamp(Math.log(.42) / Math.log(mid), .45, 1.25);
  return { black, white, gamma };
}

// De ene kleur: alleen waar het beeld warm, helder en verzadigd is (vuur, een
// lamp, goud), en nooit meer dan een klein deel van de prent. Een grijs beeld
// krijgt geen kleurplaat.
function colourPlate(img) {
  const [cv, g] = WC.canvas(PW, PH);
  const sw = img.naturalWidth, sh = img.naturalHeight, k = Math.max(PW / sw, PH / sh);
  g.drawImage(img, (PW - sw * k) / 2, (PH - sh * k) / 2, sw * k, sh * k);
  const id = g.getImageData(0, 0, PW, PH), d = id.data, n = PW * PH;
  const A = new Float32Array(n);
  let top = 0;
  for (let i = 0, j = 0; j < n; i += 4, j++) {
    const r = d[i] / 255, gg = d[i + 1] / 255, b = d[i + 2] / 255;
    const mx = Math.max(r, gg, b), mn = Math.min(r, gg, b), s = mx > 0 ? (mx - mn) / mx : 0;
    // warm: rood boven groen boven blauw, tint tussen rood-oranje en goud
    const tint = r > mn ? (gg - b) / (r - mn + 1e-6) : 0;
    const warm = r >= gg && gg >= b && tint > .12 && tint < .85 ? 1 : 0;
    // het helderste (de vlam zelf) telt iets zwaarder dan de gloed eromheen
    const a = warm * clamp((s - .45) / .25) * clamp((mx - .45) / .25) * (.5 + .5 * mx);
    A[j] = a; if (a > top) top = a;
  }
  if (top <= 0) return null;
  // Te veel kleur: alleen het sterkste deel houden. Is één vlak van gelijke
  // sterkte al te groot (een oranje lucht), dan blijft dat vlak, maar lichter.
  const B = 1024, hist = new Uint32Array(B), max = KLEUR_MAX * n;
  for (let j = 0; j < n; j++) if (A[j] > 0) hist[Math.min(B - 1, Math.floor(A[j] / top * B))]++;
  let v = B - 1, boven = 0;
  for (; v >= 0; v--) { if (boven + hist[v] > max) break; boven += hist[v]; }
  let cut = 0, licht = 1;
  if (v === B - 1) { cut = v / B * top; licht = max / hist[v]; }
  else if (v >= 0) cut = (v + 1) / B * top;
  let som = 0;
  for (let i = 3, j = 0; j < n; i += 4, j++) {
    const a = cut > 0 ? licht * top * clamp((A[j] - cut) / (top - cut + 1e-6)) : A[j];
    d[i - 3] = d[i - 2] = d[i - 1] = 0; d[i] = Math.round(a * 255); som += a;
  }
  if (som / n < .002) return null;
  g.putImageData(id, 0, 0);
  return cv;
}

async function plate(i) {
  if (platen.has(i)) return platen.get(i);
  for (const k of [...platen.keys()]) if (k < i - 1 || k > i + 1) platen.delete(k);
  const p = F.plates[i];
  if (p.title) {                                   // de titelpagina: een leeg vel, de tekst komt erbij
    const [done, dg] = WC.canvas(PW, PH);
    const b = { i, p, strokes: [], done, dg, next: 0, tot: -1, versie: 0, colour: null };
    reset(b);
    platen.set(i, b);
    return b;
  }
  const img = await loadImage('/work/' + p.img);
  const lv = levels(img);
  // Het snijden loopt van r0 tot r1 (seconden vanaf het begin van de prent). Ligt r1 voor nul,
  // dan is de prent al helemaal gesneden als hij in beeld komt.
  const r0 = p.r0 ?? 0, r1 = p.r1 ?? r0 + 3;
  const { strokes } = WC.woodcutFilter(img, {
    rect: [0, 0, PW, PH], res: 3, sp: (F.sp ?? 7) * S, black: lv.black, white: lv.white, gamma: lv.gamma * (F.gamma ?? 1),
    seed: p.seed ?? i + 3,
    reveal: { t0: r0, t1: r1, mode: p.mode || 'light', cx: (p.focus?.[0] ?? .5) * PW, cy: (p.focus?.[1] ?? .45) * PH, speed: 1500 },
  });
  strokes.sort((a, b) => (a.t0 + a.dur) - (b.t0 + b.dur));
  const [done, dg] = WC.canvas(PW, PH);
  const b = { i, p, strokes, done, dg, next: 0, tot: -1, versie: 0, colour: F.colour === false ? null : colourPlate(img) };
  reset(b);
  platen.set(i, b);
  return b;
}

function reset(b) {
  b.dg.setTransform(1, 0, 0, 1, 0, 0);
  b.dg.fillStyle = b.p.title ? '#fff' : '#000'; b.dg.fillRect(0, 0, PW, PH);   // wit = papier, zwart = inkt
  b.next = 0; b.tot = -1; b.versie++;
}

// Zet alle sneden die op tijd u klaar zijn in het vaste vel; geeft de sneden
// terug die nog bezig zijn.
function advance(b, u) {
  if (u < b.tot) reset(b);
  const S_ = b.strokes, klaar = [];
  while (b.next < S_.length && S_[b.next].t0 + S_[b.next].dur <= u) klaar.push(S_[b.next++]);
  if (klaar.length) { WC.drawStrokes(b.dg, klaar, { t: 1e9, color: '#fff' }); b.versie++; }
  b.tot = u;
  const bezig = [];
  for (let k = b.next; k < S_.length; k++) if (S_[k].t0 <= u) bezig.push(S_[k]);
  return bezig;
}

// De camera beweegt over de prent; de papieren rand staat stil.
function camera(p, u, dur) {
  const fx = (p.focus?.[0] ?? .5) * PW, fy = (p.focus?.[1] ?? .45) * PH;
  const k = ss(clamp(u / Math.max(1, dur)));
  let z, cx, cy;
  switch (p.cam) {
    case 'pull': { const e = eo(clamp(u / Math.min(dur, 9))); z = lerp(S, 1, e); cx = lerp(fx, PW / 2, e); cy = lerp(fy, PH / 2, e); break; }
    case 'pan-l': case 'pan-r': {
      z = 1.1; const d = (PW - PW / z) / 2 * .92 * (p.cam === 'pan-l' ? 1 : -1);
      cx = PW / 2 + d * (1 - 2 * k); cy = lerp(PH / 2, fy, .3); break;
    }
    case 'locked': z = 1.03; cx = PW / 2; cy = PH / 2; break;
    case 'drift': {                                            // langzaam schuin, een beetje dichterbij
      const r = (p.seed ?? 1) % 4, sx = r & 1 ? 1 : -1, sy = r & 2 ? 1 : -1;
      z = lerp(1.05, 1.1, k); cx = PW / 2 + sx * PW * .035 * (2 * k - 1); cy = lerp(PH / 2, fy, .25) + sy * PH * .03 * (2 * k - 1); break;
    }
    default: z = lerp(1, 1.1, k); cx = lerp(PW / 2, fx, k); cy = lerp(PH / 2, fy, k);   // push
  }
  const vw = PW / z, vh = PH / z;
  return { z, cx: clamp(cx, vw / 2, PW - vw / 2), cy: clamp(cy, vh / 2, PH - vh / 2) };
}

// Zet plaat i op lokale tijd u in de pers en geeft terug hoe hij gedrukt wordt.
async function compose(i, u) {
  const b = await plate(i), p = b.p, dur = p.t1 - p.t0;
  const bezig = advance(b, u);
  if (bezig.length) {                                          // er wordt nog gesneden
    cur.setTransform(1, 0, 0, 1, 0, 0); cur.drawImage(b.done, 0, 0);
    WC.drawStrokes(cur, bezig, { t: u, color: '#fff' });
    P.plate(CUR); op.plaat = i; op.versie = -1;
  } else if (op.plaat !== i || op.versie !== b.versie) {
    P.plate(b.done); op.plaat = i; op.versie = b.versie;
  }
  if (op.kleur !== i) { P.colour(b.colour); op.kleur = i; }
  const cam = camera(p, u, dur), k = IMG.w * cam.z / PW;       // schaal: het venster ziet PW / z van de plaat
  let jx = 0, jy = 0;
  if (p.enter === 'cut') {                                     // een nieuwe afdruk: twee beeldjes verschoven
    const f = Math.floor(u * (F.fps ?? 24));
    if (f === 0) { jx = 5; jy = -3; } else if (f === 1) { jx = -2; jy = 1; }
  }
  const tx = IMG.x + jx - (cam.cx - PW / cam.z / 2) * k, ty = IMG.y + jy - (cam.cy - PH / cam.z / 2) * k;
  return { inkSeed: p.ink ?? i + 1, win: WIN, cam: [tx, ty, k], glow: flicker(u, p.seed ?? i) };
}

// Vuur en lampen leven: de koperplaat flakkert zacht, per prent in een eigen ritme.
function flicker(u, s) {
  const a = s * 1.7, b = s * 2.9, c = s * 4.3;
  const g = .84 + .08 * Math.sin(2 * Math.PI * 1.1 * u + a) + .05 * Math.sin(2 * Math.PI * 2.7 * u + b)
          + .03 * Math.sin(2 * Math.PI * 6.1 * u + c);
  return Math.min(1, Math.max(.6, g));
}

// Tekst in de onderrand: wordt mee gedrukt, als inkt. Met `bord` (de quiz)
// ligt er ook een kaartje met de antwoorden op het onderste deel van de prent.
function margin(tekst, bord = null) {
  const sleutel = (tekst ? `${tekst.sc ? 1 : 0}|${tekst.text}` : '') + (bord ? `|bord${bord.key}` : '');
  if (op.tekst === sleutel) return;
  txt.setTransform(1, 0, 0, 1, 0, 0); txt.clearRect(0, 0, W, H);
  if (bord) card(bord);
  if (tekst) {
    const { text, sc } = tekst;
    const font = px => sc ? `400 ${px}px "IM Fell English SC"` : `400 ${px}px "IM Fell English"`;
    txt.textAlign = 'center'; txt.textBaseline = 'middle';
    let px = Math.round((sc ? 44 : 48) * TS);                 // ondertitels zo groot dat ze op een telefoon te lezen zijn
    txt.font = font(px); txt.letterSpacing = sc ? '7px' : '0px';
    const max = IMG.w - 80, w = txt.measureText(text).width;
    if (w > max) { px = Math.floor(px * max / w); txt.font = font(px); }
    txt.fillStyle = '#000';
    // staand: direct onder de prent; liggend: midden in de rand
    const y = H > W ? IMG.y + IMG.h + px * .95 : IMG.y + IMG.h + (H - IMG.y - IMG.h) / 2 + 2;
    txt.fillText(text, W / 2, y);
  }
  P.text(TXT); op.tekst = sleutel;
}

// Het kaartje van de quiz: wit papier met een dubbele rand, per regel een
// letter in kleinkapitalen en het antwoord. Na de onthulling krijgen de
// verkeerde antwoorden een streep en staat er een kader om het goede.
function card({ b, n, open }) {
  const fs = px => `400 ${px}px "IM Fell English"`, sc = px => `400 ${px}px "IM Fell English SC"`;
  const rand = Math.round(24 * TS), pad = Math.round(26 * TS);
  const kx = IMG.x + rand, kb = IMG.w - 2 * rand;
  const px = Math.round(34 * TS), letter = px * 1.5;        // zo groot als de ondertitels bijna
  const lx = kx + pad, tx = lx + letter, max = kx + kb - pad - tx;
  txt.font = fs(px); txt.letterSpacing = '0px';
  // Elk antwoord op hooguit twee regels; het kaartje is meteen zo hoog als het wordt.
  const delen = b.lines.map(r => {
    const woorden = r.text.split(/\s+/); const uit = [''];
    for (const w of woorden) {
      const proef = uit[uit.length - 1] ? `${uit[uit.length - 1]} ${w}` : w;
      if (txt.measureText(proef).width <= max || !uit[uit.length - 1]) uit[uit.length - 1] = proef;
      else uit.push(w);
    }
    return uit;
  });
  const regel = Math.round(px * 1.2), tussen = Math.round(px * .45);
  const kh = delen.reduce((h, d) => h + d.length * regel, 0) + tussen * (delen.length - 1) + 2 * pad;
  const ky = IMG.y + IMG.h - rand - kh;
  txt.fillStyle = '#fff'; txt.fillRect(kx, ky, kb, kh);
  txt.strokeStyle = '#000'; txt.lineWidth = Math.max(2, 2 * TS);
  txt.strokeRect(kx + 3 * TS, ky + 3 * TS, kb - 6 * TS, kh - 6 * TS);
  txt.lineWidth = Math.max(1, TS);
  txt.strokeRect(kx + 9 * TS, ky + 9 * TS, kb - 18 * TS, kh - 18 * TS);
  txt.fillStyle = '#000'; txt.textBaseline = 'middle'; txt.textAlign = 'left';
  let y = ky + pad;
  b.lines.forEach((r, i) => {
    const d = delen[i], hoog = d.length * regel;
    if (i < n) {
      txt.font = sc(Math.round(px * 1.1)); txt.fillText(`${r.letter}.`, lx, y + regel / 2);
      txt.font = fs(px);
      d.forEach((tekst, k) => txt.fillText(tekst, tx, y + regel * k + regel / 2));
      if (open) {
        const w = Math.max(...d.map(t => txt.measureText(t).width));
        if (r.letter === b.answer) {
          txt.lineWidth = Math.max(2, 2.5 * TS);
          txt.strokeRect(lx - px * .3, y - px * .12, tx - lx + w + px * .6, hoog + px * .24);
        } else {
          d.forEach((t, k) => {                    // een streep door het verkeerde antwoord
            const x0 = k ? tx - px * .1 : lx - px * .1;
            txt.fillRect(x0, y + regel * k + regel / 2 - 1.5 * TS, tx + txt.measureText(t).width + px * .1 - x0, 3 * TS);
          });
        }
      }
    }
    y += hoog + tussen;
  });
}

function boardAt(t) {
  for (const b of F.boards || []) if (t >= b.t0 && t < b.t1) {
    const n = b.lines.filter(r => t >= r.t0).length;
    const open = b.reveal != null && t >= b.reveal;
    return { b, n, open, key: `${b.t0}|${n}|${open ? 1 : 0}` };
  }
  return null;
}

// De titelpagina, zoals in een oud volksboek: de naam van het verhaal groot in
// kleinkapitalen (een lange naam op twee regels), een lijn met een ruitje, en
// eronder waar het verhaal vandaan komt. Wordt gedrukt zoals de rest.
function titlePage(titel, i) {
  const sleutel = `titel|${i}`;
  if (op.tekst === sleutel) return;
  txt.setTransform(1, 0, 0, 1, 0, 0); txt.clearRect(0, 0, W, H);
  txt.textAlign = 'center'; txt.textBaseline = 'alphabetic'; txt.fillStyle = '#000';
  const mx = W / 2, max = IMG.w - 280;
  const kop = px => `400 ${px}px "IM Fell English SC"`;
  const woorden = String(titel.text || '').split(/\s+/).filter(Boolean);
  let px = 136;
  txt.font = kop(px); txt.letterSpacing = '10px';
  let regels = [woorden.join(' ')];
  if (woorden.length > 1 && txt.measureText(regels[0]).width > max) {
    let beste = null;                              // twee regels, zo gelijk mogelijk
    for (let k = 1; k < woorden.length; k++) {
      const r = [woorden.slice(0, k).join(' '), woorden.slice(k).join(' ')];
      const w = Math.max(...r.map(x => txt.measureText(x).width));
      if (!beste || w < beste.w) beste = { w, r };
    }
    regels = beste.r;
  }
  const breedst = () => Math.max(...regels.map(r => txt.measureText(r).width));
  while (px > 48 && breedst() > max) { px -= 4; txt.font = kop(px); }
  const sub = String(titel.sub || '').trim();
  let sp = 50;
  const klein = sp => `400 ${sp}px "IM Fell English"`;
  if (sub) {
    txt.font = klein(sp); txt.letterSpacing = '1px';
    while (sp > 26 && txt.measureText(sub).width > max) { sp -= 2; txt.font = klein(sp); }
  }
  // Hoe hoog het geheel is, zodat het in het midden van de prent staat.
  const regel = px * 1.08, lijn = px * .42 + 30, onder = sub ? 40 + sp : 0;
  const hoog = px * .72 + regel * (regels.length - 1) + lijn + onder;
  let y = IMG.y + (IMG.h - hoog) / 2 + px * .72;
  txt.font = kop(px); txt.letterSpacing = '10px';
  for (const r of regels) { txt.fillText(r, mx, y); y += regel; }
  y += lijn - regel;
  txt.fillRect(mx - 170, y - 1.5, 140, 3); txt.fillRect(mx + 30, y - 1.5, 140, 3);
  txt.save(); txt.translate(mx, y); txt.rotate(Math.PI / 4); txt.fillRect(-8, -8, 16, 16); txt.restore();
  if (sub) { txt.font = klein(sp); txt.letterSpacing = '1px'; txt.fillText(sub, mx, y + 40 + sp * .72); }
  P.text(TXT); op.tekst = sleutel;
}

function textAt(t) {
  const pick = (L, sc) => {
    for (const s of L || []) if (t >= s.t0 && t < s.t1) {
      const a = Math.min(clamp((t - s.t0) / .1), clamp((s.t1 - t) / .15));
      return { text: s.text, a, sc };
    }
    return null;
  };
  return pick(F.titles, true) || pick(F.captions, false);
}

// De laatste afdruk van plaat i, zonder tekst: het vel dat wordt afgetrokken.
async function lastSheet(i) {
  if (vellen.has(i)) return vellen.get(i);
  vellen.clear();
  const p = F.plates[i];
  const druk = await compose(i, p.t1 - p.t0);
  if (p.title) titlePage(p.title, i);              // de titelpagina neemt zijn tekst mee
  const beeld = P.print({ ...druk, textA: p.title ? 1 : 0 });
  const [up, ug] = WC.canvas(W, H); ug.drawImage(beeld, 0, 0);
  // de achterkant: papier met de inkt er spiegelverkeerd en flauw doorheen
  const [down, dg] = WC.canvas(W, H);
  dg.fillStyle = '#E4DAC6'; dg.fillRect(0, 0, W, H);
  dg.globalAlpha = .13; dg.globalCompositeOperation = 'multiply';
  dg.setTransform(-1, 0, 0, 1, W, 0); dg.drawImage(up, 0, 0);
  const vel = { up, down };
  vellen.set(i, vel);
  return vel;
}

// Eén beeldje als data-URL (JPEG of PNG).
export async function frame(t, type = 'image/jpeg', q = .92) {
  t = clamp(t, 0, F.total - 1e-3);
  const i = plateAt(t), p = F.plates[i], u = t - p.t0;
  const afpellen = p.enter === 'peel' && i > 0 && u < PEEL;
  const vel = afpellen ? await lastSheet(i - 1) : null;
  const druk = await compose(i, u);
  let dekking = 1;
  if (p.title) titlePage(p.title, i);
  else {
    const tekst = textAt(t), bord = boardAt(t);
    margin(tekst, bord);
    dekking = bord ? 1 : tekst ? tekst.a : 0;      // met het kaartje: geen vervagen, anders knippert het
  }
  const beeld = P.print({ ...druk, textA: dekking });
  if (!vel) return beeld.toDataURL(type, q);
  out.setTransform(1, 0, 0, 1, 0, 0); out.globalAlpha = 1; out.globalCompositeOperation = 'source-over';
  out.drawImage(beeld, 0, 0);
  const st = peelState(u / PEEL);
  curl(out, vel.up, vel.down, st.xf, st.r);
  return OUT.toDataURL(type, q);
}
