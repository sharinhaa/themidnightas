import os
import wave 

import numpy as np
from scipy import signal
from scipy.signal import fftconvole

SR = 44100
ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "audio"))
rng = np.random.default_rng(20241122)


# --------------------------------------------------------------------------- utilidades
def ns(sec):
    return int(round(sec * SR))


def T(n):
    return np.arange(n) / SR


def mtof(m):
    return 440.0 * 2.0 ** ((m - 69) / 12.0)


def noise(n):
    return rng.standard_normal(n)


def _bc(r, x):
    """Faz uma rampa 1-D broadcast com x (mono ou estéreo)."""
    return r.reshape(-1, *([1] * (x.ndim - 1)))


def lp(x, fc):
    return signal.sosfilt(signal.butter(2, min(fc, SR / 2 - 100), "low", fs=SR, output="sos"), x, axis=0)


def hp(x, fc):
    return signal.sosfilt(signal.butter(2, fc, "high", fs=SR, output="sos"), x, axis=0)


def bp(x, lo, hi):
    return signal.sosfilt(signal.butter(2, [lo, min(hi, SR / 2 - 100)], "band", fs=SR, output="sos"), x, axis=0)


def circ(fn, x):
    """Aplica um filtro de forma circular (sem transiente na emenda do loop)."""
    n = len(x)
    y = fn(np.concatenate([x, x, x], axis=0))
    return y[n:2 * n]


def fade(x, fin=0.0, fout=0.0):
    x = x.copy()
    a, r = ns(fin), ns(fout)
    if a > 0:
        x[:a] *= _bc(0.5 - 0.5 * np.cos(np.pi * np.arange(a) / a), x)
    if r > 0:
        x[-r:] *= _bc(0.5 + 0.5 * np.cos(np.pi * np.arange(r) / r), x)
    return x


def env_exp(n, tau, atk=0.002):
    t = T(n)
    a = np.clip(t / atk, 0, 1) if atk > 0 else 1.0
    return a * np.exp(-t / tau)


def env_swell(n, atk, rel):
    e = np.ones(n)
    a, r = ns(atk), ns(rel)
    if a:
        e[:a] = 0.5 - 0.5 * np.cos(np.pi * np.arange(a) / a)
    if r:
        e[n - r:] = 0.5 + 0.5 * np.cos(np.pi * np.arange(r) / r)
    return e


def peak_to(x, p):
    m = np.max(np.abs(x))
    return x * (p / m) if m > 0 else x


def put(buf, sig, start_s, wrap=True):
    """Soma 'sig' em 'buf' a partir de start_s; com wrap=True a cauda volta ao início (loop perfeito)."""
    n = len(buf)
    s = ns(start_s)
    if wrap:
        s %= n
    i, L = 0, len(sig)
    while i < L:
        if s >= n:
            if not wrap:
                break
            s = 0
        k = min(L - i, n - s)
        seg = sig[i:i + k]
        if buf.ndim == 2 and seg.ndim == 1:
            seg = seg[:, None]
        buf[s:s + k] += seg
        i += k
        s = 0 if wrap else n


def make_ir(rt60, lpfc=4500, pre=0.010):
    n = ns(rt60)
    t = T(n)
    irs = []
    for _ in range(2):
        r = noise(n) * np.exp(-6.91 * t / rt60)
        r = lp(r, lpfc)
        r[:ns(pre)] = 0
        r /= np.sqrt(np.sum(r ** 2))
        irs.append(r)
    return np.stack(irs, axis=1)

def reverb_loop(x, wet=0.35, rt60=2.5, lpfc=4500):
    """Reverb circular -> estéreo. Entrada mono (n,) ou estéreo (n,2)."""
    ir = make_ir(rt60, lpfc)
    n = len(x)
    out = np.zeros((n, 2))
    for c in range(2):
        xc = x if x.ndim == 1 else x[:, c]
        y = fftconvolve(np.concatenate([xc, xc, xc]), ir[:, c])[n:2 * n]
        out[:, c] = (xc + wet * y)
    return out


def room(x, wet=0.4, rt60=1.2, lpfc=5000):
    """Reverb simples para efeitos (mono). Estende o som com a cauda."""
    ir = make_ir(rt60, lpfc)[:, 0]
    xp = np.concatenate([x, np.zeros(ns(rt60 * 0.9))])
    y = fftconvolve(xp, ir)[:len(xp)]
    return xp + wet * y


def to_stereo(x):
    return np.stack([x, x], axis=1) if x.ndim == 1 else x


