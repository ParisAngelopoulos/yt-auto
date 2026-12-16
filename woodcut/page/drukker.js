// De drukpers van de houtsnede, snel genoeg voor een hele lange video.
//
// Afgeleid van engine/print.js uit Lemo-Opuscar (LemoLab, MIT; zie ../LICENSE-lemo-opuscar.txt).
// Het beeld is hetzelfde: zwarte inkt op vergé-papier, rafelige snijranden, ongelijke inkt,
// houtnerf, plekjes waar de inkt niet pakte, een kleurplaat die net naast de zwarte ligt.
// Wat anders is:
//   1. de ruis (papier, inkt, rafelrand) hangt niet van de tijd af. Die wordt per afdruk één
//      keer in twee texturen gebakken, in plaats van elk beeldje per pixel opnieuw berekend;
//   2. snijmasker en kleurplaat komen in plaatcoördinaten binnen en de camera is een uniform.
//      Na het uitsnijden hoeft er per beeldje dus niets meer naar de GPU;
//   3. de tekst in de marge is een eigen textuur, met de dekking als uniform.
// Alleen de afdruk op papier; het geïnkte blok uit print.js zit er niet in.

const VS = `#version 300 es
in vec2 p; void main(){ gl_Position = vec4(p,0.,1.); }`;

const RUIS = `#version 300 es
precision highp float;
uniform vec2 R; uniform float seed, inkSeed, edge, grainAng, which;
out vec4 o;
float h21(vec2 p){ p = fract(p*vec2(123.34, 456.21)); p += dot(p, p+45.32); return fract(p.x*p.y); }
float vn(vec2 p){ vec2 i=floor(p), f=fract(p); f=f*f*(3.-2.*f); return mix(mix(h21(i),h21(i+vec2(1,0)),f.x), mix(h21(i+vec2(0,1)),h21(i+vec2(1,1)),f.x), f.y); }
float fbm(vec2 p){ float s=0., a=.5; for(int i=0;i<4;i++){ s+=a*vn(p); p=p*2.03+17.1; a*=.5; } return s; }
mat2 rot(float a){ float c=cos(a), s=sin(a); return mat2(c,-s,s,c); }
void main(){
  vec2 px = vec2(gl_FragCoord.x, R.y - gl_FragCoord.y);
  vec2 sp = px + seed*97., ip = px + inkSeed*131.;
  if (which < .5) {
    vec2 d = (vec2(vn(ip*.33), vn(ip*.33+19.7)) - .5) * 2.6 * edge + (vec2(vn(ip*1.3+5.), vn(ip*1.3+9.)) - .5) * 1.1 * edge;
    float th = .5 + (vn(ip*.7+3.) - .5) * .34 * edge;
    float cloud = fbm(sp*.0035) - .5, fib = vn(rot(.35)*sp*vec2(.9,.035)) + vn(rot(-.8)*sp*vec2(.7,.03)) - 1.;
    float pk = 1. + .05*cloud + .022*fib + .018*(h21(sp)-.5);
    o = vec4(clamp(d / 4. + .5, 0., 1.), th, clamp((pk - .9) / .2, 0., 1.));
  } else {
    float mott = (.8 + .28*fbm(ip*.02+4.)) * (1. - .35*smoothstep(.6,.9, vn(ip*.25+2.)));
    vec2 gp = rot(grainAng) * ip;
    float dens = .965 + .035*(fbm(ip*.004)-.5)*2.;
    dens -= .045 * smoothstep(.62, .9, vn(gp*vec2(.0035, .7)));                   // houtnerf
    dens -= .55 * smoothstep(.84, .92, vn(ip*.5)) * smoothstep(.4, .8, fbm(ip*.007)); // inkt die niet pakte
    o = vec4(clamp(mott / 1.2, 0., 1.), clamp(dens, 0., 1.), 0., 1.);
  }
}`;

const DRUK = `#version 300 es
precision highp float;
uniform sampler2D N1, N2, P, Q, T;
uniform vec2 R, PS, reg;
uniform vec4 win;            // het venster van de prent: x, y, b, h in px, y van boven
uniform vec3 cam;            // plaatpixel = (px - cam.xy) / cam.z
uniform float plateAmt, inkAmt, textA, hasQ;
uniform vec3 paperC, inkC, plateC;
out vec4 o;
bool binnen(vec2 q){ return q.x >= win.x && q.y >= win.y && q.x <= win.x + win.z && q.y <= win.y + win.w; }
void main(){
  ivec2 fc = ivec2(gl_FragCoord.xy);
  vec4 n1 = texelFetch(N1, fc, 0), n2 = texelFetch(N2, fc, 0);
  vec2 px = vec2(gl_FragCoord.x, R.y - gl_FragCoord.y);
  vec2 d = (n1.xy - .5) * 4.;
  vec2 q = px + d;
  float m = binnen(q) ? texture(P, (q - cam.xy) / cam.z / PS).r : 1.;   // buiten het venster: papier
  // De teksttextuur: alfa = er staat iets; rood = wit papier (een kaartje op de
  // prent, zoals bij de quiz), zwart = inkt.
  vec4 tt = texture(T, q / R);
  float ta = tt.a * textA;
  m = mix(m, 1., ta * tt.r);                                              // het kaartje is papier
  m = min(m, 1. - ta * (1. - tt.r));                                      // de tekst is inkt
  float th = n1.z;
  float ink = 1. - smoothstep(th - .1, th + .1, m);
  vec3 paper = paperC * (n1.w * .2 + .9);
  vec2 qc = px - reg;
  float c = (hasQ > .5 && binnen(qc)) ? texture(Q, (qc - cam.xy) / cam.z / PS).a : 0.;
  c *= 1. - ta * tt.r;                                                    // geen kleur op het kaartje
  float cm = clamp(c * n2.x * 1.2 * plateAmt, 0., 1.);
  vec3 base = mix(paper, paper * plateC / paperC, cm);
  float dens = clamp(n2.y * inkAmt, 0., 1.);
  vec3 inkT = inkC * mix(vec3(1.), plateC / paperC, .18 * cm);          // zwart over de kleur: warm zwart
  o = vec4(mix(base, inkT, ink * dens), 1.);
}`;

