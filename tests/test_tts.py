"""Spraak: welke stem er gekozen wordt, en de cache."""

from dataclasses import replace

import pytest

from ytauto.config import load_config
from ytauto.tts import _cache_key, effective_provider, synthesize, voice_status


@pytest.fixture
def met_piper(monkeypatch):
    """Doet alsof piper-tts geïnstalleerd is, los van deze machine."""
    from ytauto.tts import piper

    monkeypatch.setattr(piper, "is_installed", lambda: True)


@pytest.fixture
def zonder_piper(monkeypatch):
    from ytauto.tts import kokoro, piper

    monkeypatch.setattr(piper, "is_installed", lambda: False)
    monkeypatch.setattr(kokoro, "is_installed", lambda: False)


@pytest.fixture
def met_kokoro(monkeypatch):
    from ytauto.tts import kokoro

    monkeypatch.setattr(kokoro, "is_installed", lambda: True)


@pytest.fixture
def zonder_kokoro(monkeypatch):
    from ytauto.tts import kokoro

    monkeypatch.setattr(kokoro, "is_installed", lambda: False)


def test_kokoro_is_de_standaardstem(met_kokoro):
    """Zonder keuze in channel.yaml spreekt de gratis stem in."""
    cfg = load_config()
    zonder_keuze = {k: v for k, v in cfg.tts.items() if k != "provider"}
    cfg = replace(cfg, raw={**cfg.raw, "tts": zonder_keuze})
    assert effective_provider(cfg) == "kokoro"


def test_dit_kanaal_spreekt_in_met_elevenlabs(met_kokoro):
    """Gekozen na de stemproef van 14-12-2026: George met eleven_v4. Zonder
    sleutel wordt het Kokoro, nooit de robotstem."""
    cfg = load_config()
    assert cfg.tts["provider"] == "elevenlabs"
    assert cfg.tts["voice_id"] == "JBFqnCBsd6RMkjVDRZzb"
    assert cfg.tts["model_id"] == "eleven_v4"
    cfg.secrets.elevenlabs_api_key = ""
    assert effective_provider(cfg) == "kokoro"
    cfg.secrets.elevenlabs_api_key = "sk_test"
    assert effective_provider(cfg) == "elevenlabs"


def test_zonder_sleutel_valt_hij_terug_op_de_gratis_stem(met_kokoro):
    """Geen sleutel is geen reden voor een robotstem: Kokoro kost niets."""
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "elevenlabs"
    cfg.secrets.elevenlabs_api_key = ""
    assert effective_provider(cfg) == "kokoro"


def test_zonder_kokoro_wordt_het_piper(zonder_kokoro, met_piper):
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "kokoro"
    assert effective_provider(cfg) == "piper"


def test_wie_piper_kiest_krijgt_piper(met_kokoro, met_piper):
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "piper"
    assert effective_provider(cfg) == "piper"


def test_zonder_piper_blijft_de_teststem_over(zonder_piper):
    """De tweede knop moet altijd iets opleveren, ook als er niets staat."""
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "piper"
    assert effective_provider(cfg) == "offline"


@pytest.mark.parametrize("provider", ["kokoro", "piper"])
def test_de_gratis_stem_is_gratis_en_publiceerbaar(met_kokoro, met_piper, provider):
    cfg = load_config()
    cfg.raw["tts"]["provider"] = provider
    stem = voice_status(cfg)
    assert stem["provider"] == provider
    assert stem["free"] is True
    assert stem["publishable"] is True


def test_elevenlabs_is_niet_gratis():
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "elevenlabs"
    cfg.secrets.elevenlabs_api_key = "sleutel"
    stem = voice_status(cfg)
    assert stem["free"] is False


def test_de_teststem_is_gratis_maar_niet_om_te_publiceren(zonder_piper):
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "offline"
    stem = voice_status(cfg)
    assert stem["free"] is True
    assert stem["publishable"] is False
    assert "piper" in stem["reason"].lower()


