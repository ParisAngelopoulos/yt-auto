"""Woordtijden: de ondertiteling loopt precies met de stem mee.

Kokoro geeft per klank een tijd. Hier wordt gecontroleerd dat die klanken
goed terugkomen bij de woorden, ook als espeak woorden aan elkaar plakt of
als er iets anders gezegd wordt dan er staat ("1921").
"""

import pytest

from ytauto.config import load_config
from ytauto.tts import synthesize, timing


def klanken(fonemen: str, per_klank: float = 0.06) -> list[tuple[str, float, float]]:
    """Nep-tijden voor een klankenreeks: elke klank even lang, pauzes langer."""
    uit, t = [], 0.05
    for teken in fonemen:
        duur = {" ": 0.02, ",": 0.3, ".": 0.4}.get(teken, per_klank)
        uit.append((teken, t, t + duur))
        t += duur
    return uit


def begin_van(tijden, woord):
    return next(b for w, b, _ in tijden if w == woord)


def test_woorden_die_espeak_aan_elkaar_plakt_krijgen_elk_een_tijd():
    # "was the" wordt één klankwoord: wʌzðə
    tijden = timing.spoken_word_times("The ship was the Carroll.",
                                      klanken("ðə ʃˈɪp wʌzðə kˈaɹəʊl."))
    assert [w for w, _, _ in tijden] == ["the", "ship", "was", "the", "carroll"]
    begin_samen = klanken("ðə ʃˈɪp wʌzðə kˈaɹəʊl.")[8][1]
    assert tijden[2][1] == pytest.approx(begin_samen)
    assert tijden[2][1] < tijden[3][1] < tijden[4][1]


def test_na_een_samengeplakt_paar_lopen_de_woorden_weer_gelijk():
    zin = "The keeper did not act like an officer, and the captain was gone."
    fon = "ðə kˈiːpə dɪdnˌɒt ˈakt lˈaɪk ɐn ˈɒfɪsə, and ðə kˈaptɪn wɒz ɡˈɒn."
    tijden = timing.spoken_word_times(zin, klanken(fon))
    klankwoorden = timing._sound_words(klanken(fon))
    assert len(tijden) == len(zin.split())
    # 'act' hoort bij het vierde klankwoord, 'and' bij het eerste na de komma
    assert begin_van(tijden, "act") == pytest.approx(klankwoorden[3].start)
    assert begin_van(tijden, "and") == pytest.approx(klankwoorden[7].start)


def test_een_jaartal_krijgt_de_tijd_van_wat_er_gezegd_werd():
    gesproken = "In nineteen twenty-one, a ship ran aground."
    fon = "ɪn nˈaɪntiːn twˈɛntiwˌɒn, ɐ ʃˈɪp ɹˈan ɐɡɹˈaʊnd."
    woorden = timing.spoken_word_times(gesproken, klanken(fon))
    tijden = timing.display_word_times("In 1921, a ship ran aground.", woorden)

    assert [w for w, _, _ in tijden] == ["In", "1921,", "a", "ship", "ran", "aground."]
    jaar = tijden[1]
    assert jaar[1] == pytest.approx(begin_van(woorden, "nineteen"))
    assert jaar[2] == pytest.approx(next(e for w, _, e in woorden if w == "twentyone"))


def test_een_los_streepje_krijgt_een_moment_tussen_zijn_buren():
    woorden = timing.spoken_word_times("the sea — and then", klanken("ðə sˈiː — and ðˈɛn"))
    tijden = timing.display_word_times("the sea — and then", woorden)
    assert [w for w, _, _ in tijden] == ["the", "sea", "—", "and", "then"]
    _, begin, eind = tijden[2]
    assert begin == eind
    assert tijden[1][1] <= begin <= tijden[3][1]


def test_zonder_klanken_zijn_er_geen_tijden():
    assert timing.spoken_word_times("Nothing to say.", []) is None
    assert timing.display_word_times("Nothing to say.", []) is None


def test_tijden_die_teruglopen_worden_niet_gebruikt():
    assert timing._plausible([("a", 0.0, 0.2), ("b", 0.3, 0.5)])
    assert not timing._plausible([("a", 0.5, 0.7), ("b", 0.1, 0.3)])