const hex = s => { const n = parseInt(s.slice(1), 16); return [(n >> 16 & 255) / 255, (n >> 8 & 255) / 255, (n & 255) / 255]; };

export function makePress(W, H, PW, PH, o = {}) {
  const cv = document.createElement('canvas'); cv.width = W; cv.height = H;
  const gl = cv.getContext('webgl2', { preserveDrawingBuffer: true, antialias: false, premultipliedAlpha: false });
  if (!gl) throw new Error('webgl2 niet beschikbaar');
  const sh = (t, s) => { const x = gl.createShader(t); gl.shaderSource(x, s); gl.compileShader(x); if (!gl.getShaderParameter(x, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(x)); return x; };
  const program = fs => {
    const pr = gl.createProgram(); gl.attachShader(pr, sh(gl.VERTEX_SHADER, VS)); gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, fs)); gl.linkProgram(pr);
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(pr));
    return pr;
  };
  const ruis = program(RUIS), druk = program(DRUK);
  const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  for (const pr of [ruis, druk]) { const loc = gl.getAttribLocation(pr, 'p'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0); }

  const texture = (filter, w, h) => {
    const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, filter); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, filter);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    if (w) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
    return t;
  };
  const tP = texture(gl.LINEAR), tQ = texture(gl.LINEAR), tT = texture(gl.LINEAR);
  const leeg = document.createElement('canvas'); leeg.width = 4; leeg.height = 4;
  const upload = (t, bron) => {
    gl.bindTexture(gl.TEXTURE_2D, t); gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, bron);
  };
  upload(tQ, leeg); upload(tT, leeg);

  // De gebakken ruis per afdruk (inkSeed); de laatste twee blijven bewaard, zodat het aftrekken
  // van het vorige vel niet steeds opnieuw hoeft te bakken.
  const seed = o.seed ?? 7, edge = o.edge ?? 1, grainAng = o.grainAng ?? 0;
  const gebakken = new Map();
  const fb = gl.createFramebuffer();
  function bak(inkSeed) {
    if (gebakken.has(inkSeed)) return gebakken.get(inkSeed);
    if (gebakken.size >= 2) { const [k, v] = gebakken.entries().next().value; gl.deleteTexture(v[0]); gl.deleteTexture(v[1]); gebakken.delete(k); }
    gl.useProgram(ruis);
    const U = n => gl.getUniformLocation(ruis, n);
    gl.uniform2f(U('R'), W, H); gl.uniform1f(U('seed'), seed); gl.uniform1f(U('inkSeed'), inkSeed);
    gl.uniform1f(U('edge'), edge); gl.uniform1f(U('grainAng'), grainAng);
    const paar = [0, 1].map(which => {
      const t = texture(gl.NEAREST, W, H);
      gl.bindFramebuffer(gl.FRAMEBUFFER, fb);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
      gl.viewport(0, 0, W, H); gl.uniform1f(U('which'), which);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      return t;
    });
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gebakken.set(inkSeed, paar);
    return paar;
  }

  gl.useProgram(druk);
  const D = n => gl.getUniformLocation(druk, n);
  gl.uniform1i(D('N1'), 0); gl.uniform1i(D('N2'), 1); gl.uniform1i(D('P'), 2); gl.uniform1i(D('Q'), 3); gl.uniform1i(D('T'), 4);
  gl.uniform2f(D('R'), W, H); gl.uniform2f(D('PS'), PW, PH); gl.uniform2f(D('reg'), ...(o.reg || [3, 2]));
  gl.uniform1f(D('plateAmt'), o.plateAmt ?? 1); gl.uniform1f(D('inkAmt'), o.inkAmt ?? 1);
  gl.uniform3f(D('paperC'), ...hex(o.paper || '#EFE8D8')); gl.uniform3f(D('inkC'), ...hex(o.ink || '#111111'));
  gl.uniform3f(D('plateC'), ...hex(o.plate || '#C8502A'));
  let heeftKleur = 0;

  return {
    canvas: cv,
    plate(mask) { upload(tP, mask); },                                 // snijmasker, PW x PH, wit = gesneden
    colour(plaat) { upload(tQ, plaat || leeg); heeftKleur = plaat ? 1 : 0; },   // alfa = dekking, of null
    text(canvas) { upload(tT, canvas || leeg); },                      // W x H, alfa = inkt (wit = papier)
    // win: [x, y, b, h] van het venster; cam: [tx, ty, k] (plaatpixel = (px - t) / k)
    print({ inkSeed = 1, win, cam, textA = 0, glow = 1 }) {
      const [n1, n2] = bak(inkSeed);
      gl.useProgram(druk);
      gl.uniform4f(D('win'), ...win); gl.uniform3f(D('cam'), ...cam);
      gl.uniform1f(D('textA'), textA); gl.uniform1f(D('hasQ'), heeftKleur);
      gl.uniform1f(D('plateAmt'), (o.plateAmt ?? 1) * glow);          // het vuur flakkert
      const bind = (u, t) => { gl.activeTexture(gl.TEXTURE0 + u); gl.bindTexture(gl.TEXTURE_2D, t); };
      bind(0, n1); bind(1, n2); bind(2, tP); bind(3, tQ); bind(4, tT);
      gl.viewport(0, 0, W, H);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      return cv;
    },
  };
}
