import functools
import math
import os
import random 
import re
import sys
import time

import pygame 

import config as _cfg

MUSIC_VOL = float(getattr(_cfg, "music_volume ", 0.8))
SFX_VOL = float(getattr(_cfg, "sfx_volume", 0.9))

_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "audio")
_EXTS = (".wav", ".ogg", ".mp3")

NUM_CHANNELS = 32
RESERVED = 14

GAME_LAYERS = {
     "base": "game_base", "p1": "game_p1", "p2": "game_p2", "p3": "game_p3",
    "p4": "game_p4", "p5": "game_p5", "chase": "game_chase",
}

# estado do jogo -> faixas que devem estar audíveis
SCENE_TRACKS = {
    "MENU": ("menu",), "CREDITS": ("menu",), "SELECT_AVATAR": ("menu",),
    "INTRO": ("intro",),
    "PLAYING": ("game",),
    "EASTER_EGG": ("egg",),
    "VICTORY": ("victory",), "GAMEOVER": ("gameover",),
}
FADE_IN = {"menu": 2.0, "intro": 2.5, "game": 2.0, "egg": 1.2, "victory": 0.05, "gameover": 0.05}

# efeito de cada página da introdução: (som, atraso em segundos, volume)
INTRO_CUES = {
    0: (("clock_chime", 1.0, 0.8),),     # relógio: quase meia-noite
    1: (("lock_clack", 1.4, 1.0),),      # tranca da porta
    2: (("steps_heavy", 0.8, 0.8),),     # passos do bibliotecário
    3: (("mystic", 0.6, 0.8),),          # lenda do guardião
    4: (),
}

AMBIENCE = ("amb_creak", "amb_thud", "amb_wind", "amb_book")

PLAYER_STRIDE = 46.0     # pixels percorridos entre dois passos
LIB_STRIDE = 40.0
HEAR_RANGE = 380.0       # distância (px) em que ainda se ouve o bibliotecário
CHASE_HOLD = 2.5         # segundos que a música de perseguição segura depois de perder o jogador
ALERT_COOLDOWN = 5.0


def _approach(v, target, step):
    if v < target:
        return min(target, v + step)
    return max(target, v - step)


def _pan(vol, pan):
    """pan -1 (esquerda) .. +1 (direita) -> (volume esquerdo, volume direito)."""
    pan = max(-1.0, min(1.0, pan))
    left = vol * (1.0 - 0.75 * max(0.0, pan))
    right = vol * (1.0 + 0.75 * min(0.0, pan))
    return left, right


def _warn(msg):
    print(f"[áudio] {msg}", file=sys.stderr)


def _safe(fn):
    """Garante que nenhum erro de áudio derrube o jogo. Após vários erros seguidos, desliga o som."""
    @functools.wraps(fn)
    def wrapper(self, *a, **k):
        if not self.enabled:
            return None
        try:
            return fn(self, *a, **k)
        except Exception as e:  # noqa: BLE001 - áudio nunca pode quebrar o jogo
            self._errors += 1
            if self._errors <= 3:
                _warn(f"erro em {fn.__name__}: {e!r}")
            if self._errors >= 8:
                _warn("muitos erros seguidos: áudio desativado nesta sessão.")
                self.enabled = False
            return None
    return wrapper

