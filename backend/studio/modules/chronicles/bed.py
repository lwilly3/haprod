"""
La nappe de la chronique : un son propre à ce format, généré par le studio (aucun droit à négocier), mêlé à la voix.

Une nappe chaude et lente, en ré majeur, qui change d'accord toutes les huit secondes par de longs fondus (ré, si
mineur, sol, la) ; une respiration lente et un léger écart entre la gauche et la droite lui donnent de l'ampleur.
Elle reste discrète sous la voix et remonte, par fondus courts, là où la voix se tait : transitions entre deux
sujets, fin. Le minutage vient des segments dits (voice.py) : aucune détection, la place de chaque silence est
connue.

    data/chronicles/<id>/mix.wav   la voix et la nappe, au niveau des plateformes (-16 LUFS)
"""
from pathlib import Path

from . import service, voice

RATE = 48000
CHORD_SECONDS = 8.0
# ré majeur 9, si mineur 9, sol majeur 9, la 6/9 : des accords ouverts, sans tension, pour le soir
CHORDS = [
    (73.42, 110.00, 185.00, 277.18, 329.63),   # D2 A2 F#3 C#4 E4
    (61.74, 92.50, 146.83, 220.00, 277.18),    # B1 F#2 D3 A3 C#4
    (49.00, 73.42, 123.47, 185.00, 220.00),    # G1 D2 B2 F#3 A3
    (55.00, 82.41, 138.59, 185.00, 246.94),    # A1 E2 C#3 F#3 B3
]
# sous la voix, la nappe est à -14 dB de son niveau ; dans les silences, à -3 dB
UNDER, OPEN = -14.0, -3.0
RAMP = 0.4
MIN_GAP = 0.9
FADE_IN, FADE_OUT = 1.0, 1.5


def pad(seconds: float):
    """La nappe seule, stéréo, à environ -20 dBFS efficaces."""
    import numpy as np

    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    out = np.zeros((n, 2))
    for k in range(int(seconds / CHORD_SECONDS) + 2):
        # chaque accord tient huit secondes, entre deux fondus de deux secondes (cosinus)
        start, end = k * CHORD_SECONDS - 2.0, (k + 1) * CHORD_SECONDS + 2.0
        a, b = max(int(start * RATE), 0), min(int(end * RATE), n)
        if a >= b:
            continue
        local = t[a:b] - start
        window = np.clip(np.minimum(local, end - start - local) / 2.0, 0, 1)
        window = 0.5 - 0.5 * np.cos(np.pi * window)
        for i, f in enumerate(CHORDS[k % len(CHORDS)]):
            weight = 1.0 / (1 + 0.35 * i)
            for side, detune in ((0, -0.35), (1, 0.35)):
                tone = np.sin(2 * np.pi * (f + detune) * t[a:b]) + 0.18 * np.sin(2 * np.pi * 2 * (f + detune) * t[a:b])
                out[a:b, side] += weight * window * tone
    # une respiration lente, décalée entre les deux côtés
    out[:, 0] *= 0.85 + 0.15 * np.sin(2 * np.pi * 0.05 * t)
    out[:, 1] *= 0.85 + 0.15 * np.sin(2 * np.pi * 0.05 * t + 1.3)
    rms = np.sqrt(np.mean(out ** 2)) or 1.0
    return out * (10 ** (-20 / 20) / rms)


def envelope(timings: list[dict], seconds: float):
    """Le gain de la nappe au fil du temps (linéaire) : bas sous la voix, haut dans les silences, fondus aux bords."""
    import numpy as np

    n = int(seconds * RATE)
    db = np.full(n, OPEN)
    spans = sorted((max(t["start"] - RAMP, 0), min(t["end"] + 0.15, seconds)) for t in timings)
    # un silence trop court reste bas : la nappe ne pompe pas entre deux segments rapprochés
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a - merged[-1][1] < MIN_GAP:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    for a, b in merged:
        # la nappe baisse un peu avant que la voix parle, et remonte un peu après
        db[int(a * RATE):int(b * RATE)] = UNDER
    # des rampes de RAMP secondes plutôt que des marches
    width = int(RAMP * RATE)
    kernel = np.ones(width) / width
    db = np.convolve(np.pad(db, (width // 2, width - width // 2 - 1), mode="edge"), kernel, mode="valid")
    gain = 10 ** (db / 20)
    fade_in, fade_out = int(FADE_IN * RATE), int(FADE_OUT * RATE)
    gain[:fade_in] *= np.linspace(0, 1, fade_in)
    gain[-fade_out:] *= np.linspace(1, 0, fade_out)
    return gain


def mix(cid: str, tail: float) -> Path:
    """La voix et la nappe dans mix.wav (stéréo, 48 kHz), au niveau des plateformes. `tail` : les secondes après la
    dernière parole, où la nappe s'éteint."""
    import numpy as np
    import scipy.io.wavfile

    data = service.load(cid)
    folder = service._dir(cid)
    rate, speech = scipy.io.wavfile.read(folder / "voix.wav")
    speech = speech.astype(np.float64) / 32768.0
    if speech.ndim > 1:
        speech = speech.mean(axis=1)
    if rate != RATE:
        raise RuntimeError(f"la voix est à {rate} Hz, la nappe à {RATE} Hz")
    seconds = len(speech) / RATE + tail
    bed = pad(seconds) * envelope(data["voice"]["timings"], seconds)[:, None]
    both = bed.copy()
    both[:len(speech)] += speech[:, None]
    peak = np.max(np.abs(both)) or 1.0
    raw = folder / "mix-brut.wav"
    scipy.io.wavfile.write(raw, RATE, (both / max(peak, 1.0) * 32767 * 0.98).astype(np.int16))
    target = folder / "mix.wav"
    voice.loudness(raw, target)
    raw.unlink(missing_ok=True)
    return target