def test_bewaren_en_teruglezen_per_geschreven_woord(tmp_path):
    audio = tmp_path / "zin.mp3"
    gesproken = "It happened in nineteen oh five."
    woorden = timing.spoken_word_times(gesproken,
                                       klanken("ɪt hˈapənd ɪn nˈaɪntiːn ˈəʊ fˈaɪv."))
    timing.save(timing.sidecar(audio), gesproken, woorden)

    tijden = timing.word_times_for("It happened in 1905.", audio)
    assert [w for w, _, _ in tijden] == ["It", "happened", "in", "1905."]
    assert timing.word_times_for("Iets anders.", tmp_path / "bestaat-niet.mp3") is None


def test_de_cache_bewaart_de_woordtijden_mee(tmp_path, monkeypatch):
    """Een zin uit de cache moet zijn tijden ook terugkrijgen, en een oud
    tijdenbestand van een andere zin mag niet blijven staan."""
    from ytauto.tts import offline

    echt = offline.speak

    def spreek_met_tijden(cfg, tekst, pad):
        echt(cfg, tekst, pad)
        timing.save(timing.sidecar(pad), tekst, [(timing.core(w), i * 0.3, i * 0.3 + 0.25)
                                                 for i, w in enumerate(tekst.split())])

    monkeypatch.setattr(offline, "speak", spreek_met_tijden)
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "offline"
    zin = "The bell rang out."

    eerste = tmp_path / "scenes" / "a.mp3"
    synthesize(cfg, zin, eerste, cache_dir=tmp_path / "cache")
    assert timing.word_times_for(zin, eerste) is not None

    tweede = tmp_path / "scenes" / "b.mp3"
    timing.sidecar(tweede).parent.mkdir(parents=True, exist_ok=True)
    timing.sidecar(tweede).write_text('{"spoken": "oud", "words": [["oud", 0, 1]]}')
    monkeypatch.setattr(offline, "speak", lambda *a: pytest.fail("had uit de cache moeten komen"))
    synthesize(cfg, zin, tweede, cache_dir=tmp_path / "cache")
    tijden = timing.word_times_for(zin, tweede)
    assert [w for w, _, _ in tijden] == ["The", "bell", "rang", "out."]


def test_zonder_het_getimede_model_wordt_het_gewone_gebruikt(tmp_path, monkeypatch):
    """Kan het model met klanktijden niet opgehaald worden, dan het gewone:
    dezelfde stem, alleen schat de ondertiteling dan zelf."""
    from ytauto.tts import kokoro, piper

    getimed, gewoon, stemmen = (tmp_path / "timed.onnx", tmp_path / "plain.onnx",
                                tmp_path / "voices.bin")
    monkeypatch.setattr(kokoro, "MODEL_FILE", getimed)
    monkeypatch.setattr(kokoro, "VOICES_FILE", stemmen)
    monkeypatch.setattr(kokoro, "MODELS", {getimed: "https://getimed", gewoon: "https://gewoon"})
    monkeypatch.setattr(kokoro, "DOWNLOADS", {stemmen: "https://stemmen"})

    def ophalen(url, doel):
        if url == "https://getimed":
            raise piper.PiperUnavailable("niet bereikbaar")
        with open(doel, "wb") as bestand:      # leeg maar groot genoeg, zonder schijfruimte
            bestand.truncate(150_000_000)

    monkeypatch.setattr(kokoro, "_download", ophalen)
    assert kokoro.ensure_model(log=lambda *a: None) == gewoon
    assert kokoro.is_downloaded()


def test_lukt_geen_enkel_model_dan_een_duidelijke_fout(tmp_path, monkeypatch):
    from ytauto.tts import kokoro, piper

    monkeypatch.setattr(kokoro, "MODEL_FILE", tmp_path / "timed.onnx")
    monkeypatch.setattr(kokoro, "VOICES_FILE", tmp_path / "voices.bin")
    monkeypatch.setattr(kokoro, "MODELS", {tmp_path / "timed.onnx": "a", tmp_path / "plain.onnx": "b"})
    monkeypatch.setattr(kokoro, "DOWNLOADS", {})

    def nooit(url, doel):
        raise piper.PiperUnavailable("geen internet")

    monkeypatch.setattr(kokoro, "_download", nooit)
    with pytest.raises(kokoro.KokoroUnavailable):
        kokoro.ensure_model(log=lambda *a: None)
