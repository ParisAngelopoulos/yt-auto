# yt-auto

Volautomatische productie van video's met volksverhalen, mythen en sagen.
Een verhaal wordt gekozen en herteld, een stem vertelt het voor, de
landschappen worden getekend, en YouTube krijgt de video binnen.

**Alles werkt gratis.** Zonder sleutels schrijft de ingebouwde verteller het
verhaal en spreekt Kokoro het in — allebei op je eigen computer, zonder
account, zonder limiet. Een sleutel koopt kwaliteit, geen werking: met Claude
worden de verhalen beter bedacht en met ElevenLabs klinkt de verteller nog natuurlijker.
Zie [Gratis draaien](#gratis-draaien).

De pipeline kan twee niches aan. Welke er draait staat in één regel
(`channel.format` in `config/channel.yaml`):

| | |
|---|---|
| `folklore` | volksverhalen over gelaagde silhouetlandschappen — **nu actief** |
| `kids` | educatieve video's voor peuters met getekende figuren |

Jij hebt twee knoppen. Of nul, als je hem op de planner zet.

```
   ┌─ Stap 1 ──────────────┐        ┌─ Stap 2 ──────────────┐
   │  Schrijf het script   │  ───►  │   Maak de video       │
   │  hij bedenkt alles    │        │  beeld + stem + muziek│
   └───────────────────────┘        └───────────────────────┘
              │                                │
       jij leest het mee              mp4 + thumbnail, klaar
```

Of één knop, als je een Short wilt: die schrijft en rendert in één keer.

---

## Beginnen

De studio draait op je eigen computer. Er is geen website om naartoe te gaan:
je haalt het project één keer binnen en start het daarna met een dubbelklik.

### Snelste weg (macOS en Linux)

Plak deze regel in Terminal. Hij haalt alles op, installeert zichzelf en opent
de pagina:

```bash
git clone https://github.com/ParisAngelopoulos/yt-auto.git && cd yt-auto && ./start.command
```

De volgende keer hoef je alleen nog te dubbelklikken op `start.command`.

Liever klikken dan typen, of zit je op Windows? Dan de weg hieronder.

### 1. Het project downloaden

Ga naar de repository, klik op de groene knop **Code**, dan **Download ZIP**.
Pak het uit en open de map.

### 2. Python (alleen op Windows)

macOS heeft Python al. Op Windows haal je het eenmalig op bij
[python.org/downloads](https://www.python.org/downloads/). Zet bij het
installeren een vinkje bij **Add Python to PATH**, anders vindt Windows het niet.

**ffmpeg hoef je niet te installeren.** Dat komt automatisch mee.

### 3. Starten

| | |
|---|---|
| **macOS** | **rechtermuisknop** op `start.command` → **Open** → nog een keer **Open** |
| **Windows** | dubbelklik `start.bat` |
| **Linux** | dubbelklik `start.command`, of `./start.command` in een terminal |

Die rechtermuisknop op de Mac is alleen de eerste keer nodig. macOS blokkeert
gedownloade startbestanden bij een gewone dubbelklik, met de melding dat het
van een onbekende ontwikkelaar komt. Via rechtermuisknop → Open krijg je een
knop om het toch te openen. Daarna werkt dubbelklikken gewoon.

De eerste keer installeert hij zichzelf; dat duurt een paar minuten. Daarna
opent je browser binnen een paar seconden vanzelf op
<http://127.0.0.1:8765>.

Het zwarte venster dat erbij opent mag open blijven staan. Sluiten stopt de
studio. De volgende keer: weer dubbelklikken.

### 4. Meteen proberen

Klik op **Schrijf het script** en daarna op **Maak de video**. Je hoeft niets
in te vullen en er wordt niets afgeschreven: de ingebouwde verteller schrijft
het verhaal en Kokoro spreekt het in. Wat eruit komt is een complete video die
je kunt uploaden.

Bovenaan de pagina staat in één regel wie er schrijft, wie er inspreekt en of
dat iets kost.

Liever de opdrachtregel? `ytauto panel` doet hetzelfde.

---

## Gratis draaien

Er zijn twee dingen die bij dit soort projecten normaal geld kosten: iemand
die het script schrijft en iemand die het voorleest. Hier kan allebei
gratis, en dat is de stand waarin de studio wordt geleverd.

### Het script

`script.provider` in `config/channel.yaml` staat op `auto`. Dat betekent: pak
het beste dat beschikbaar is, en eindig altijd bij iets dat werkt.

| | | |
|---|---|---|
| `local` | **gratis** | de ingebouwde verteller. Acht tradities, zes verhaalvormen, en per verhaal andere mensen, plekken en wezens. Raakt niet op. |
| `ollama` | **gratis** | een taalmodel op je eigen computer via [ollama.com](https://ollama.com). Meer variatie dan de ingebouwde verteller. |
| `claude` | ± €0,15 per script | bedenkt zelf het onderwerp en schrijft het helemaal zelf. Het beste resultaat. |

De ingebouwde verteller stelt verhalen samen uit vaste vormen — een afspraak
bij het water, een geschenk met één voorwaarde, een weg waar je na donker
niet hoort te lopen — en vult die met de namen, plekken en wezens van een
traditie. Ze zijn correct, ze zijn lang genoeg en ze zijn van jou. Wat hij
niet kan is verrassen: wie er twintig achter elkaar bekijkt, ziet het patroon.

Wil je gratis én meer variatie, zet er dan Ollama naast:

```bash
ollama pull qwen2.5:14b      # eenmalig, een paar GB
```

Meer heb je niet te doen; de studio ziet het vanzelf. Draait Ollama niet, dan
schrijft de ingebouwde verteller het verhaal en merk je er niets van.

Keurt de veiligheidscontrole een script van Claude af (meestal om één woord of
zin), dan krijgt Claude de reden te horen en één herkansing. Pas als ook die
wordt afgekeurd, neemt de ingebouwde verteller het over.

**Een lange video wordt gezocht, een Short komt voorbij.** Een Short toont
YouTube zelf in de feed; daar werken een titel met een haak en een verhaal dat
weinig mensen kennen. Een lange video op een klein kanaal wordt vooral gevonden
doordat iemand ernaar zoekt, en mensen zoeken op een naam. Daarom kiest Claude
voor een lange video sinds 15-12-2026 een onderwerp waar mensen naar zoeken (een
bekend verhaal, figuur, wezen, plek of gebeurtenis, en wat bij de tijd van het
jaar past: in december winterfolklore), en begint de titel met die naam:
"Koschei the Deathless: The Prisoner Who Begged for Water" in plaats van "He
Gave Three Buckets of Water to a Chained Prisoner". De haak staat op de
thumbnail. De lange video's zijn sindsdien half volksverhalen, half
waargebeurde mysteries (`genres` → `video` in `config/channel.yaml`).

### Eerst lezen: de scriptproef

Wil je weten wat een andere opdracht of een ander model oplevert voordat het
live gaat, laat Claude dan alleen scripts schrijven:

```bash
ytauto scriptproef "short: King Labraid's horse's ears | video: Godfather Death | short"
ytauto scriptproef "short folklore high | short mystery"
```

Elk onderdeel begint met `short` of `video`, met daarachter desgewenst een soort
(`folklore`, `mystery`, `facts`) en een effort-niveau (`low` tot `max`), en na de
dubbele punt een wens voor het verhaal. Er wordt niets ingesproken, gemaakt of
opgeslagen; de scripts staan daarna in `out/scriptproef/`, met per script wat
het kostte. In GitHub doet de workflow hetzelfde met `soort: scriptproef` en
het veld *scripts*; de scripts staan dan als artefact *scriptproef* bij de run.
Een Short kost ongeveer $0,15 aan Claude, een lange video ongeveer $0,50 tot $0,70.

`script.effort` in `config/channel.yaml` bepaalt hoe diep Claude nadenkt.
Leeg is de standaard van het model (bij Opus 5.5 is dat `medium`); dit kanaal
staat sinds 14-12-2026 op `high`. Dat leest net iets beter en kost een Short
$0,17 in plaats van $0,13, samen ongeveer $8 per maand extra.

### De stem

Dit kanaal spreekt sinds 14-12-2026 in met ElevenLabs (zie
[De betaalde stem](#de-betaalde-stem-elevenlabs)); Kokoro is de gratis stem en
neemt het over als ElevenLabs niet kan. [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M)
is een klein, nieuw stemmodel dat op je eigen computer draait en natuurlijk
klinkt: geen sleutel, geen tegoed, geen limiet op het aantal tekens. Ook bij
een video en twee Shorts per dag kost het niets. Het model valt onder de
Apache-2.0-licentie, dus je mag er geld mee verdienen op YouTube. Het wordt bij
de eerste video eenmalig opgehaald (ongeveer 350 MB) en werkt daarna zonder
internet. Inspreken gaat ongeveer vijf keer sneller dan afspelen. yt-auto
gebruikt een uitvoering van het model die bij elke klank zegt wanneer die
klinkt (van onnx-community op Hugging Face; de stem is precies dezelfde),
zodat de ondertiteling met de stem meeloopt. Is die niet op te halen, dan
wordt het gewone model gebruikt en schat de ondertiteling de tijden.

De stem kies je met `tts.kokoro_voice`. Dit kanaal gebruikt `bm_george`, een
diepe Britse mannenstem; zonder keuze wordt het `af_heart`, een warme
Amerikaanse vrouwenstem. De eerste letter is de uitspraak (`a` Amerikaans, `b`
Brits), de tweede man (`m`) of vrouw (`f`). Is Kokoro niet geïnstalleerd, dan
valt de studio terug op [Piper](https://github.com/OHF-Voice/piper1-gpl): ook
gratis, maar vlakker. Die kies je ook zelf met `provider: piper`.

```bash
ytauto voice              # welke stem staat ingesteld, en welke er nog meer zijn
ytauto voice --download   # het model nu alvast ophalen
ytauto voice --test       # een proefzin inspreken en beluisteren
ytauto voice "In 1847, Aoife walked to St. Kilda."   # je eigen zin inspreken
ytauto voice --compare    # dezelfde zin in elke voorgestelde stem, in out/stemmen/
```

Twee dingen maken de gratis stem beter dan het kale model:

- **Uitspraak.** Voordat een zin naar de stem gaat, worden jaartallen
  uitgeschreven zoals je ze zegt ("eighteen forty-seven"), lopen afkortingen
  als `Mr.` en `St.` niet meer uit op een pauze midden in een naam, en krijgen
  namen uit de verhalen hun juiste klank (Aoife, Padraig, Dafydd, Eithne, ...).
  Zegt de stem een naam verkeerd, zet hem dan in `config/pronunciation.yaml`
  met hoe hij moet klinken. Wat er werkelijk uitgesproken wordt, laat
  `ytauto voice "jouw zin"` zien. De ondertitels houden de tekst zoals hij er
  staat.
- **Nabewerking.** Elke zin gaat door een keten zoals een geluidstechnicus die
  op een voice-over zet: rommel eruit, scherpe s-klanken getemd, zachte
  compressie en een begrenzer. Piper krijgt daarbij nog wat warmte en
  presentie, omdat dat model dunner klinkt. Uitzetten met
  `enhance: false` onder `tts`. Een ffmpeg zonder die filters valt vanzelf
  terug op de kale stem.

### De betaalde stem: ElevenLabs

Met een sleutel van [ElevenLabs](https://elevenlabs.io) spreekt een stem in die
nog natuurlijker klinkt dan Kokoro. Zet `ELEVENLABS_API_KEY` in `.env` (of als
geheim in GitHub) en `tts.provider` op `elevenlabs`. Wil je de betaalde stem
alleen voor de Shorts, laat `tts.provider` dan op `kokoro` staan en zet:

```yaml
shorts:
  tts:
    provider: elevenlabs
```

Maak de sleutel op elevenlabs.io onder Settings → API Keys, met toegang tot
*Text to Speech* en *User: Read* (dat laatste om het tegoed te kunnen lezen).
Je kunt er ook een maximum aan credits op zetten.

Wat yt-auto ermee doet:

- **Woordtijden.** ElevenLabs zegt bij elke letter wanneer die klinkt, dus de
  tekst in beeld loopt net zo gelijk met de stem als bij Kokoro.
- **Vloeiende zinnen.** Elke zin krijgt de zin ervoor en erna mee, zodat de
  toon doorloopt en niet bij elke zin opnieuw begint.
- **Terugvallen.** Is het tegoed te laag voor de hele aflevering, weigert
  ElevenLabs de sleutel, of lukt het na vier pogingen niet, dan spreekt Kokoro
  de hele aflevering in, nooit een mix van twee stemmen. Het logboek zegt
  waarom: `stem: Kokoro … ElevenLabs niet gebruikt: <reden>`.
- **Tegoed.** `ytauto check` laat zien hoeveel er nog over is en wanneer het
  vernieuwt. Elke ingesproken zin wordt bewaard, dus dezelfde video opnieuw
  renderen kost niets.

De stem kies je met `tts.voice_id`, het model met `tts.model_id`.
`eleven_multilingual_v2` is het stabielst bij lange teksten en luistert ook naar
`style` en `speed`; `eleven_v4` is nieuwer, maar kent alleen `stability` en
`similarity_boost`, dus ook geen tempo per zin. Dit kanaal gebruikt George
(`JBFqnCBsd6RMkjVDRZzb`) met `eleven_v4`, gekozen na de stemproef van
14-12-2026. Beluister eerst de voorgestelde stemmen:

```bash
ytauto voice --compare --provider elevenlabs
ytauto voice --compare --provider elevenlabs --models eleven_v4,eleven_multilingual_v2
```

In GitHub doet de workflow hetzelfde met `soort: stemproef`; de mp3's staan
daarna als artefact *stemproef* bij de run. Dat kost ongeveer 1.300 credits.

### Wat kost dan nog wel iets

Niets, zolang je bij `auto` en `kokoro` blijft. Zet je een Anthropic-sleutel
in `.env`, dan gebruikt `auto` die vanaf dat moment wel — dat is de enige
manier waarop er iets afgeschreven kan worden. Wil je dat uitsluiten, zet
`script.provider` dan op `local` of `ollama`.

Publiceren op YouTube is sowieso gratis; daar heb je alleen een eenmalige
koppeling voor nodig.

---

## Shorts

Naast de lange verhalen maakt de studio staande video's van rond de minuut,
voor YouTube Shorts, TikTok en Reels. Zelfde tekenwerk, zelfde stem, zelfde
prijs — zonder Claude-sleutel namelijk niets.

```bash
ytauto short                    # schrijven en renderen in één keer
ytauto short --hint norse       # een wens meegeven
ytauto short --script-only      # eerst lezen, later pas renderen
```

Op de bedieningspagina staat er een knop voor, onder de twee grote.

**Wie de Short schrijft.** Staat er een Anthropic-sleutel, dan schrijft
Claude hem: één eigen verhaal dat in een minuut af is, met de hoofdpersoon
bij naam, zodat het te volgen is. Dat kost ongeveer een paar cent per Short.
Zonder sleutel, of als Claude niet bereikbaar is, schrijft de ingebouwde
verteller hem gratis uit de verhalenbank.

**Wat er anders is aan een Short.** Niet de lengte alleen. Een verhaal van
tien minuten mag rustig beginnen; een Short die rustig begint wordt
weggeklikt. Daarom opent hij met een haak — wat er op het spel staat, of hoe
het afloopt — en pas daarna met wie en waar. De zinnen komen uit hetzelfde
patroon als het lange verhaal, maar er worden er tien gekozen in plaats van
zeventig, en de stiltes ertussen zijn korter.

**De proef met korte Shorts** (vanaf 15-12-2026). De helft van de Shorts
is kort: zo'n 35 seconden, en de laatste zin loopt over in de eerste, zodat
wie hem opnieuw ziet geen naad merkt. De andere helft blijft zoals hij was.
Welke helft een Short is, gaat om en om per plek en elke dag andersom, zodat
het tijdstip geen verschil maakt; de helft staat bij de Short in de
boekhouding. `ytauto stats` zet ze naast elkaar: hoeveel Shorts, de
middelste weergaven en hoeveel er gemiddeld van bekeken werd. Uitzetten:
`shorts` → `proef_kort` → `aan: false`. Een korte Short proeven zonder
upload: workflow-soort **scriptproef** met `short kort`.

**De stijlproef: een raadsel als bewegende cartoon.** Een Short die opent
met een vraag ("Why would a gambler bet on every number at once?"), dan de
aanwijzingen geeft en pas in de laatste zin het antwoord. Hij is getekend als
cartoon met steeds dezelfde figuren. Elk beeld beweegt (Kling bij fal.ai),
en er staan één of twee woorden tegelijk groot in beeld. Omdat elk beeld
beweegt, kost zo'n Short rond $4 in plaats van een halve dollar. Daarom komen
er hooguit `max` (8), één per dag, om en om 's ochtends en 's avonds; kort en
gewoon lopen ernaast door. `ytauto stats` zet de cartoons naast de andere
Shorts. Alleen als ze duidelijk beter lopen, wordt het blijvend. Aanzetten:
`shorts` → `proef_stijl` → `aan: true`; dat staat sinds 14-12-2026 zo, voor
de Shorts van 15-12 tot en met 22-12. De stijl, de ondertitels en het
budget per Short staan in `pipeline.py` (`CARTOON`) en zijn onder
`proef_stijl` te overschrijven. Eén proberen zonder upload: workflow-soort
**short** met variant **cartoon** en publish uit, op een andere tak dan main.
De video komt dan in die tak te staan, in `proef/`; haal die map weg voordat
de tak samengevoegd wordt.

**De tekst staat in beeld.** Het grootste deel van de Shorts wordt zonder
geluid bekeken; een verhaal dat alleen verteld wordt is dan een reeks
landschappen zonder betekenis. Elke zin wordt daarom in stukjes van twee tot
vier woorden geknipt — op de leestekens, want daar ademt de verteller — en
elk stukje verschijnt op het moment dat de stem zijn eerste woord zegt. Elke
regel springt op en het woord dat de verteller op dat moment uitspreekt licht
goud op, zodat je de stem met je ogen kunt volgen. De lengte van de stukjes
stel je in met `caption_chars`, uitzetten kan met `captions: false`, beide
onder `shorts:`.

**Het beeld beweegt.** Zie [Beweging](#beweging) hieronder: een camera die
langzaam door het landschap glijdt, lagen die met hun eigen snelheid
meeschuiven, vuurvliegjes en vallende sneeuw. Een Short van een minuut is
daarmee in anderhalve minuut klaar op een laptop met vier kernen. Met
`motion: false` krijg je de oude diavoorstelling terug; die is in een halve
minuut klaar.

**Het eerste beeld leeft.** In de eerste seconden beslist een kijker of hij
doorveegt. Daarom wordt het eerste geschilderde beeld van een Short een echt
filmpje: Kling 4.0 Flash bij fal.ai laat het schilderij bewegen (stof en haar,
water, rook, een langzame camera) zo lang als het in beeld is, drie tot vijf
seconden. Dat kost $0,094 per seconde, dus hooguit $0,47 per Short, en gaat
met dezelfde sleutel als de illustraties (`FAL_KEY`). Ondertitels, vignet en
korrel komen er gewoon overheen. Lukt het niet, duurt het langer dan acht
minuten of flitst of flikkert het filmpje, dan blijft het stilstaande
schilderij staan. Uitzetten kan met `opening_clip: false` onder `shorts:`; het
model en de bovengrens staan onder `clips:`.

Het beeld is 1080×1920. Bijschriften staan hoger in beeld dan bij een lange
video: onderin legt YouTube zijn eigen titel, kanaalnaam en knoppen neer, en
wat daar staat leest niemand.

Aanpassen kan in `config/channel.yaml` onder `shorts:` — formaat, overgangen
en hoeveel stilte er voor en na een zin zit.

Publiceren gaat voorlopig met de hand: `ytauto short` zet de mp4 in `out/`,
en die sleep je naar YouTube. De automatische upload werkt alleen voor de
lange video's.

### De afdaling

Een tweede vorm, en de enige die van begin tot eind beweegt:

```bash
ytauto descent --list           # welke reizen er zijn
ytauto descent                  # maak er een
```

De camera zakt in één doorlopende beweging van het wateroppervlak naar het
diepste punt van de oceaan, met alles wat je onderweg passeert op zijn echte
diepte: een duiker op tien meter, de Titanic op drieduizend achthonderd, de
Challenger Deep op tienduizend negenhonderdvijfendertig. Bovenin loopt een
dieptemeter mee.

Waarom deze vorm bestaat: een reeks stilstaande beelden leest binnen een
halve seconde als diashow, en daar scrolt iedereen voorbij. Hier is er geen
enkele snede. De camera houdt bij elke mijlpaal even in terwijl de regel
erbij gesproken wordt en versnelt daarna weer, en die timing volgt de stem —
niemand hoeft iets met de hand gelijk te zetten.

Aanpassen doe je in `config/journeys.yaml`: `depth` in meters, `say` wat de
verteller zegt, `draw` welk wezen erbij hoort (die staan in
`src/ytauto/render/sea.py`). Zelf een reis toevoegen kan — de hoogte van
gebouwen, de afstand tot de planeten — zolang het maar één as is waar je
langs beweegt. De getallen moeten kloppen: dat is de hele kracht van de vorm.

Eén afdaling duurt ongeveer een minuut en kost een minuut om te maken.

Wil je alleen het beeld beoordelen, dan hoef je niet elke keer op de stem te
wachten:

```bash
ytauto descent --preview        # 20 seconden, stil, het hele bereik
ytauto descent --preview 8      # of korter
```

Dat perst de hele afdaling samen in die tijd, zonder in te spreken. Handig
bij het sleutelen aan het beeld, want daar gaat het meeste tijd in zitten.

**Waarom het eruitziet zoals het eruitziet.** Er komt geen beeldgenerator aan
te pas; alles is getekend met polygonen en verlopen. Dat betekent dat het
nooit fotorealistisch wordt, maar ook dat er geen kosten en geen
rechtenvraag zijn. Wat het beeld draagt zijn vier dingen die niets kosten:
de deeltjes komen op drie verschillende snelheden voorbij (daar leidt het oog
diepte uit af, niet uit een kleurverloop), de camera drijft zacht heen en
weer in plaats van zuiver verticaal te schuiven, vlak onder het oppervlak
danst een golfpatroon van licht, en alles onder de vijfhonderd meter krijgt
een gloed alsof het door je eigen lamp wordt aangeschenen.

---

## De sleutels — allemaal optioneel

Je hebt er geen één nodig om video's te maken. Wat je ermee koopt staat in de
laatste kolom.

| Waarvoor | Zonder sleutel gebeurt dit | Waar je hem haalt | Wat je ervoor krijgt |
|---|---|---|---|
| Claude — schrijft de scripts | de ingebouwde verteller schrijft | [console.anthropic.com](https://console.anthropic.com/settings/keys) | verhalen die echt bedacht zijn, ± €0,15 per stuk |
| ElevenLabs — spreekt in | Kokoro spreekt in, lokaal | [elevenlabs.io](https://elevenlabs.io/app/settings/api-keys) → Settings → API Keys | een natuurlijkere stem, zie hieronder |
| YouTube — publiceert | je zet de mp4 zelf op YouTube | `python scripts/get_youtube_token.py` | de studio uploadt zelf, gratis |

Vul ze in op de pagina zelf, onder **Sleutels instellen**. Je plakt ze, klikt
op *Opslaan en testen*, en ziet meteen of ze werken. Ze worden opgeslagen in
`.env` op je eigen computer; dat bestand staat in `.gitignore` en komt nooit in
GitHub terecht.

Liever de terminal? `ytauto setup` vraagt hetzelfde en test het ook.

Het testen kost niets: het zijn gewone opvragingen zonder tokens.

De bolletjes rechtsboven in de pagina zeggen wat er aan de hand is:

| | |
|---|---|
| ○ | nog niet ingevuld |
| ● | ingevuld, nog niet getest |
| ✓ | getest en werkend |
| ✗ | getest, werkt niet — de reden staat bij het veld |

**ElevenLabs-verbruik:** bij `eleven_v4` en `eleven_multilingual_v2` kost een
teken ongeveer een halve credit (gemeten met de stemproef van 14-12-2026); de
zinnen ervoor en erna die yt-auto meestuurt, tellen niet mee. Een lange video
van dit kanaal is 7.000 à 7.500 tekens, een Short ongeveer 800. Bij een video
en twee Shorts per dag:

| Wat | Credits per maand | Abonnement (prijzen december 2026) |
|---|---|---|
| alles | ± 130.000 | Pro, $99 per maand (600.000); Creator (121.000) is net te krap |
| alleen de Shorts | ± 23.000 | Starter, $6 per maand (30.000) |

Het gratis abonnement mag niet voor een kanaal dat geld verdient en wordt
vanaf servers zoals die van GitHub vaak geblokkeerd. Niet gebruikte credits
schuiven door naar de volgende maand, tot twee keer het maandtegoed.

De pipeline cachet elke ingesproken zin. Dezelfde video opnieuw renderen kost
niets extra aan spraak.

### YouTube koppelen

Dit is de enige stap die even werk is. Je doet hem één keer.

**1. Project aanmaken**
Ga naar de [Google Cloud Console](https://console.cloud.google.com) en maak een
nieuw project. De naam maakt niet uit.

**2. De API aanzetten**
*APIs & Services* → *Library* → zoek **YouTube Data API v3** → **Enable**.

**3. Toestemmingsscherm invullen**
In het linkermenu heet dit tegenwoordig **Google Auth Platform**; in oudere
projecten staat het onder *APIs & Services* → *OAuth consent screen*. Beide
leiden naar hetzelfde. Kies **External** (of *Extern*). Vul een app-naam en je
eigen e-mailadres in; de rest mag leeg.

**4. Zet de status op In production** ← de belangrijkste stap

- **Nieuwe indeling:** *Google Auth Platform* → **Audience** (Doelgroep). Daar
  staat *Publishing status: Testing* met de knop **Publish app**.
- **Oudere indeling:** *APIs & Services* → *OAuth consent screen*. Daar staat
  *Publishing status* met dezelfde knop.

Klik erop en bevestig. De status springt naar **In production**.

> Laat je hem op *Testing* staan, dan **verloopt je refresh token na zeven
> dagen** en staat je automatisering elke week stil met `invalid_grant`.
>
> Google meldt bij het publiceren dat verificatie nodig kan zijn. Dat gaat over
> apps die door ánderen gebruikt worden. Voor je eigen kanaal hoef je die
> verificatie niet te doorlopen: de app werkt gewoon, met een
> waarschuwingsscherm bij het inloggen dat je zelf wegklikt.

**5. Inloggegevens maken**
*Clients* (nieuwe indeling) of *Credentials* (oudere) → **Create client** /
*Create credentials* → *OAuth client ID* → type **Desktop app** → **Create**.
Er verschijnt een venster met een downloadknop: **Download JSON**.

**6. Het bestand neerzetten**
Hernoem het gedownloade bestand naar `client_secret.json` en zet het in de
projectmap, naast `README.md`.

**7. Het token ophalen**

```bash
python scripts/get_youtube_token.py
```

Je browser opent. Log in met het Google-account van je YouTube-kanaal.

Google waarschuwt dat de app niet geverifieerd is. Dat klopt — het is jouw
eigen app. Klik op **Geavanceerd** en dan op **Ga naar … (onveilig)**.

**8. De drie regels opslaan**
Het script drukt `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` en
`YOUTUBE_REFRESH_TOKEN` af. Plak ze in de bedieningspagina onder *Sleutels
instellen*, of zet ze in `.env`.

Controleren of het werkt: `ytauto check` toont de naam van je kanaal.

**Afspeellijsten.** Elke openbare upload komt vanzelf in de afspeellijst van
zijn soort (`publish.playlists` in `config/channel.yaml`). Daarvoor vraagt het
script sinds december 2026 ook de rechten om afspeellijsten te beheren en
kijkduur te lezen. Heb je je token van daarvoor? Dan werkt uploaden gewoon
door, zonder afspeellijsten. Draai het script één keer opnieuw en vervang
`YOUTUBE_REFRESH_TOKEN` (in `.env` of bij de GitHub-secrets) door het nieuwe
token; daarna gaan de afspeellijsten vanzelf aan.

**Kijkduur.** Met datzelfde nieuwe token haalt `ytauto stats` vóór elke
productie ook uit YouTube Analytics hoe lang kijkers gemiddeld bleven, in
minuten en als percentage van de video. Claude krijgt dat te zien naast de
titels die goed en minder goed liepen, plus de video's die kijkers het langst
vasthielden. Zet daarvoor in Google Cloud ook de *YouTube Analytics API* aan.
Zonder nieuw token slaat de pipeline de kijkduur gewoon over.

**Werkt het token?** Kies in GitHub *Actions* → *Nieuwe video publiceren* →
*Run workflow* de soort **controle**. Die run maakt en uploadt niets, maar laat
zien bij welk kanaal het token hoort, wat het mag (uploaden, cijfers lezen,
afspeellijsten beheren, kijkduur lezen) en of weergaven en kijkduur binnenkomen.
Lokaal doet `ytauto check` hetzelfde.

**De kanaalpagina.** Wat iemand ziet die op de kanaalnaam tikt, staat onder
`kanaal` in `config/channel.yaml`: de omschrijving, trefwoorden, de trailer
voor wie nog niet geabonneerd is, een omschrijving per afspeellijst, welke
afspeellijsten als rij op de startpagina staan, en eventueel een eigen banner.
De soort **kanaal** laat zien wat er nu op YouTube staat en wat er zou
veranderen; **kanaal-bijwerken** voert dat door. Daarbij komen ook oudere
video's in de afspeellijst van hun soort, op volgorde van verschijnen. Wat in
`channel.yaml` leeg is, blijft op YouTube zoals het is, en er wordt nooit een
rij of afspeellijst weggehaald. Lokaal: `ytauto kanaal` en
`ytauto kanaal --toepassen`. De naam, de handle en de profielfoto kan alleen
YouTube Studio veranderen.

**Een andere titel voor een video die al online staat.** Zet hem onder
`kanaal` → `titels` (video-id: titel); **kanaal-bijwerken** zet hem op YouTube.
De oude titel, beschrijving en tags komen eerst in `assets/kanaal/archief/`,
zodat het altijd terug kan. Zo kregen de vijf eerste lange video's op 14-12-2026
de naam waarop mensen zoeken vooraan in hun titel.

**Een banner.** De soort **kanaalbeeld** schildert vier voorstellen met
hetzelfde model als de beelden in de video's: een landschap met de naam en de
soorten erop (`kanaal` → `banner_text`), zo geplaatst dat de tekst op een tv,
een computer en een telefoon te lezen is. Kost een paar cent. Op een andere tak
dan main komen ze in `assets/kanaal/`, met per voorstel ook hoe een computer en
een telefoon hem laten zien (`strook-N.jpg`). Zet de gekozen banner bij
`kanaal` → `banner`; **kanaal-bijwerken** zet hem dan op YouTube. Daarvoor
haalt hij de banner op die er nu staat: is dat dezelfde, dan gebeurt er
niets; anders komt de oude in `assets/kanaal/archief/` en bij de downloads
van de run, zodat je hem in YouTube Studio terug kunt zetten. Lukt dat
ophalen niet, dan blijft de oude staan.

**Hoeveel kun je uploaden?** Google geeft je 10.000 eenheden per dag en een
upload kost er 1.600. Dat zijn zes video's per dag — ruim boven de drie per
week waar de pipeline op staat.

Daarna kan de pipeline zonder jou uploaden.

---

## Waar jij aan draait

Drie bestanden, geen code:

### `config/brief.md` — de toon
Dit leest Claude of het lokale model bij elk verhaal. Wil je rustiger
vertellen, andere tradities, een korter slot? Schrijf het hierin op. Het
volgende verhaal verandert mee.

De ingebouwde verteller leest de briefing niet; die haalt zijn toon uit zijn
eigen bank. Wil je hem bijsturen, dan pas je die bank aan — zie hieronder.

### `config/channel.yaml` — de knoppen
Niche, kanaalnaam, taal, lengte, stem, publicatietempo. De regels die je
waarschijnlijk als eerste aanpast:

```yaml
channel:
  format: folklore              # folklore | kids
video:
  target_duration_minutes: 11   # 8 tot 15 werkt het best voor een verhaal
script:
  provider: auto                # auto | local | ollama | claude
  motion: true                  # bewegend beeld (false = diavoorstelling)
shorts:
  width: 1080                   # staand formaat voor Shorts en Reels
  height: 1920
  captions: true                # tekst in beeld
  caption_chars: 20             # stukjes van 2 tot 4 woorden
tts:
  provider: kokoro              # kokoro (gratis) | piper (gratis) | elevenlabs | offline
  kokoro_voice: bm_george
  enhance: true                 # nabewerking van de stem
publish:
  privacy_status: public        # zet op 'unlisted' zolang je nog meekijkt
  max_per_week: 3               # rem tegen spamdetectie
```

### `config/tales.yaml` — de verhalen met de hand
Drie complete hervertellingen, met de hand geschreven. Ze zijn beter dan wat
de ingebouwde verteller maakt en gaan daarom voor: pas als ze alle drie
gemaakt zijn, gaat de verteller zelf schrijven. Zelf een verhaal toevoegen
kan: kopieer de opbouw, `scenes` zijn de plekken en `beats` verwijzen ernaar
met hun index.

Voor de kinderniche doet `config/curriculum.yaml` hetzelfde.

De verteller zelf staat in `src/ytauto/scripting/`: de tradities en de
namen in `folk_bank.py`, de verhaalvormen in `folk_patterns.py`. Een traditie
of een vorm toevoegen is een kwestie van de opbouw kopiëren; de tests
controleren daarna vanzelf of elke nieuwe combinatie een geldig verhaal
oplevert.

---

## Volautomatisch draaien

`.github/workflows/publish.yml` kan maandag, woensdag, vrijdag en zondag om
06:00 UTC één video maken en publiceren. **Het schema staat uit.** Zolang dat
zo is draait hij alleen als je hem zelf start, via **Actions → Nieuwe video
publiceren → Run workflow**.

Aanzetten doe je door de twee regels met `cron` in dat bestand van hun `#` te
ontdoen. Doe dat pas als je de video's die eruit komen ook echt wilt hebben:
hij maakt er een per keer en schrijft de boekhouding terug naar de repo, of
je nu kijkt of niet.

Hiervoor heb je alleen de drie YouTube-waarden nodig; zet ze in je repository
onder **Settings → Secrets and variables → Actions**. De andere twee mogen
leeg blijven: in GitHub Actions draait dezelfde gratis weg als op je eigen
computer. Staan de YouTube-waarden er ook niet, dan wordt de video wel gemaakt
en niet geüpload; je haalt hem dan op bij de downloads van die run.

De boekhouding (`state/episodes.db`) wordt na elke run teruggeschreven naar de
repo. Zonder dat zou de volgende run niet weten wat er al gemaakt is.

Handmatig een run starten kan via **Actions → Nieuwe video publiceren → Run
workflow**. Zet daar `publish` uit om alleen te maken en de video als download op
te halen zonder hem te publiceren.

---

## De database

Alles wat de studio schrijft gaat in **één SQLite-bestand**: `state/episodes.db`.
Dat is echte SQL, maar zonder server die moet draaien. Je kunt het bestand
kopiëren, in een back-up zetten en met elk SQL-programma openen.

Waarom dit belangrijk is: de scripts stonden eerst alleen als losse
JSON-bestanden in `out/`. Die map staat in `.gitignore`, dus wie hem opruimde
was zijn werk kwijt. Nu bevat `out/` alleen nog gerenderde video's, en die
kun je altijd opnieuw maken.

### Wat erin staat

| Tabel | Inhoud |
|---|---|
| `episodes` | één rij per aflevering: titel, idee, beschrijving, status, video-id |
| `episode_beats` | elke gesproken zin, op volgorde, met zijn scenesoort |
| `episode_items` | wat er geleerd wordt: het woord, het figuur, de kleur |
| `episode_tags` | de YouTube-zoektermen |

Elke aflevering bewaart daarnaast zijn eigen JSON in de kolom `raw_json`. Dat
is dubbelop, en dat is bewust: de tabellen zijn om in te zoeken, de JSON is de
garantie dat je een aflevering altijd exact terugkrijgt.

### Erbij komen

In de pagina staat onderaan **Archief**: alles wat je ooit geschreven hebt,
doorzoekbaar. Klik een aflevering aan en hij staat weer klaar — video maken kan
dan meteen.

Vanaf de opdrachtregel:

```bash
ytauto library                 # alles wat er ooit geschreven is
ytauto library --search colors # zoeken op titel of idee
ytauto open colors:balloons    # een oudere aflevering terughalen
ytauto find "red balloon"      # zoeken in alle gesproken tekst
ytauto export backup.json      # alles als één JSON-bestand
```

En een eigen vraag stellen, als je SQL kent:

```bash
ytauto sql "SELECT lesson_kind, COUNT(*) n, SUM(word_count) woorden
            FROM episodes GROUP BY lesson_kind"

ytauto sql "SELECT mode, COUNT(*) n FROM episode_beats
            GROUP BY mode ORDER BY n DESC"
```

Alleen `SELECT` is toegestaan; je kunt er per ongeluk niets mee weggooien. Wil
je toch zelf rondkijken, open dan `state/episodes.db` met
[DB Browser for SQLite](https://sqlitebrowser.org) of `sqlite3 state/episodes.db`.

### Migreren gaat vanzelf

Gebruikte je de studio al voordat de database er was? Bij het opstarten worden
losse `blueprint.json`-bestanden uit `out/` alsnog opgenomen, en een oudere
database wordt bijgewerkt zonder dat er een rij verloren gaat.

---

## Wat er onder de motorkap gebeurt

```
config/brief.md ─┐   Claude / Ollama / de eigen verteller
                 ├─►         │                 ┌──► scenes ──► PNG's ──┐
tales.yaml ──────┘         blueprint ──────────┤                       ├─► ffmpeg ──► video.mp4
                  (verhaal, scenes, tekst)     ├── Kokoro / ElevenLabs ┤
                                               └── muzieksynth ──► wav ┘
```

**Blueprint** is het contract. De schrijver levert het idee, de items en alle
gesproken zinnen; de code bouwt daar het beeld bij. Daardoor kan een script
nooit vragen om een figuur dat niet bestaat, terwijl de schrijver volledig vrij
is in taal en onderwerp. Alle drie de schrijvers leveren dezelfde blueprint op,
dus de rest van de pipeline merkt niet welke het geschreven heeft.

**Beelden** worden getekend, niet gegenereerd. Dat is meteen de derde
kostenpost die er niet is: geen beeld-API, geen abonnement. Elk beeld is een gelaagd
landschap: lucht, maan of zon, bergkammen en bossen die naar de kijker toe
steeds donkerder worden, en daartussen silhouetten. Dat donkerder worden is de
hele truc — verre bergen zijn bleek omdat er lucht tussen zit, en zonder dat
verloop is het een plaatje in plaats van diepte.

Tien landschappen, negen luchten, drie weertypen en 31 silhouetten
(`src/ytauto/render/silhouettes.py`): een reiziger, een burcht, een roeiboot,
een draak, staande stenen. Geen beeld-API, geen kosten, geen wisselende stijl
tussen afleveringen.

Het schema dwingt af dat de schrijver alleen plekken en figuren kiest die ook
werkelijk getekend kunnen worden. Een verzonnen silhouet komt er niet doorheen,
van wie het script ook komt.

**Verhaalopbouw** volgt vaste beats: titelkaart, opening, het verhaal zelf,
een wending waar het beeld verandert, de afloop, wat het verhaal wil zeggen,
en een bronvermelding. Meerdere beats delen dezelfde scene, zodat het beeld
blijft staan terwijl er verteld wordt en pas verandert als het verhaal van
plek verandert.

### Beweging

Een stilstaand plaatje heeft de kijker na twee seconden gezien. Daarom wordt
elk beeldje apart getekend (`src/ytauto/video/motion.py`):

- **Parallax.** Het landschap wordt in drie lagen getekend: lucht, de verre
  bergen met wat erop staat, en de voorgrond. De camera beweegt, en elke laag
  beweegt mee met zijn eigen snelheid: de lucht nauwelijks, de voorgrond het
  meest. Dat verschil maakt van platte silhouetten een decor met diepte.
- **Camera.** Elk beeld krijgt een eigen beweging: inzoomen, uitzoomen,
  zijwaarts of omhoog, zacht op gang komend en zacht stoppend. Twee beelden
  na elkaar bewegen nooit hetzelfde. Blijft het verhaal op één plek, dan loopt
  de beweging door over alle zinnen heen en begint hij niet bij elke zin opnieuw.
- **Sfeer.** 's Nachts twinkelende sterren en dwalende vuurvliegjes; stof dat
  door het avondlicht drijft; gloeiende vonken in de onderwereld. Regen en
  sneeuw vallen echt, en mist drijft langzaam tussen de lagen door.
- **Tekst.** De titel bouwt zich letter voor letter op en de lijn eronder groeit
  uit het midden. Een plaatsnaam schuift zacht in beeld en weer weg. De
  ondertiteling springt per regel op en licht woord voor woord op.
- **Korrel.** Een heel zachte filmkorrel, tegen de kleurbanden die YouTube
  anders in vlakke luchten zet. Uit te zetten met `grain: false`.

De tijdlijn is precies die van de diavoorstelling, dus de stem loopt op
dezelfde manier gelijk met het beeld. De video wordt in stukken verdeeld die
naast elkaar in aparte processen getekend worden, en daarna zonder opnieuw te
coderen aan elkaar geplakt. Een lang verhaal van elf minuten duurt op vier
kernen zo'n tien minuten; zet `motion: false` als dat te lang is.

### Houtsnede

De standaardstijl voor lange video's (`video.style: woodcut` in
`config/channel.yaml`; voor één video de gewone stijl: in de workflow
`stijl: gewoon`). Elk beeld wordt
in code tot een houtsnede uitgesneden en op papier gedrukt: eerst snijdt het
eerste beeld zichzelf uit, licht eerst, daarna is elk nieuw beeld een nieuwe
afdruk, en bij elk hoofdstuk wordt het vel afgetrokken. De naam van het
verhaal staat op een eigen titelpagina, zoals in een oud volksboek. De ondertitels staan
in de papieren rand, in een drukletter. Er is hooguit één kleur, koper, en
alleen waar vuur of een lamp brandt. Geen prent staat stil: de camera
schuift, zoomt of drijft altijd, en het koper van vuur en lampen flakkert.

Daarvoor is Node nodig (`npm ci --prefix woodcut`) en Chrome; de motor komt
uit Lemo-Opuscar (MIT). Meer in `woodcut/README.md`. Lukt het drukken niet,
dan wordt het vanzelf de gewone bewegende video.

---

## Alle commando's

```bash
ytauto setup       # sleutels invoeren en meteen testen
ytauto panel       # bedieningspagina met de twee knoppen
ytauto script      # laat een aflevering schrijven
ytauto short       # maak een Short: staand beeld, rond de minuut
ytauto descent     # maak een afdaling: doorlopende beweging, geen snedes en print hem
ytauto video       # maak de video van het laatste script
ytauto publish     # zet die video op YouTube
ytauto run         # alles achter elkaar, zonder tussenkomst
ytauto library     # alles wat er ooit geschreven is
ytauto open KEY    # een oudere aflevering terughalen
ytauto find TEXT   # zoek in alle gesproken tekst
ytauto sql "..."   # een eigen SELECT op de database
ytauto export      # alles als JSON wegschrijven
ytauto status      # wat is er gemaakt, wat staat er online
ytauto voice       # de gratis stem bekijken, ophalen en testen
ytauto beeldproef  # de beelden van de laatste aflevering met twee modellen naast elkaar
ytauto scriptproef # alleen scripts laten schrijven, om ze te lezen voor ze live gaan
ytauto kanaal     # de kanaalpagina bekijken; --toepassen zet channel.yaml erop
ytauto kanaalbeeld # bannervoorstellen schilderen voor de kanaalpagina
ytauto check       # wie er schrijft, wie er inspreekt, en wat het kost
```

---

## Wat je moet weten voor je publiceert

Dit is geen juridisch advies, maar het scheelt je een hoop gedoe.

**De verhalen zijn vrij, vertalingen niet.** Volksverhalen van eeuwen oud
kennen geen rechthebbende. Een specifieke vertaling of hervertelling uit de
twintigste eeuw wel. Daarom wordt er altijd in eigen woorden geschreven en
wordt er geen zin letterlijk overgenomen; dat staat in `config/brief.md` en
daar moet het blijven staan. De ingebouwde verteller heeft hetzelfde probleem
niet: elke zin die hij gebruikt is voor dit project geschreven.

**Noem de herkomst, en noem hem juist.** De veiligheidscontrole waarschuwt als
er geen traditie is vermeld of als de bronvermelding aan het eind ontbreekt.
Verhalen die in een levende cultuur een heilige of ceremoniële betekenis
hebben, laat de briefing bewust staan.

**Dit is geen kindercontent.** `made_for_kids` staat uit en de controle
blokkeert publiceren als je hem aanzet: een video onterecht als kindervideo
aanmerken schakelt reacties en advertenties uit en klopt niet. Zet je de niche
terug op `kids`, dan draait die regel om.

**Geweld mag benoemd worden, niet uitgeschilderd.** In een sage wordt
gevochten en gestorven; dat is geen probleem. Expliciet beschreven geweld
kost je de advertentiegeschiktheid, en daar controleert `src/ytauto/safety.py`
op.

**Geld verdienen kan pas** bij 1.000 abonnees en 4.000 uur kijktijd in een
jaar. Reken op maanden, niet weken.

**YouTube handhaaft op massaproductie.** Daarom staat `max_per_week` op 3 en
zit er minimaal 24 uur tussen twee uploads. Draai dat niet omhoog omdat het
kan.

---

## Als er iets misgaat

| Wat je ziet | Wat het is |
|---|---|
| `ffmpeg: ONTBREEKT` | `pip install imageio-ffmpeg`, of via brew, apt of winget |
| macOS: "kan niet worden geopend" | Rechtermuisknop op `start.command` → Open → Open |
| Windows: Python niet gevonden | Opnieuw installeren met het vinkje bij "Add Python to PATH" |
| `claude niet beschikbaar` | Geen `ANTHROPIC_API_KEY`. Dit is geen fout: de ingebouwde verteller neemt het over |
| `ollama niet beschikbaar` | Ollama draait niet. Ook geen fout; het is optioneel |
| De stem klinkt als een robot | `kokoro-onnx` en `piper-tts` zijn niet geïnstalleerd. `pip install -e ".[voice]"` in de projectmap |
| `De stem kon niet opgehaald worden` | Eenmalige download van het stemmodel; controleer je verbinding en probeer `ytauto voice --download` |
| `ElevenLabs weigert de sleutel` | Sleutel verlopen of verkeerd gekopieerd. De video wordt toch gemaakt, met Kokoro |
| `ElevenLabs niet gebruikt: het ElevenLabs-tegoed van deze maand is op` | Kokoro spreekt in tot het tegoed vernieuwt; `ytauto check` noemt de datum |
| `de ElevenLabs-sleutel mist het recht 'Text to Speech'` | Maak de sleutel opnieuw, met toegang tot Text to Speech |
| `Weeklimiet bereikt` | Werkt zoals bedoeld. Verhoog `publish.max_per_week` als je echt sneller wilt |
| `Script afgekeurd door de veiligheidscontrole` | De melding noemt het woord. Pas `config/brief.md` aan |
| `thumbnail niet geplaatst` | Een eigen thumbnail vereist een geverifieerd YouTube-kanaal |
| Video duurt lang om te maken | Normaal is 8–15 minuten. Sneller: `encoder_preset: veryfast` |
| Tekst in beeld loopt niet gelijk met de stem | Met Kokoro en ElevenLabs volgen de stukjes de woordtijden van de stem. Bij Piper, of als het model met klanktijden niet op te halen was, krijgen ze tijd naar rato van hun lengte; staat `assets/voices/kokoro-v1.0-timed.onnx` er niet, haal hem dan opnieuw op met `ytauto voice` |
| `Alle verhalen zijn gemaakt` | Kan alleen nog bij `provider: template`. Zet hem op `auto` of `local`; de verteller raakt niet op |

Tests draaien: `pytest -q`

---

## Mappen

```
state/           episodes.db — al je scripts, in SQL
assets/voices/   de stemmodellen van Kokoro en Piper (niet in git, worden opgehaald)
start.command    dubbelklikken op macOS/Linux
start.bat        dubbelklikken op Windows
config/          brief.md, channel.yaml, tales.yaml, journeys.yaml  ← hier stuur je
src/ytauto/
  scripting/     de drie schrijvers, de verhalenbank en het blueprint-contract
  render/        landschappen, silhouetten, zeewezens, de waterkolom, thumbnail
  audio/         muzieksynthesizer
  tts/           Kokoro en Piper (gratis), ElevenLabs en de teststem
  video/         ffmpeg-montage
woodcut/         houtsnede-renderer (Node + headless Chrome, motor uit Lemo-Opuscar)
  youtube/       upload
  ui/            bedieningspagina
out/             gerenderde video's (niet in git, altijd opnieuw te maken)
```