def write(sub, name, x, peak):
    x = peak_to(x, peak)
    if x.ndim == 2 and np.allclose(x[:, 0], x[:, 1]):
        x = x[:, 0]
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    d = os.path.join(ROOT, sub)
    os.makedirs(d, exist_ok=True)
    with wave.open(os.path.join(d, name + ".wav"), "wb") as w:
        w.setnchannels(1 if pcm.ndim == 1 else 2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


# --------------------------------------------------------------------------- timbres
def saw(f, n, fmax=7000.0, hmax=80):
    t = T(n)
    H = int(max(1, min(hmax, fmax // f)))
    x = np.zeros(n)
    for k in range(1, H + 1):
        x += np.sin(2 * np.pi * k * f * t) / k
    return x * (2 / np.pi)


def choir(f, n):
    t = T(n)
    x = np.zeros(n)
    for d in (0.996, 1.0, 1.004):
        x += np.sin(2 * np.pi * f * d * t) + 0.35 * np.sin(2 * np.pi * 2 * f * d * t) + 0.15 * np.sin(2 * np.pi * 3 * f * d * t)
    return x / 3


def bell(f, dur, amp=1.0, bright=1.0):
    n = ns(dur)
    t = T(n)
    x = np.zeros(n)
    for ratio, a, d in ((1.0, 1.0, 0.30), (2.0, 0.30, 0.16), (2.76, 0.28 * bright, 0.12),
                        (5.40, 0.12 * bright, 0.07), (8.93, 0.05 * bright, 0.04)):
        x += a * np.sin(2 * np.pi * f * ratio * t) * np.exp(-t / (dur * d))
    x *= np.clip(t / 0.0015, 0, 1)
    return fade(x, 0, min(0.05, dur * 0.2)) * amp


def pluck(f, dur, amp=1.0, tau=0.35):
    n = ns(dur)
    t = T(n)
    x = np.zeros(n)
    for k, a in ((1, 1.0), (2, 0.5), (3, 0.3), (4, 0.15)):
        x += a * np.sin(2 * np.pi * f * k * t) * np.exp(-t / (tau / k ** 0.7))
    x *= np.clip(t / 0.002, 0, 1)
    return fade(x, 0, min(0.04, dur * 0.2)) * amp


def thump(f0, f1, tau_f, dur, tau_a, atk=0.002):
    n = ns(dur)
    t = T(n)
    ph = 2 * np.pi * (f1 * t + (f0 - f1) * tau_f * (1 - np.exp(-t / tau_f)))
    return fade(np.sin(ph) * env_exp(n, tau_a, atk), 0, min(0.03, dur * 0.2))


def nburst(dur, tau, lo, hi, atk=0.0008):
    n = ns(dur)
    return bp(noise(n), lo, hi) * env_exp(n, tau, atk)


def tick(pitch=1800, amp=1.0):
    n = ns(0.05)
    t = T(n)
    x = bp(noise(n), 1200, 5000) * env_exp(n, 0.006, 0.0005) * 0.6 + np.sin(2 * np.pi * pitch * t) * env_exp(n, 0.008, 0.0003)
    return x * amp


def creak(dur, f0=380, f1=520, r0=34, r1=22):
    n = ns(dur)
    t = T(n)
    ph = np.cumsum(r0 + (r1 - r0) * t / dur) / SR
    ex = np.exp(-(ph % 1.0) * 6)
    src = noise(n) * ex
    y = bp(src, f0, f1 * 1.6) + 0.5 * bp(src, f0 * 2, f1 * 3)
    return y * np.sin(np.pi * t / dur) ** 0.6


def swish(dur, lo=1800, hi=7500, amp=1.0):
    n = ns(dur)
    t = T(n)
    env = np.sin(np.pi * t / dur) ** 2
    x = bp(noise(n), lo, hi) * env
    crackle = hp(noise(n) * (rng.random(n) < 0.012), 1500) * env * 1.5
    return (x + crackle) * amp


# --------------------------------------------------------------------------- constantes musicais (jogo)
BPM = 100
BEAT = 60.0 / BPM
BAR = 4 * BEAT
BARS = 8
LOOP = BARS * BAR          # 19.2 s
N = ns(LOOP)               # 846720 amostras (todas as camadas têm exatamente isso)

# (nota-raiz, notas do acorde)  Am | Fmaj7 | Dm | E  (2 compassos cada)
CHORDS = [(45, [57, 60, 64]), (41, [53, 57, 60, 64]), (38, [50, 53, 57]), (40, [52, 56, 59])]


def pad_layer(n, chords, clen, atk, rel, fc, voice="saw"):
    buf = np.zeros(n)
    seg = ns(clen + rel)
    for i, (_, tones) in enumerate(chords):
        sig = np.zeros(seg)
        for m in tones:
            f = mtof(m)
            sig += (saw(f * 1.003, seg) + saw(f / 1.003, seg)) if voice == "saw" else choir(f, seg)
        e = np.ones(seg)
        a, r = ns(atk), ns(rel)
        e[:a] = 0.5 - 0.5 * np.cos(np.pi * np.arange(a) / a)
        e[-r:] = 0.5 + 0.5 * np.cos(np.pi * np.arange(r) / r)
        put(buf, sig * e / len(tones), i * clen)
    return circ(lambda x: lp(x, fc), buf)


def finish_mono(buf):
    return circ(lambda x: hp(x, 25), buf)


# --------------------------------------------------------------------------- GAME STEMS
def build_game_base():
    t = T(N)
    pad = pad_layer(N, CHORDS, 2 * BAR, 1.4, 1.6, 1100)
    lfo = 0.65 + 0.35 * np.sin(2 * np.pi * 4 * t / LOOP)                      # 4 ciclos exatos
    sub = (np.sin(2 * np.pi * 55 * t) + 0.3 * np.sin(2 * np.pi * 110 * t)) * lfo  # 55 Hz * 19.2 s = inteiro
    bells = np.zeros(N)
    motif = [(1.5, 76), (3.0, 79), (6.5, 81), (9.0, 74), (12.5, 76), (14.0, 72), (17.5, 79),
             (19.0, 76), (22.5, 74), (25.0, 81), (27.5, 79), (30.0, 76)]
    for b, m in motif:
        put(bells, bell(mtof(m), 2.6, 0.5), b * BEAT)
    ticks = np.zeros(N)
    for i in range(BARS * 4):
        put(ticks, tick(1800 if i % 2 == 0 else 1250, 1.0), i * BEAT)
    mix = 0.55 * pad + 0.42 * sub + 0.30 * bells + 0.10 * ticks
    st = reverb_loop(mix, wet=0.30, rt60=2.4)
    return circ(lambda x: hp(x, 28), st)


def build_p1():  # batimento cardíaco
    buf = np.zeros(N)
    lub, dub = thump(95, 45, 0.05, 0.35, 0.09), thump(110, 52, 0.045, 0.30, 0.07) * 0.7
    for b in range(BARS):
        for beat in (0, 2):
            t0 = b * BAR + beat * BEAT
            put(buf, lub, t0)
            put(buf, dub, t0 + 0.30)
    return finish_mono(buf)


def build_p2():  # chimbal / shaker
    buf = np.zeros(N)
    closed = hp(noise(ns(0.08)), 6500) * env_exp(ns(0.08), 0.018, 0.0005)
    opn = hp(noise(ns(0.30)), 6500) * env_exp(ns(0.30), 0.09, 0.0005)
    rim = np.sin(2 * np.pi * 2400 * T(ns(0.05))) * env_exp(ns(0.05), 0.010) * 0.7
    for i in range(BARS * 8):
        t0 = i * BEAT / 2
        if i % 8 == 7:
            put(buf, opn * 0.8, t0)
        else:
            put(buf, closed * (0.35 if i % 2 == 0 else 0.7), t0)
    for b in range(1, BARS, 2):
        put(buf, rim, b * BAR + 3 * BEAT)
    return finish_mono(buf)


def build_p3():  # tambores graves
    buf = np.zeros(N)

    def tom(f0, f1):
        n = ns(0.6)
        return thump(f0, f1, 0.07, 0.6, 0.17) + bp(noise(n), 300, 1200) * env_exp(n, 0.012) * 0.2

    lo, mid, hi = tom(120, 58), tom(160, 78), tom(210, 104)
    base = [(0.0, lo, 1.0), (1.5, mid, 0.7), (2.5, lo, 0.8)]
    fill = [(0.0, lo, 1.0), (2.0, mid, 0.8), (2.75, mid, 0.6), (3.0, hi, 0.7), (3.25, mid, 0.6), (3.5, lo, 0.9), (3.75, lo, 1.0)]
    for b in range(BARS):
        for pos, snd, a in (fill if b % 4 == 3 else base):
            put(buf, snd * a, b * BAR + pos * BEAT)
    st = reverb_loop(buf, wet=0.35, rt60=1.6)
    return finish_mono(st.mean(axis=1))


def build_p4():  # ostinato de baixo
    buf = np.zeros(N)
    roots = [45, 41, 38, 40]
    pat = [1, 0, 1, 0, 1, 1, 0, 1]

    def bnote(f):
        n = ns(0.26)
        t = T(n)
        x = (saw(f, n, fmax=2500) * 0.7 + np.sin(2 * np.pi * f * t) * 0.8) * env_exp(n, 0.11, 0.004)
        return fade(lp(x, 900), 0, 0.03)

    notes = [bnote(mtof(r)) for r in roots]
    for b in range(BARS):
        for i in range(8):
            if pat[i]:
                put(buf, notes[b // 2] * (1.0 if i == 0 else 0.75), b * BAR + i * BEAT / 2)
    return finish_mono(buf)


def build_p5():  # cordas em trêmolo + caixa + riser
    t = T(N)
    pairs = [(69, 75), (65, 71), (62, 68), (64, 70)]       # trítonos = tensão
    strings = np.zeros(N)
    seg = ns(2 * BAR + 1.0)
    for i, pr in enumerate(pairs):
        sig = np.zeros(seg)
        for m in pr:
            f = mtof(m)
            sig += saw(f * 1.004, seg, fmax=5000) + saw(f / 1.004, seg, fmax=5000)
        put(strings, sig * env_swell(seg, 1.0, 1.0) * 0.25, i * 2 * BAR)
    strings *= 0.6 + 0.4 * np.sin(2 * np.pi * 7.5 * t)      # 7.5 Hz * 19.2 s = 144 ciclos
    strings = circ(lambda x: lp(x, 3500), strings)

    n = ns(0.25)
    snare = bp(noise(n), 1500, 7000) * env_exp(n, 0.07, 0.001) * 0.8 + np.sin(2 * np.pi * 185 * T(n)) * env_exp(n, 0.05, 0.001) * 0.6
    snares = np.zeros(N)
    for b in range(BARS):
        put(snares, snare, b * BAR + 1 * BEAT)
        put(snares, snare, b * BAR + 3 * BEAT)

    rd = 1.8
    nr = ns(rd)
    ramp = (T(nr) / rd) ** 2
    riser = (hp(noise(nr), 2500) * 0.8 + np.sin(2 * np.pi * np.cumsum(300 + 1200 * (T(nr) / rd)) / SR) * 0.3) * ramp
    risers = np.zeros(N)
    for k in (1, 2):
        put(risers, riser, k * 4 * BAR - rd)

    mix = 0.45 * strings + 0.55 * snares + 0.30 * risers
    return finish_mono(mix)


def build_chase():  # perseguição
    buf = np.zeros(N)
    kick = thump(105, 45, 0.045, 0.30, 0.10)
    for i in range(BARS * 4):
        put(buf, kick, i * BEAT)

    def pulse(f):
        n = ns(0.12)
        x = saw(f, n, fmax=3000) * env_exp(n, 0.07, 0.002)
        return fade(lp(x, 1200), 0, 0.02)

    pn = {45: pulse(mtof(45)), 46: pulse(mtof(46))}
    for b in range(BARS):
        r = 45 if b % 2 == 0 else 46
        for i in range(16):
            put(buf, pn[r] * (1.0 if i % 4 == 0 else 0.55), b * BAR + i * BEAT / 4)

    n = ns(0.2)
    stab = (saw(mtof(81), n, fmax=6000) + saw(mtof(87), n, fmax=6000)) * env_exp(n, 0.16, 0.002)
    stab = lp(stab, 6000) * 0.35
    hat = hp(noise(ns(0.04)), 7000) * env_exp(ns(0.04), 0.012, 0.0005)
    for b in range(BARS):
        put(buf, stab, b * BAR)
        for i in range(1, 16, 2):
            put(buf, hat * 0.3, b * BAR + i * BEAT / 4)
    return finish_mono(buf)


def build_game_stems():
    stems = {
        "game_base": build_game_base(),
        "game_p1": build_p1(), "game_p2": build_p2(), "game_p3": build_p3(),
        "game_p4": build_p4(), "game_p5": build_p5(), "game_chase": build_chase(),
    }
    # pesos relativos (antes do ajuste global de headroom)
    weights = {"game_base": 1.00, "game_p1": 0.50, "game_p2": 0.30, "game_p3": 0.42,
               "game_p4": 0.42, "game_p5": 0.38, "game_chase": 0.58}
    for k in stems:
        m = np.max(np.abs(stems[k]))
        stems[k] = stems[k] / m * weights[k]
    stems["game_base"] = stems["game_base"] * 0.85     # a base é o "colchão" fixo: precisa de presença

    def level_of(names, q=99.95):
        tot = np.zeros((N, 2))
        for nme in names:
            tot += to_stereo(stems[nme])
        a = np.abs(tot)
        return np.max(a), np.percentile(a, q)

    pk_all, p_all = level_of(list(stems))
    pk_nochase, _ = level_of([k for k in stems if k != "game_chase"])
    # Calibra pelo percentil 99,95: só transientes raríssimos (todas as camadas batendo juntas
    # + perseguição) passam de 0 dBFS e o mixer apenas "satura" — inaudível — em vez de deixar
    # a música inteira baixa por causa de um pico de poucos milissegundos.
    g = 0.95 / p_all
    for k in stems:
        stems[k] = stems[k] * g
    print(f"    pico absoluto somando tudo = {pk_all * g:.2f} | sem chase = {pk_nochase * g:.2f} | ganho = {g:.2f}")
    return stems

def build_menu():
    bpm = 80
    beat = 60 / bpm
    bar = 4 * beat
    L = 8 * bar
    n = ns(L)
    pad = pad_layer(n, CHORDS, 2 * bar, 1.2, 1.5, 900)
    bass = np.zeros(n)
    seg = ns(2 * bar + 0.8)
    for i, (r, _) in enumerate(CHORDS):
        f = mtof(r)
        s = (np.sin(2 * np.pi * f * T(seg)) + 0.5 * np.sin(2 * np.pi * f / 2 * T(seg))) * env_swell(seg, 0.3, 0.8)
        put(bass, s, i * 2 * bar)
    arp = np.zeros(n)
    for ci, (_, tones) in enumerate(CHORDS):
        ladder = [m + 12 for m in tones] + [tones[0] + 24]
        pat = [0, 1, 2, 3, 2, 1, 2, 1]
        for i in range(16):
            m = ladder[pat[i % 8]]
            put(arp, bell(mtof(m), 1.6, 1.0 if i % 4 == 0 else 0.6), ci * 2 * bar + i * beat / 2)
    lead = np.zeros(n)
    melody = [(0, 0, 76, 2), (0, 2, 72, 1), (0, 3, 74, 1), (1, 0, 76, 3),
              (2, 0, 77, 2), (2, 2, 76, 1), (2, 3, 72, 1), (3, 0, 69, 3),
              (4, 0, 74, 2), (4, 2, 77, 1), (4, 3, 76, 1), (5, 0, 74, 3),
              (6, 0, 71, 2), (6, 2, 68, 1), (6, 3, 71, 1), (7, 0, 76, 4)]
    for b, bt, m, ln in melody:
        d = ln * beat + 0.5
        nn = ns(d)
        t = T(nn)
        f = mtof(m) * (1 + 0.004 * np.sin(2 * np.pi * 5.2 * t))
        ph = 2 * np.pi * np.cumsum(f) / SR
        s = (np.sin(ph) + 0.25 * np.sin(2 * ph) + 0.1 * np.sin(3 * ph)) * env_swell(nn, 0.04, 0.5)
        put(lead, s, b * bar + bt * beat)
    mix = 0.45 * pad + 0.30 * bass + 0.25 * arp + 0.22 * lead
    st = reverb_loop(mix, wet=0.40, rt60=3.0)
    return peak_to(circ(lambda x: hp(x, 28), st), 0.6)


def build_intro():
    L = 20.0
    n = ns(L)
    t = T(n)
    drone = (0.5 * np.sin(2 * np.pi * 55 * t) + 0.25 * np.sin(2 * np.pi * 110 * t)
             + 0.35 * np.sin(2 * np.pi * 58.25 * t) + 0.2 * np.sin(2 * np.pi * 82.5 * t))   # 58.25 bate com 55 (3,25 Hz)
    drone *= 1 + 0.3 * np.sin(2 * np.pi * 0.1 * t)
    wind = circ(lambda x: bp(x, 180, 700), noise(n)) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.15 * t + 1.0))
    hiss = circ(lambda x: bp(x, 1500, 3500), noise(n)) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.2 * t + 2.0)) * 0.12
    ticks = np.zeros(n)
    for i in range(20):
        put(ticks, tick(1700 if i % 2 == 0 else 1150, 1.0), float(i))
    notes = np.zeros(n)
    for ts, m in ((0.0, 45), (6.5, 52), (12.0, 45), (16.5, 46)):
        f = mtof(m)
        d = 3.5
        tt = T(ns(d))
        x = sum(a * np.sin(2 * np.pi * f * k * tt) * np.exp(-tt / tau) for k, a, tau in ((1, 1, 1.6), (2, .5, .9), (3, .3, .5), (4, .15, .3)))
        put(notes, fade(x * np.clip(tt / 0.004, 0, 1), 0, 0.3), ts)
    gl = np.zeros(n)
    nn = ns(5.0)
    tg = T(nn)
    put(gl, np.sin(2 * np.pi * np.cumsum(880 + 52 * tg / 5.0) / SR) * env_swell(nn, 2.0, 2.0), 9.0)
    mix = 0.40 * drone + 0.35 * wind + hiss + 0.55 * ticks + 0.30 * notes + 0.05 * gl
    st = reverb_loop(mix, wet=0.40, rt60=3.5)
    return peak_to(circ(lambda x: hp(x, 28), st), 0.6)


def build_egg():
    bpm = 90
    beat = 60 / bpm
    bar = 4 * beat
    n = ns(8 * bar)
    chords = [(38, [62, 66, 69, 73]), (43, [67, 71, 74, 78]), (47, [59, 62, 66, 69]), (45, [57, 61, 64, 69])]
    pad = pad_layer(n, chords, 2 * bar, 1.2, 1.4, 2800, voice="choir")
    harp = np.zeros(n)
    for ci, (_, tones) in enumerate(chords):
        ladder = sorted(tones + [m + 12 for m in tones])
        pat = [0, 1, 2, 3, 4, 5, 4, 3]
        for i in range(16):
            m = ladder[pat[i % 8]]
            put(harp, pluck(mtof(m), 1.2, 1.0 if i % 4 == 0 else 0.65, 0.5), ci * 2 * bar + i * beat / 2)
    bass = np.zeros(n)
    for b in range(8):
        f = mtof(chords[b // 2][0])
        for pos in (0, 1.5, 2, 3.5):
            put(bass, pluck(f, 0.4, 1.0 if pos == 0 else 0.7, 0.12), b * bar + pos * beat)
    sparkle = np.zeros(n)
    for pos, m in ((6, 86), (13, 90), (19, 83), (27, 88)):
        put(sparkle, bell(mtof(m), 2.0, 1.0, 1.3), pos * beat)
    mix = 0.50 * pad + 0.28 * harp + 0.30 * bass + 0.22 * sparkle
    st = reverb_loop(mix, wet=0.38, rt60=2.8)
    return peak_to(circ(lambda x: hp(x, 28), st), 0.6)


def brass(m, dur, amp=1.0):
    nn = ns(dur)
    f = mtof(m)
    x = saw(f * 1.004, nn, fmax=4500) + saw(f / 1.004, nn, fmax=4500)
    return lp(x, 2600) * env_swell(nn, 0.03, min(0.5, dur * 0.4)) * amp


def build_victory():
    L = 10.0
    buf = np.zeros(ns(L))
    for ts, m in ((0.0, 60), (0.18, 64), (0.36, 67), (0.54, 72)):
        put(buf, brass(m, 0.45, 0.12), ts, wrap=False)
    for m in (60, 64, 67, 72):
        put(buf, brass(m, 2.8, 0.10), 0.9, wrap=False)
    for ts, m in ((1.2, 84), (1.4, 88), (1.6, 91), (1.8, 96)):
        put(buf, bell(mtof(m), 1.8, 0.18), ts, wrap=False)
    for ts, ch, ln in ((3.2, (65, 69, 72), 1.0), (4.2, (67, 71, 74), 1.0), (5.2, (60, 64, 67, 72, 76), 3.6)):
        for m in ch:
            put(buf, brass(m, ln, 0.10), ts, wrap=False)
    put(buf, bell(mtof(84), 4.0, 0.30), 5.2, wrap=False)
    for ts in (0.0, 0.9, 5.2):
        put(buf, thump(80, 50, 0.08, 0.6, 0.18) * 0.5, ts, wrap=False)
    for ts, m in ((6.0, 91), (6.35, 96), (6.7, 100)):
        put(buf, bell(mtof(m), 2.0, 0.10), ts, wrap=False)
    mix = reverb_loop(buf, wet=0.35, rt60=2.2)   # só para a cauda; depois recortamos
    return fade(peak_to(mix, 0.75), 0.005, 1.5)


def build_gameover():
    L = 7.0
    n = ns(L)
    buf = np.zeros(n)
    for ts, m, d in ((0.0, 69, 0.9), (0.9, 67, 0.9), (1.8, 65, 0.9), (2.7, 64, 2.4)):
        nn = ns(d + 0.3)
        t = T(nn)
        f = mtof(m) * (1 + 0.006 * np.sin(2 * np.pi * 5 * t))
        ph = 2 * np.pi * np.cumsum(f) / SR
        x = sum(np.sin(k * ph) / k for k in range(1, 12))
        put(buf, lp(x, 1500) * env_swell(nn, 0.08, 0.35) * 0.18, ts, wrap=False)
    t = T(n)
    put(buf, np.sin(2 * np.pi * 55 * t) * env_swell(n, 1.5, 2.0) * 0.35, 0.0, wrap=False)
    put(buf, bell(110, 5.0, 0.40, 0.5), 0.0, wrap=False)
    put(buf, thump(90, 40, 0.05, 0.9, 0.22) * 1.0, 3.4, wrap=False)
    put(buf, nburst(0.25, 0.05, 150, 1500) * 0.9, 3.4, wrap=False)
    mix = reverb_loop(buf, wet=0.35, rt60=2.4)
    return fade(peak_to(mix, 0.75), 0.005, 1.2)


# --------------------------------------------------------------------------- SFX
SFX = {}


def sfx(name, peak=0.8):
    def deco(fn):
        SFX[name] = (fn, peak)
        return fn
    return deco


def _buf(sec):
    return np.zeros(ns(sec))


@sfx("ui_move", 0.35)
def _():
    n = ns(0.07)
    return fade(np.sin(2 * np.pi * 1300 * T(n)) * env_exp(n, 0.014, 0.001), 0, 0.01)


@sfx("ui_select", 0.5)
def _():
    b = _buf(0.3)
    for ts, f in ((0, 660), (0.07, 990)):
        n = ns(0.16)
        put(b, fade(np.sin(2 * np.pi * f * T(n)) * env_exp(n, 0.05, 0.001), 0, 0.02), ts, wrap=False)
    return b


@sfx("ui_back", 0.4)
def _():
    b = _buf(0.3)
    for ts, f in ((0, 560), (0.07, 400)):
        n = ns(0.16)
        put(b, fade(np.sin(2 * np.pi * f * T(n)) * env_exp(n, 0.05, 0.001), 0, 0.02), ts, wrap=False)
    return b


@sfx("page_turn", 0.45)
def _():
    return fade(swish(0.30, 1800, 7500), 0.01, 0.05)


@sfx("paper_pickup", 0.7)
def _():
    b = _buf(1.0)
    put(b, swish(0.18, 2000, 8000, 0.7), 0.0, wrap=False)
    put(b, swish(0.14, 2500, 8000, 0.5), 0.10, wrap=False)
    put(b, bell(1320, 0.7, 0.55), 0.10, wrap=False)
    return b


@sfx("clue_pickup", 0.7)
def _():
    b = _buf(1.4)
    for ts, f in ((0.0, 659), (0.12, 880), (0.24, 1319)):
        put(b, bell(f, 1.0, 0.5, 1.2), ts, wrap=False)
    return room(b, 0.5, 1.4)


@sfx("shelf_click", 0.4)
def _():
    n = ns(0.12)
    return fade(np.sin(2 * np.pi * 520 * T(n)) * env_exp(n, 0.025, 0.0008) + nburst(0.12, 0.010, 800, 3000) * 0.6, 0, 0.02)


@sfx("shelf_ok", 0.7)
def _():
    b = _buf(1.0)
    n = ns(0.12)
    put(b, np.sin(2 * np.pi * 520 * T(n)) * env_exp(n, 0.025, 0.0008) + nburst(0.12, 0.010, 800, 3000) * 0.6, 0.0, wrap=False)
    put(b, bell(988, 0.8, 0.5), 0.05, wrap=False)
    return b


@sfx("shelf_wrong", 0.6)
def _():
    b = _buf(0.5)
    put(b, thump(120, 60, 0.04, 0.3, 0.07), 0.0, wrap=False)
    n = ns(0.22)
    t = T(n)
    put(b, lp(saw(110, n), 500) * env_exp(n, 0.08, 0.004) * 0.6, 0.0, wrap=False)
    put(b, lp(saw(82, n), 500) * env_exp(n, 0.08, 0.004) * 0.5, 0.10, wrap=False)
    return b


@sfx("ritual_complete", 0.85)
def _():
    b = _buf(3.0)
    for i, m in enumerate((69, 72, 76, 81, 84)):
        put(b, bell(mtof(m), 1.8, 0.45, 1.1), 0.11 * i, wrap=False)
    put(b, thump(70, 35, 0.08, 1.2, 0.30) * 0.9, 0.0, wrap=False)
    return room(b, 0.6, 2.0)


@sfx("key_pickup", 0.7)
def _():
    b = _buf(1.0)
    for ts, f in ((0.0, 2093), (0.05, 2637), (0.10, 3136), (0.16, 2349)):
        put(b, bell(f, 0.6, 0.5, 1.6), ts, wrap=False)
    put(b, nburst(0.12, 0.03, 4000, 9000) * 0.6, 0.0, wrap=False)
    return b


@sfx("door_unlock", 0.85)
def _():
    b = _buf(2.4)
    for ts in (0.0, 0.09):
        put(b, nburst(0.08, 0.012, 1500, 7000) * 0.9 + np.sin(2 * np.pi * 1800 * T(ns(0.08))) * env_exp(ns(0.08), 0.02) * 0.4, ts, wrap=False)
    put(b, thump(110, 55, 0.05, 0.4, 0.10) * 0.9, 0.09, wrap=False)
    put(b, creak(0.8, 300, 420, 30, 18) * 0.5, 0.30, wrap=False)
    for ts, f in ((1.0, 587), (1.15, 880)):
        put(b, bell(f, 1.2, 0.30), ts, wrap=False)
    return room(b, 0.3, 1.5)


@sfx("door_locked", 0.6)
def _():
    b = _buf(0.5)
    for ts in (0.0, 0.07, 0.16):
        n = ns(0.05)
        put(b, nburst(0.05, 0.010, 1500, 6000) * 0.8 + np.sin(2 * np.pi * 900 * T(n)) * env_exp(n, 0.02) * 0.4, ts, wrap=False)
    put(b, thump(130, 70, 0.03, 0.2, 0.05) * 0.5, 0.0, wrap=False)
    return b


@sfx("secret_door", 0.85)
def _():
    n = ns(3.0)
    t = T(n)
    rumble = lp(noise(n), 250) * env_swell(n, 0.3, 0.8) * (0.7 + 0.3 * np.sin(2 * np.pi * 14 * t))
    dust = hp(noise(n), 3000) * env_swell(n, 0.5, 1.0) * 0.05
    b = rumble * 1.0 + dust
    put(b, thump(70, 35, 0.06, 1.0, 0.25) * 0.9, 0.0, wrap=False)
    ex = np.zeros(ns(3.8))
    ex[:n] = b
    put(ex, bell(293.7, 1.6, 0.35), 2.0, wrap=False)
    put(ex, bell(440, 1.6, 0.35), 2.2, wrap=False)
    return room(ex, 0.4, 1.8)


@sfx("totem_pickup", 0.8)
def _():
    b = _buf(2.2)
    for ts, f in ((0.0, 1047), (0.08, 1319), (0.16, 1568), (0.24, 2093)):
        put(b, bell(f, 1.6, 0.4, 1.2), ts, wrap=False)
    n = ns(2.0)
    put(b, np.sin(2 * np.pi * 262 * T(n)) * env_swell(n, 0.3, 1.2) * 0.3, 0.0, wrap=False)
    return room(b, 0.5, 1.8)


@sfx("caught", 0.95)
def _():
    b = _buf(1.6)
    put(b, thump(80, 30, 0.06, 0.9, 0.30), 0.0, wrap=False)
    n = ns(0.6)
    stab = (saw(220, n) + saw(311, n)) * env_exp(n, 0.30, 0.002)
    put(b, lp(stab, 2500) * 0.5, 0.0, wrap=False)
    put(b, nburst(0.10, 0.03, 200, 2500) * 1.0, 0.0, wrap=False)
    put(b, lp(noise(ns(0.7)), 1500) * env_exp(ns(0.7), 0.25) * 0.3, 0.05, wrap=False)
    return room(b, 0.25, 1.0)


@sfx("alert", 0.8)
def _():
    b = _buf(0.7)
    for ts, (f1, f2) in ((0.0, (880, 1245)), (0.13, (1175, 1661))):
        n = ns(0.3)
        x = (saw(f1, n, fmax=8000) + saw(f2, n, fmax=8000)) * env_exp(n, 0.10, 0.002)
        put(b, lp(x, 6000), ts, wrap=False)
    n = ns(0.25)
    sweep = np.sin(2 * np.pi * np.cumsum(400 + 1200 * T(n) / 0.25) / SR) * env_exp(n, 0.1) * 0.4
    put(b, sweep, 0.0, wrap=False)
    return b


@sfx("door_open", 0.5)
def _():
    b = _buf(0.8)
    put(b, nburst(0.04, 0.008, 1500, 5000) * 0.7, 0.0, wrap=False)
    put(b, creak(0.55, 380, 520), 0.05, wrap=False)
    return b


@sfx("door_close", 0.5)
def _():
    b = _buf(0.4)
    put(b, thump(150, 70, 0.03, 0.25, 0.06), 0.0, wrap=False)
    put(b, nburst(0.04, 0.008, 1500, 5000) * 0.7, 0.04, wrap=False)
    return b


def _step(rate, heavy, soft):
    n = ns(0.22 if heavy else 0.14)
    if heavy:
        x = thump(75 * rate, 38 * rate, 0.03, 0.22, 0.07) + bp(noise(n), 900, 3500) * env_exp(n, 0.008) * 0.5 + lp(noise(n), 1800) * env_exp(n, 0.04) * 0.25
    else:
        x = thump(110 * rate, 60 * rate, 0.02, 0.14, 0.03) * 0.9 + lp(noise(n), 2200) * env_exp(n, 0.018) * 0.5
        if soft:
            x = lp(x, 900)
    return fade(x, 0, 0.02)


for i, r in enumerate((0.92, 1.0, 1.12), start=1):
    SFX[f"step_walk_{i}"] = ((lambda r=r: _step(r, False, False)), 0.50)
    SFX[f"step_crouch_{i}"] = ((lambda r=r: _step(r, False, True)), 0.16)
    SFX[f"step_heavy_{i}"] = ((lambda r=r: _step(r, True, False)), 0.85)


@sfx("steps_heavy", 0.85)
def _():
    b = _buf(4.0)
    for i, ts in enumerate((0.0, 0.75, 1.5, 2.25)):
        put(b, _step((0.92, 1.0, 1.1, 0.96)[i], True, False) * (0.4 + 0.2 * i), ts, wrap=False)
    return room(b, 0.45, 1.4)


@sfx("amb_creak_1", 0.45)
def _():
    return room(creak(1.4, 300, 460, 28, 16), 0.3, 1.2)


@sfx("amb_creak_2", 0.45)
def _():
    return room(creak(1.0, 420, 640, 36, 24), 0.3, 1.2)


@sfx("amb_thud", 0.5)
def _():
    b = _buf(1.0)
    put(b, thump(70, 40, 0.06, 0.8, 0.2), 0.0, wrap=False)
    put(b, lp(noise(ns(0.4)), 300) * env_exp(ns(0.4), 0.1) * 0.5, 0.0, wrap=False)
    return room(b, 0.5, 1.6)


@sfx("amb_wind", 0.4)
def _():
    n = ns(3.8)
    t = T(n)
    e1 = np.sin(np.pi * t / 3.8) ** 2
    e2 = np.sin(np.pi * np.clip(t / 3.8 * 1.3 - 0.15, 0, 1)) ** 2
    return bp(noise(n), 300, 1200) * e1 + bp(noise(n), 700, 2500) * e2 * 0.6


@sfx("amb_book", 0.5)
def _():
    b = _buf(1.2)
    put(b, thump(110, 55, 0.04, 0.25, 0.07), 0.0, wrap=False)
    put(b, nburst(0.1, 0.02, 300, 2500) * 0.8, 0.0, wrap=False)
    put(b, swish(0.3, 2000, 7000, 0.4), 0.12, wrap=False)
    return room(b, 0.5, 1.5)


@sfx("clock_chime", 0.7)
def _():
    b = _buf(4.5)
    put(b, bell(220, 4.2, 0.6, 0.6), 0.0, wrap=False)
    put(b, bell(330, 3.0, 0.25, 0.5), 0.0, wrap=False)
    return room(b, 0.35, 2.0)


@sfx("lock_clack", 0.9)
def _():
    b = _buf(1.2)
    n = ns(0.1)
    put(b, nburst(0.1, 0.012, 1000, 6000) * 1.0 + np.sin(2 * np.pi * 1400 * T(n)) * env_exp(n, 0.02) * 0.4, 0.0, wrap=False)
    put(b, thump(180, 70, 0.03, 0.25, 0.07) * 0.8, 0.0, wrap=False)
    put(b, nburst(0.06, 0.010, 1500, 7000) * 0.5, 0.14, wrap=False)
    return room(b, 0.25, 1.0)


@sfx("mystic", 0.7)
def _():
    b = _buf(3.2)
    for ts, f in ((0.0, 659), (0.25, 988), (0.5, 1319)):
        put(b, bell(f, 2.0, 0.4, 1.1), ts, wrap=False)
    n = ns(2.6)
    put(b, np.sin(2 * np.pi * 330 * T(n)) * env_swell(n, 0.8, 1.4) * 0.25, 0.0, wrap=False)
    for ts in (1.0, 1.4, 1.9):
        put(b, bell(mtof(int(rng.integers(84, 96))), 1.2, 0.12, 1.4), ts, wrap=False)
    return room(b, 0.5, 2.0)


@sfx("mission_start", 0.85)
def _():
    b = _buf(2.4)
    n = ns(1.0)
    t = T(n)
    sweep = bp(noise(n), 300, 3500) * (t / 1.0) ** 1.5
    put(b, sweep * 0.8, 0.0, wrap=False)
    put(b, lp(saw(55, ns(1.6)), 400) * env_swell(ns(1.6), 0.8, 0.6) * 0.6, 0.0, wrap=False)
    put(b, thump(60, 32, 0.08, 1.2, 0.30), 0.95, wrap=False)
    return room(b, 0.3, 1.2)


# --------------------------------------------------------------------------- main
def write_raw(sub, name, x):
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    d = os.path.join(ROOT, sub)
    os.makedirs(d, exist_ok=True)
    with wave.open(os.path.join(d, name + ".wav"), "wb") as w:
        w.setnchannels(1 if pcm.ndim == 1 else 2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def main():
    print("Gerando músicas…")
    print("  trilha do jogo (base + 5 camadas de percussão + perseguição)")
    for k, v in build_game_stems().items():
        write_raw("music", k, v)           # níveis relativos preservados (sem reescala)
    for name, fn in (("menu", build_menu), ("intro", build_intro), ("egg", build_egg),
                     ("victory", build_victory), ("gameover", build_gameover)):
        print(f"  {name}")
        x = fn()
        if x.ndim == 2 and np.allclose(x[:, 0], x[:, 1]):
            x = x[:, 0]
        write_raw("music", name, x)
    print("Gerando efeitos…")
    for name, (fn, pk) in SFX.items():
        x = fn()
        x = x - np.mean(x)
        write("sfx", name, fade(x, 0.002, 0.01), pk)
    print(f"Pronto! Arquivos em: {ROOT}")


if __name__ == "__main__":
    main()