class _Track:
    """Conjunto de camadas de música que tocam juntas (mesmo tamanho -> ficam sincronizadas)."""

    def __init__(self, name, sounds, channels, loop=True):
        self.name = name
        self.sounds = sounds            # camada -> Sound
        self.channels = channels        # camada -> Channel
        self.loop = loop
        self.default = {l: (1.0 if l in ("main", "base") else 0.0) for l in sounds}
        self._reset_layers()
        self.g = 0.0                    # ganho do grupo (fade da faixa inteira)
        self.g_target = 0.0
        self.g_rate = 0.0
        self.running = False
        self.keep_alive = False         # mantém tocando mudo (usado entre jogo <-> tela secreta)
        self.played = False             # só para faixas sem loop (fanfarras)

    def _reset_layers(self):
        self.gain = dict(self.default)
        self.target = dict(self.default)
        self.rate = {l: 0.0 for l in self.sounds}

    def set_group(self, target, seconds):
        if target == self.g_target:
            return
        self.g_target = target
        self.g_rate = abs(target - self.g) / max(seconds, 0.01)
        if target == 0.0:
            self.played = False

    def set_layer(self, layer, target, seconds):
        if layer not in self.target or self.target[layer] == target:
            return
        self.target[layer] = target
        self.rate[layer] = abs(target - self.gain[layer]) / max(seconds, 0.01)

    def _start(self):
        loops = -1 if self.loop else 0
        # todas as camadas são iniciadas no mesmo instante para ficarem alinhadas
        for l, ch in self.channels.items():
            ch.set_volume(0.0)
            ch.play(self.sounds[l], loops=loops, fade_ms=40)
        self.running = True
        self.played = True

    def _stop(self):
        for ch in self.channels.values():
            ch.stop()
        self.running = False
        self._reset_layers()

    def update(self, dt, master):
        if not self.sounds:
            return
        self.g = _approach(self.g, self.g_target, self.g_rate * dt)
        for l in self.gain:
            self.gain[l] = _approach(self.gain[l], self.target[l], self.rate[l] * dt)

        if not self.running:
            if self.g_target > 0 and (self.loop or not self.played):
                self._start()
        elif not self.loop and not any(ch.get_busy() for ch in self.channels.values()):
            self.running = False                       # a fanfarra terminou sozinha
        elif self.g_target == 0 and self.g <= 0 and not self.keep_alive:
            self._stop()

        if self.running:
            for l, ch in self.channels.items():
                v = self.g * self.gain[l]
                ch.set_volume(master * v * v)          # curva quadrática: fades mais naturais ao ouvido

