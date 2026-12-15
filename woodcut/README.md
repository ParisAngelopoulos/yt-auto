# Houtsnede

Maakt van een lange video een reeks houtsnedes. Elk geschilderd beeld wordt in
code tot een houtsnede: lichte delen worden brede witte sneden, donkere delen
blijven zwart hout, en de sneden lopen met de vormen mee. De prent wordt
gedrukt op papier, met rafelige snijranden, ongelijke inkt en hooguit één
kleur (koper, alleen waar vuur of een lamp brandt). In de papieren rand staan
de ondertitels, in IM Fell English.

- Het eerste beeld snijdt zichzelf helemaal uit, licht eerst, grof naar fijn.
- Een nieuw beeld binnen een hoofdstuk is een harde snede: een nieuwe afdruk,
  twee beeldjes verschoven, de rest van de sneden volgt in twee seconden.
- Een nieuw hoofdstuk: het vel van de vorige prent wordt afgetrokken, en de
  titel van het hoofdstuk staat even in de rand (I · …, II · …).
- De naam van het verhaal krijgt een eigen titelpagina, zoals in een oud
  volksboek: groot in kleinkapitalen, met eronder waar het vandaan komt.
  Daarna slaat de bladzijde om.
- De camera beweegt langzaam over de prent (naar achteren aan het begin van
  een hoofdstuk, daarna wisselend inzoomen en schuiven).

Python (`src/ytauto/video/woodcut.py`) schrijft de film in een werkmap:
`manifest.json` met de prenten, titels en ondertitels, en de beelden in
`plates/`. Daarna maakt `render.mjs` er een video van:

```bash
npm ci --prefix woodcut
node woodcut/render.mjs <werkmap> uit.mp4 --workers 4
node woodcut/render.mjs <werkmap> beeld.png --still 12.5
```

Elke werker opent een eigen headless Chrome met `page/`, laat die beeldje
voor beeldje drukken en geeft de JPEG's aan een eigen ffmpeg; de stukken
worden daarna zonder opnieuw te coderen aan elkaar geplakt. Zonder GPU (zoals
op GitHub) tekent WebGL met SwiftShader. Chrome: `WOODCUT_CHROME=/pad`, anders
zoekt yt-auto `/usr/bin/google-chrome`. Op een snelle machine met vier kernen
gaat het met zo'n 20 beeldjes per seconde; op GitHub met zo'n 8: een video van
twaalf minuten (17.339 beeldjes) duurde daar 37 minuten.

yt-auto houdt de renderer in de gaten: meldt hij `stall_minutes` (8) lang niets
(normaal elke minuut een regel), of duurt hij langer dan `timeout_minutes`
(65), dan stopt yt-auto hem, met de Chrome's en ffmpeg's die erbij horen, en
wordt het de gewone video.

Zelf kijken in een browser kan ook: serveer `page/` op `/`, de werkmap op
`/work/` en `assets/fonts/` op `/fonts/`, en open `/index.html?t=12.5`.

## Herkomst

De snij- en drukmotor komt uit [Lemo-Opuscar](https://github.com/lemomo-ai/lemo-opuscar)
van Lemomo (LemoLab), MIT; zie `LICENSE-lemo-opuscar.txt` voor welke bestanden
en wat er veranderd is. Uit hun documentatie (CC BY-NC) is niets overgenomen.
De lettertypen IM Fell English en IM Fell English SC staan in `assets/fonts/`
(SIL Open Font License, zie `OFL-IMFell.txt`).