def test_met_sleutel_gebruikt_hij_elevenlabs():
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "elevenlabs"
    cfg.secrets.elevenlabs_api_key = "sleutel"
    assert effective_provider(cfg) == "elevenlabs"


def test_offline_blijft_offline_ook_met_sleutel():
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "offline"
    cfg.secrets.elevenlabs_api_key = "sleutel"
    assert effective_provider(cfg) == "offline"


def test_cache_scheidt_de_stemmen():
    """Anders krijg je de oude stem uit de cache nadat je een andere kiest."""
    zin = "Look, a red balloon!"
    basis = {"voice_id": "abc", "stability": 0.45}
    offline = _cache_key(zin, {**basis, "_provider": "offline"})
    gratis = _cache_key(zin, {**basis, "_provider": "piper"})
    echt = _cache_key(zin, {**basis, "_provider": "elevenlabs"})
    assert len({offline, gratis, echt}) == 3


def test_cache_scheidt_ook_op_steminstellingen():
    zin = "Look, a red balloon!"
    a = _cache_key(zin, {"_provider": "elevenlabs", "voice_id": "abc", "speed": 0.92})
    b = _cache_key(zin, {"_provider": "elevenlabs", "voice_id": "abc", "speed": 1.0})
    c = _cache_key(zin, {"_provider": "elevenlabs", "voice_id": "xyz", "speed": 0.92})
    assert len({a, b, c}) == 3


def test_dezelfde_zin_geeft_dezelfde_sleutel():
    instellingen = {"_provider": "elevenlabs", "voice_id": "abc"}
    assert _cache_key("hallo", instellingen) == _cache_key("hallo", instellingen)


def test_tweede_keer_komt_uit_de_cache(tmp_path):
    """Opnieuw renderen mag geen tegoed kosten."""
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "offline"
    zin = "This color is red."

    eerste = synthesize(cfg, zin, tmp_path / "scenes" / "a.mp3", cache_dir=tmp_path / "cache")
    bestanden = list((tmp_path / "cache").glob("*.mp3"))
    tweede = synthesize(cfg, zin, tmp_path / "scenes" / "b.mp3", cache_dir=tmp_path / "cache")

    assert eerste == pytest.approx(tweede, abs=0.02)
    assert len(list((tmp_path / "cache").glob("*.mp3"))) == len(bestanden) == 1


# ---------------------------------------------------------------------------
#  Uitspraak: de tekst die naar de stem gaat
# ---------------------------------------------------------------------------

from ytauto.tts import text as spraaktekst  # noqa: E402
from ytauto.tts.text import prepare_for_speech, year_words  # noqa: E402


@pytest.mark.parametrize("jaar, gesproken", [
    (1847, "eighteen forty-seven"),
    (1905, "nineteen oh five"),
    (1900, "nineteen hundred"),
    (1166, "eleven sixty-six"),
    (2000, "two thousand"),
    (2003, "two thousand and three"),
    (2024, "twenty twenty-four"),
])
def test_jaartallen_klinken_als_jaartallen(jaar, gesproken):
    assert year_words(jaar) == gesproken


def test_afkortingen_breken_de_zin_niet():
    """De punt in 'Mr.' liet het model een nieuwe zin beginnen."""
    zin = prepare_for_speech("Mr. Price and Dr. Jones sailed to St. Kilda and Mt. Brandon.", {})
    assert zin == "Mister Price and Doctor Jones sailed to Saint Kilda and Mount Brandon."


def test_getallen_die_geen_jaartal_zijn_blijven_staan():
    zin = prepare_for_speech("He paid £1847 for 1,500 sheep, 12.5% of 1999.5 acres.", {})
    assert "£1847" in zin and "1,500" in zin and "1999.5" in zin


def test_beletselteken_wordt_een_pauze_en_geen_stilte():
    assert prepare_for_speech("She waited... and waited…", {}) == "She waited, and waited."


