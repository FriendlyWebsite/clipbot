"""Make a soft, original background track (no copyright issues): pad chords + gentle plucks, by mood.

Usage: python src/story/music.py mood seconds out.wav
"""
import sys
import wave

import numpy as np

SR = 44100
NOTE = {"C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5, "F#": 6, "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11}
PROGS = {  # chords as (root, quality), and tempo
    "funny": ([("C", "maj"), ("A", "min"), ("F", "maj"), ("G", "maj")], 112),
    "wholesome": ([("F", "maj"), ("C", "maj"), ("D", "min"), ("A#", "maj")], 84),
    "emotional": ([("A", "min"), ("F", "maj"), ("C", "maj"), ("G", "maj")], 72),
    "eerie": ([("D", "min"), ("A#", "maj"), ("G", "min"), ("A", "maj")], 66),
}


def freq(name, octave):
    return 440.0 * 2 ** ((NOTE[name] + 12 * (octave + 1) - 69) / 12)


def chord_freqs(root, quality, octave=3):
    r = NOTE[root] + 12 * (octave + 1)
    ints = [0, 4, 7, 12] if quality == "maj" else [0, 3, 7, 12]
    return [440.0 * 2 ** ((r + i - 69) / 12) for i in ints]


def env(n, attack, release):
    e = np.ones(n)
    a, r = int(attack * SR), int(release * SR)
    if a:
        e[:a] = np.linspace(0, 1, a)
    if r:
        e[-r:] *= np.linspace(1, 0, r)
    return e


def main():
    mood, seconds, out = sys.argv[1], float(sys.argv[2]), sys.argv[3]
    prog, bpm = PROGS.get(mood, PROGS["emotional"])
    beat = 60.0 / bpm
    bar = beat * 4
    total = int((seconds + 1) * SR)
    mix = np.zeros(total)
    rng = np.random.default_rng(1)
    t_bar = 0.0
    i = 0
    while t_bar < seconds + 1:
        root, q = prog[i % len(prog)]
        n = int(bar * SR)
        start = int(t_bar * SR)
        tt = np.arange(n) / SR
        pad = np.zeros(n)
        for f in chord_freqs(root, q, 3):
            for det in (-0.003, 0.003):  # slight detune = warm pad
                pad += np.sin(2 * np.pi * f * (1 + det) * tt) + 0.3 * np.sin(4 * np.pi * f * (1 + det) * tt)
        pad *= env(n, 0.6, 0.6) * 0.06
        end = min(total, start + n)
        mix[start:end] += pad[: end - start]
        # plucks / bell on beats (lighter for eerie)
        notes = chord_freqs(root, q, 5 if mood != "eerie" else 4)
        for b in range(4 if mood in ("funny", "wholesome") else 2):
            ps = start + int(b * beat * (4 / (4 if mood in ("funny", "wholesome") else 2)) * SR)
            pn = int(0.9 * SR)
            pt = np.arange(pn) / SR
            f = notes[rng.integers(0, len(notes))]
            pl = np.sin(2 * np.pi * f * pt) * np.exp(-pt * (5 if mood != "eerie" else 2.5)) * 0.07
            pe = min(total, ps + pn)
            if ps < total:
                mix[ps:pe] += pl[: pe - ps]
        # soft bass
        bf = freq(root, 2)
        bass = np.sin(2 * np.pi * bf * tt) * env(n, 0.05, 0.3) * 0.05
        mix[start:end] += bass[: end - start]
        t_bar += bar
        i += 1
    mix = mix[: int(seconds * SR)]
    fade = int(1.5 * SR)
    mix[-fade:] *= np.linspace(1, 0, fade)
    mix[: int(0.5 * SR)] *= np.linspace(0, 1, int(0.5 * SR))
    peak = np.max(np.abs(mix)) or 1
    pcm = (mix / peak * 0.8 * 32767).astype(np.int16)
    with wave.open(out, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


if __name__ == "__main__":
    main()