class AudioManager:
    def __init__(self):
        self.enabled = False
        self.muted = False
        self.scene = None
        self.tracks = {}
        self.sfx = {}
        self._errors = 0
        self._later = []
        self._last_play = {}
        self._last_variant = {}
        self._missing = set()
        self._listener = pygame.math.Vector2(0, 0)
        self.reset_gameplay()

        try:
            if pygame.mixer.get_init() is None:
                pygame.mixer.init(44100, -16, 2, 1024)
            pygame.mixer.set_num_channels(NUM_CHANNELS)
            pygame.mixer.set_reserved(RESERVED)
            self._load_all()
            self.enabled = True
        except Exception as e:  # noqa: BLE001 - sem placa de som etc.: o jogo segue mudo
            _warn(f"áudio indisponível ({e}). O jogo continuará sem som.")

    # ------------------------------------------------------------------ carregamento
    @staticmethod
    def _find(sub, base):
        for ext in _EXTS:
            p = os.path.join(_DIR, sub, base + ext)
            if os.path.isfile(p):
                return p
        return None

    def _load_sound(self, sub, base):
        path = self._find(sub, base)
        if path is None:
            if base not in self._missing:
                self._missing.add(base)
                _warn(f"arquivo não encontrado: audio/{sub}/{base}.wav")
            return None
        try:
            return pygame.mixer.Sound(path)
        except Exception as e:  # noqa: BLE001
            _warn(f"não consegui carregar {path}: {e}")
            return None

    def _load_all(self):
        nxt = iter(range(RESERVED))
        chan = lambda: pygame.mixer.Channel(next(nxt))  # noqa: E731

        def track(name, files, loop=True):
            sounds, channels = {}, {}
            for layer, base in files.items():
                s = self._load_sound("music", base)
                if s is not None:
                    sounds[layer] = s
                    channels[layer] = chan()
            self.tracks[name] = _Track(name, sounds, channels, loop)

        track("menu", {"main": "menu"})
        track("intro", {"main": "intro"})
        track("egg", {"main": "egg"})
        track("victory", {"main": "victory"}, loop=False)
        track("gameover", {"main": "gameover"}, loop=False)
        track("game", GAME_LAYERS)

        self.ch_step_player = chan()
        self.ch_step_lib = chan()
        self.ch_step_player.set_volume(1.0)

        sfx_dir = os.path.join(_DIR, "sfx")
        if os.path.isdir(sfx_dir):
            for fn in sorted(os.listdir(sfx_dir)):
                base, ext = os.path.splitext(fn)
                if ext.lower() not in _EXTS:
                    continue
                s = self._load_sound("sfx", base)
                if s is None:
                    continue
                s.set_volume(SFX_VOL)
                group = re.sub(r"_\d+$", "", base)       # step_walk_1 -> step_walk
                self.sfx.setdefault(group, []).append(s)
        else:
            _warn("pasta audio/sfx não encontrada.")

    # ------------------------------------------------------------------ música por tela
    @_safe
    def set_scene(self, scene):
        """Chame a cada frame com o estado do jogo; só faz algo quando a tela muda."""
        if scene == self.scene:
            return
        self.scene = scene
        wanted = SCENE_TRACKS.get(scene, ())
        self.tracks["game"].keep_alive = scene in ("PLAYING", "EASTER_EGG")
        fade_out = 0.5 if scene in ("VICTORY", "GAMEOVER", "EASTER_EGG") else 1.0
        for name, tr in self.tracks.items():
            if name in wanted:
                tr.set_group(1.0, FADE_IN.get(name, 1.5))
            else:
                tr.set_group(0.0, fade_out)

    @_safe
    def update(self, dt):
        dt = min(dt, 0.1)
        master = 0.0 if self.muted else MUSIC_VOL
        for tr in self.tracks.values():
            tr.update(dt, master)
        if self._later:
            pending = []
            for item in self._later:
                item["t"] -= dt
                if item["t"] <= 0:
                    self.play(item["name"], item["vol"])
                else:
                    pending.append(item)
            self._later = pending
        self._errors = 0                                # chegou aqui sem erro: zera a contagem

    @_safe
    def toggle_mute(self):
        self.muted = not self.muted
        if self.muted:
            for i in range(RESERVED, NUM_CHANNELS):
                pygame.mixer.Channel(i).stop()
            self.ch_step_player.stop()
            self.ch_step_lib.stop()
        return self.muted

    # ------------------------------------------------------------------ efeitos
    def _pick(self, name):
        lst = self.sfx.get(name)
        if not lst:
            if name not in self._missing:
                self._missing.add(name)
                _warn(f"efeito desconhecido ou ausente: {name}")
            return None
        if len(lst) == 1:
            return lst[0]
        choices = [s for s in lst if s is not self._last_variant.get(name)]
        s = random.choice(choices)
        self._last_variant[name] = s
        return s

    @_safe
    def play(self, name, volume=1.0, cooldown=0.04):
        """Toca um efeito. 'cooldown' evita o mesmo som disparar várias vezes seguidas."""
        if self.muted:
            return None
        now = time.monotonic()
        if now - self._last_play.get(name, -9.0) < cooldown:
            return None
        s = self._pick(name)
        if s is None:
            return None
        ch = s.play()
        if ch is not None:
            ch.set_volume(max(0.0, min(1.0, volume)))
        self._last_play[name] = now
        return ch

    @_safe
    def play_at(self, name, pos, max_dist=420.0, volume=1.0, cooldown=0.25):
        """Efeito posicional: some com a distância ao jogador e é 'panoramizado' esquerda/direita."""
        pos = pygame.math.Vector2(pos)
        d = self._listener.distance_to(pos)
        if d >= max_dist:
            return None
        v = volume * (1.0 - d / max_dist) ** 1.4
        if v < 0.03:
            return None
        ch = self.play(name, v, cooldown)
        if ch is not None:
            ch.set_volume(*_pan(v, (pos.x - self._listener.x) / 260.0))
        return ch

    @_safe
    def play_later(self, name, delay, volume=1.0, tag=None):
        self._later.append({"t": float(delay), "name": name, "vol": volume, "tag": tag})

    @_safe
    def intro_page(self, index):
        """Chame ao entrar em cada página da introdução (cancela o efeito pendente da página anterior)."""
        self._later = [x for x in self._later if x["tag"] != "intro"]
        for name, delay, vol in INTRO_CUES.get(index, ()):
            self.play_later(name, delay, vol, tag="intro")

    # ------------------------------------------------------------------ jogabilidade
    def reset_gameplay(self):
        self._step_acc = PLAYER_STRIDE * 0.7
        self._lib_prev = None
        self._lib_acc = 0.0
        self._chase_hold = 0.0
        self._was_chasing = False
        self._alert_cd = 0.0
        self._amb_t = random.uniform(8.0, 14.0)

    @_safe
    def update_gameplay(self, dt, player, librarian, papers):
        """Chame 1x por frame durante o jogo. Cuida de: tensão por folha, perseguição, passos e ambiência."""
        dt = min(dt, 0.1)
        lis = pygame.math.Vector2(player.rect.center)
        self._listener = lis
        game = self.tracks["game"]

        # 1) tensão escalonada: +1 camada de percussão a cada folha coletada (GDD)
        n = max(0, min(int(papers), 5))
        for i in range(1, 6):
            game.set_layer(f"p{i}", 1.0 if i <= n else 0.0, 2.5 if i <= n else 0.8)

        # 2) perseguição (com "histerese" para a música não ficar ligando/desligando)
        chasing = bool(librarian.is_chasing)
        if chasing:
            if not self._was_chasing and self._alert_cd <= 0:
                self.play("alert", 0.9)
                self._alert_cd = ALERT_COOLDOWN
            self._chase_hold = CHASE_HOLD
        else:
            self._chase_hold = max(0.0, self._chase_hold - dt)
        self._was_chasing = chasing
        self._alert_cd = max(0.0, self._alert_cd - dt)
        want = self._chase_hold > 0
        game.set_layer("chase", 1.0 if want else 0.0, 0.4 if want else 1.6)

        if self.muted:
            return

        # 3) passos do jogador (agachado = bem mais baixo e mais lento: furtividade)
        speed = math.hypot(player.vx, player.vy)
        if speed > 1.0:
            self._step_acc += speed * dt
            if self._step_acc >= PLAYER_STRIDE:
                self._step_acc %= PLAYER_STRIDE
                s = self._pick("step_crouch" if player.is_crouching else "step_walk")
                if s is not None:
                    self.ch_step_player.play(s)
        else:
            self._step_acc = PLAYER_STRIDE * 0.7        # o próximo passo sai rápido ao voltar a andar

        # 4) passos do bibliotecário: mais altos quanto mais perto, com pan esquerda/direita
        lp = librarian.pos
        if self._lib_prev is not None:
            d = lp.distance_to(self._lib_prev)
            if d < 30:
                self._lib_acc += d
                if self._lib_acc >= LIB_STRIDE:
                    self._lib_acc %= LIB_STRIDE
                    v = 1.0 - lp.distance_to(lis) / HEAR_RANGE
                    if v > 0.04:
                        v = min(1.0, (v ** 1.4) * (1.15 if chasing else 0.95))
                        l, r = _pan(v, (lp.x - lis.x) / 260.0)
                        s = self._pick("step_heavy")
                        if s is not None:
                            self.ch_step_lib.set_volume(l, r)
                            self.ch_step_lib.play(s)
                            self.ch_step_lib.set_volume(l, r)
            else:
                self._lib_acc = 0.0                     # teleporte (reinício após ser pego)
        self._lib_prev = pygame.math.Vector2(lp)

        # 5) ambiência: rangidos, vento, livros caindo, de vez em quando
        self._amb_t -= dt
        if self._amb_t <= 0:
            self._amb_t = random.uniform(12.0, 26.0)
            v = random.uniform(0.35, 0.65)
            ch = self.play(random.choice(AMBIENCE), v)
            if ch is not None:
                ch.set_volume(*_pan(v, random.uniform(-1.0, 1.0)))