def test_rare_tekens_worden_gewone_leestekens():
    zin = prepare_for_speech("“Go,” she said -- and Tom & Mary went.", {})
    assert zin == '"Go," she said — and Tom and Mary went.'


def test_namen_krijgen_hun_uitspraak_maar_alleen_als_heel_woord():
    lijst = {"Aoife": "Eefa", "Tir na nOg": "Teer na Nogue"}
    zin = prepare_for_speech("Aoife went to Tir na nOg. Aoifeson did not.", lijst)
    assert zin == "Eefa went to Teer na Nogue. Aoifeson did not."


def test_eigen_uitspraaklijst_gaat_voor_de_ingebouwde(tmp_path):
    bestand = tmp_path / "pronunciation.yaml"
    bestand.write_text("Aoife: Eeffa\nSiobhan: Shivawn\n", encoding="utf-8")
    lijst = spraaktekst.load_lexicon(bestand)
    assert lijst["Aoife"] == "Eeffa"
    assert lijst["Siobhan"] == "Shivawn"
    assert lijst["Padraig"] == "Pawdrig"


def test_het_meegeleverde_uitspraakbestand_is_geldig():
    assert isinstance(spraaktekst.load_lexicon(), dict)


def test_de_stem_krijgt_de_uitspraak_en_de_cache_hangt_eraan(tmp_path, monkeypatch, zonder_piper):
    """Wat de stem hoort is de voorbereide tekst; dezelfde uitspraak = dezelfde cache."""
    from ytauto.tts import offline

    gehoord = []

    def nep_speak(cfg, tekst, out_path):
        gehoord.append(tekst)
        out_path.write_bytes(b"\0" * 2048)

    monkeypatch.setattr(offline, "speak", nep_speak)
    monkeypatch.setattr("ytauto.tts.audio_duration", lambda pad: 1.0)
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "offline"

    synthesize(cfg, "In 1847, Mr. Price.", tmp_path / "a.mp3", cache_dir=tmp_path / "c")
    synthesize(cfg, "In 1847, Mister Price.", tmp_path / "b.mp3", cache_dir=tmp_path / "c")
    assert gehoord == ["In eighteen forty-seven, Mister Price."]


def test_de_nabewerking_valt_terug_op_een_kale_stem(tmp_path, monkeypatch):
    """Een ffmpeg zonder de filters mag geen aflevering zonder stem opleveren."""
    from types import SimpleNamespace

    from ytauto.tts import piper

    aanroepen = []

    def nep_ffmpeg(args, check=False):
        aanroepen.append(args)
        if "-af" in args:
            return SimpleNamespace(returncode=1)
        (tmp_path / "uit.mp3").write_bytes(b"\0" * 2048)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(piper, "ffmpeg", nep_ffmpeg)
    piper.encode(tmp_path / "in.wav", tmp_path / "uit.mp3", enhance=True)
    assert len(aanroepen) == 2 and "-af" not in aanroepen[1]
    assert (tmp_path / "uit.mp3").exists()


def test_de_nabewerkingsketen_draait_op_deze_ffmpeg(tmp_path):
    """De echte keten op een seconde toon: elke filter moet bestaan."""
    from ytauto.media import run
    from ytauto.tts import piper

    bron = tmp_path / "toon.wav"
    run(["-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=1:sample_rate=22050",
         str(bron)], check=True)
    resultaat = run(["-y", "-i", str(bron), "-af", piper.ENHANCE_CHAIN, "-f", "null", "-"])
    if resultaat.returncode != 0 and b"No such filter" in resultaat.stderr:
        pytest.skip("deze ffmpeg-build mist een filter; encode() valt dan terug")
    assert resultaat.returncode == 0, resultaat.stderr.decode()[-400:]


# ---------------------------------------------------------------------------
#  Kokoro
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("stem, taal", [("af_heart", "en-us"), ("bm_george", "en-gb"),
                                        ("ff_siwis", "fr-fr"), ("xx_onbekend", "en-us")])
def test_kokoro_kiest_de_uitspraak_bij_de_stem(stem, taal):
    from ytauto.tts import kokoro

    assert kokoro.language(stem) == taal


def test_kokoro_spreekt_in_met_de_gekozen_stem(tmp_path, monkeypatch):
    """Zonder het echte model: wat krijgt het model mee, en komt er een mp3 uit."""
    import numpy as np

    from ytauto.tts import kokoro, piper

    gevraagd = {}

    class NepModel:
        def get_voices(self):
            return ["af_heart", "bm_george"]

        def create(self, tekst, **opties):
            gevraagd.update(opties, tekst=tekst)
            return np.zeros(24000, dtype=np.float32), 24000

    gecodeerd = {}

    def nep_encode(wav, uit, enhance=True, chain=None):
        gecodeerd.update(wav_bestond=wav.exists(), chain=chain)
        uit.write_bytes(b"\0" * 2048)

    monkeypatch.setattr(kokoro, "load_model", lambda: NepModel())
    monkeypatch.setattr(piper, "encode", nep_encode)
    cfg = load_config()
    cfg.raw["tts"].update(kokoro_voice="bm_george", speed=0.9)

    kokoro.speak(cfg, "Hello there.", tmp_path / "zin.mp3")
    assert gevraagd["voice"] == "bm_george" and gevraagd["lang"] == "en-gb"
    assert gevraagd["speed"] == pytest.approx(0.9)
    assert gecodeerd == {"wav_bestond": True, "chain": kokoro.ENHANCE_CHAIN}
    assert (tmp_path / "zin.mp3").exists() and not (tmp_path / "zin.wav").exists()


def test_kokoro_meldt_een_onbekende_stem(tmp_path, monkeypatch):
    from ytauto.tts import kokoro

    class NepModel:
        def get_voices(self):
            return ["af_heart"]

    monkeypatch.setattr(kokoro, "load_model", lambda: NepModel())
    cfg = load_config()
    cfg.raw["tts"]["kokoro_voice"] = "bm_heart"
    with pytest.raises(kokoro.KokoroUnavailable, match="bm_heart"):
        kokoro.speak(cfg, "Hello.", tmp_path / "zin.mp3")


def test_de_kokoro_nabewerking_draait_op_deze_ffmpeg(tmp_path):
    from ytauto.media import run
    from ytauto.tts import kokoro

    bron = tmp_path / "toon.wav"
    run(["-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=1:sample_rate=24000",
         str(bron)], check=True)
    resultaat = run(["-y", "-i", str(bron), "-af", kokoro.ENHANCE_CHAIN, "-f", "null", "-"])
    if resultaat.returncode != 0 and b"No such filter" in resultaat.stderr:
        pytest.skip("deze ffmpeg-build mist een filter; encode() valt dan terug")
    assert resultaat.returncode == 0, resultaat.stderr.decode()[-400:]


def test_tempo_per_zin_gaat_via_de_snelheid(tmp_path, monkeypatch):
    """Een langzame zin wordt langzamer ingesproken, en apart gecachet."""
    from ytauto.tts import offline

    gezien = []
    monkeypatch.setattr(offline, "speak",
                        lambda cfg, text, out: (gezien.append(cfg.tts["speed"]),
                                                out.write_bytes(b"0" * 600)))
    monkeypatch.setattr("ytauto.tts.audio_duration", lambda path: 1.0)
    cfg = load_config()
    cfg.raw["tts"]["provider"] = "offline"
    cfg.raw["tts"]["speed"] = 1.0

    synthesize(cfg, "He waited.", tmp_path / "s" / "a.mp3", cache_dir=tmp_path / "c")
    synthesize(cfg, "He waited.", tmp_path / "s" / "b.mp3", cache_dir=tmp_path / "c", pace=0.9)
    assert gezien == [1.0, 0.9]
    assert cfg.tts["speed"] == 1.0          # de instelling zelf blijft staan
