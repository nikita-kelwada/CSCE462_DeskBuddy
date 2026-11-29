#!/usr/bin/env python3
"""
DeskBuddy cat sounds (shared by the app and hardware diagnostics) - synthesized cat sounds + beeps. No extra Python packages (uses aplay).

  python3 -m deskbuddy.cat_sounds              play every sound once
  python3 -m deskbuddy.cat_sounds meow         play one sound by name
  python3 -m deskbuddy.cat_sounds say "hello"  speak text (needs: sudo apt install espeak-ng)
  python3 -m deskbuddy.cat_sounds file x.wav   play a WAV file

Real recordings: drop WAV files into a "cat_sounds" folder next to this file,
named after a sound (meow.wav, purr.wav, hiss.wav, mew.wav, trill.wav ...).
They are used instead of the synthesized version automatically.

From other code:
  from deskbuddy import cat_sounds as sounds
  sounds.preload()       # once at startup, so the first play has no delay
  sounds.play("meow")    # returns instantly, plays in the background
"""
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import time
import wave
from .paths import ASSETS

RATE = 22050
VOLUME = 0.5            # 0-1 peak level of the generated sounds
DRIVE = 1.5             # loudness boost: soft-clips peaks so quiet parts get louder (1 = off, 4 = very loud/crunchy)
SYSTEM_VOLUME = "75%"  # Pi output mixer level, set on preload(); None to leave it alone
CACHE = "/tmp/deskbuddy_sounds"
# Pi 3.5 mm headphone jack. Card name (not number) so it survives HDMI cards being renumbered.
# Set to None to use the system default instead.
AUDIO_OUT = "plughw:CARD=Headphones,DEV=0"
CUSTOM_DIR = str(ASSETS / "cat_sounds")

_proc = None


# ---------------- synth helpers ----------------
def _env(i, n, attack, release):
    """Linear attack/release envelope, attack/release as fractions of n."""
    a, r = max(1, int(n * attack)), max(1, int(n * release))
    return min(1.0, i / a, (n - i) / r)


def _tones(notes):
    """Beeps: list of (freq Hz, seconds); 0 Hz = silence."""
    out = []
    for freq, dur in notes:
        n = int(RATE * dur)
        for i in range(n):
            out.append(0.0 if freq == 0 else
                       _env(i, n, 0.05, 0.05) * math.sin(2 * math.pi * freq * i / RATE))
    return out


def _meow(f_start=500, f_peak=850, f_end=550, dur=0.8, peak_at=0.35):
    """Pitch rises then falls; tone goes dark-bright-dark like 'm-eee-ow'."""
    n = int(RATE * dur)
    out, phase = [], 0.0
    for i in range(n):
        t = i / n
        if t < peak_at:
            f = f_start + (f_peak - f_start) * math.sin(t / peak_at * math.pi / 2)
        else:
            f = f_peak + (f_end - f_peak) * ((t - peak_at) / (1 - peak_at)) ** 1.2
        f *= 1 + 0.015 * math.sin(2 * math.pi * 6 * i / RATE)     # slight vibrato
        phase += 2 * math.pi * f / RATE
        bright = math.sin(math.pi * t) ** 0.8                       # 0 at the 'm'/'w', 1 in the middle
        s = sum(math.sin(k * phase) / k ** (2.2 - 1.4 * bright) for k in range(1, 9))
        out.append(s * _env(i, n, 0.08, 0.3))
    return out


def _trill(dur=0.4):
    """'Mrrp': short rising chirp with a rolled-r flutter."""
    n = int(RATE * dur)
    out, phase = [], 0.0
    for i in range(n):
        t = i / n
        f = 420 + 380 * t ** 0.7
        phase += 2 * math.pi * f / RATE
        flutter = 0.55 + 0.45 * math.sin(2 * math.pi * 30 * i / RATE) if t < 0.6 else 1.0
        s = sum(math.sin(k * phase) / k ** 1.6 for k in range(1, 7))
        out.append(s * flutter * _env(i, n, 0.1, 0.3))
    return out


def _purr(dur=2.4):
    """Low rumble pulsing ~26 Hz, louder on the 'exhale'."""
    n = int(RATE * dur)
    out, lp = [], 0.0
    for i in range(n):
        time_s = i / RATE
        lp += 0.15 * (random.uniform(-1, 1) - lp)                   # low-passed noise
        pulse = max(0.0, math.sin(2 * math.pi * 26 * time_s)) ** 3
        breath = 0.45 + 0.55 * abs(math.sin(math.pi * time_s / 1.2))
        body = 0.35 * math.sin(2 * math.pi * 52 * time_s)
        out.append((lp * 3 + body) * pulse * breath * _env(i, n, 0.05, 0.1))
    return out


def _hiss(dur=0.7):
    """Sharp high noise burst that fades."""
    n = int(RATE * dur)
    out, lp = [], 0.0
    for i in range(n):
        x = random.uniform(-1, 1)
        lp += 0.3 * (x - lp)
        hp = x - lp                                                  # keep the high part
        decay = math.exp(-2.5 * i / n)
        out.append(hp * decay * _env(i, n, 0.03, 0.1))
    return out


SOUNDS = {
    # cat
    "meow":    lambda: _meow(),
    "mew":     lambda: _meow(700, 1200, 950, 0.35, 0.4),            # short kitten mew
    "meow_sad": lambda: _meow(650, 700, 380, 1.0, 0.2),
    "meow_ask": lambda: _meow(450, 600, 900, 0.6, 0.6),             # rising, like a question
    "trill":   lambda: _trill(),
    "purr":    lambda: _purr(),
    "hiss":    lambda: _hiss(),
    # beeps
    "beep":    lambda: _tones([(1000, 0.10)]),
    "error":   lambda: _tones([(400, 0.15), (300, 0.30)]),
}


# ---------------- files + playback ----------------
def _write(samples, path):
    peak = max(1e-9, max(abs(s) for s in samples))
    norm = math.tanh(DRIVE) if DRIVE > 0 else 1.0
    frames = bytearray()
    for s in samples:
        x = s / peak
        if DRIVE > 0:
            x = math.tanh(DRIVE * x) / norm          # soft clip -> louder without harsh distortion
        v = int(32767 * VOLUME * x)
        frames += struct.pack("<hh", v, v)        # same on left + right channel
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))


def _path(name):
    custom = os.path.join(CUSTOM_DIR, f"{name}.wav")
    if os.path.exists(custom):
        return custom
    os.makedirs(CACHE, exist_ok=True)
    p = os.path.join(CACHE, f"{name}_v{int(VOLUME * 100)}_d{int(DRIVE * 10)}.wav")
    if not os.path.exists(p):
        _write(SOUNDS[name](), p)
    return p


def _start(cmd, wait):
    """Stop whatever is playing, start the new sound."""
    global _proc
    if _proc and _proc.poll() is None:
        _proc.terminate()
    _proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if wait:
        _proc.wait()


def _aplay(path):
    return ["aplay", "-q"] + (["-D", AUDIO_OUT] if AUDIO_OUT else []) + [path]


def playing():
    return bool(_proc and _proc.poll() is None)


def stop():
    if _proc and _proc.poll() is None:
        _proc.terminate()


def play(name, wait=False):
    if name not in SOUNDS and not os.path.exists(os.path.join(CUSTOM_DIR, f"{name}.wav")):
        print(f"unknown sound '{name}'. options: {', '.join(SOUNDS)}")
        return
    _start(_aplay(_path(name)), wait)


def play_file(path, wait=False):
    _start(_aplay(path), wait)


def say(text, wait=False):
    tts = shutil.which("espeak-ng") or shutil.which("espeak")
    if not tts:
        print("no text-to-speech installed: sudo apt install espeak-ng")
        return
    out = os.path.join(CACHE, "say.wav")
    os.makedirs(CACHE, exist_ok=True)
    subprocess.run([tts, "-s", "150", "-w", out, text], stderr=subprocess.DEVNULL)
    _start(_aplay(out), wait)


def set_system_volume(level=None):
    """Turn the Pi's output mixer up (bcm2835 jack control is called PCM)."""
    level = level or SYSTEM_VOLUME
    if not level or not shutil.which("amixer"):
        return
    card = AUDIO_OUT.split("CARD=")[1].split(",")[0] if AUDIO_OUT and "CARD=" in AUDIO_OUT else None
    for ctrl in ("PCM", "Master", "Headphone"):
        cmd = ["amixer", "-q"] + (["-c", card] if card else []) + ["sset", ctrl, level]
        if subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
            return


def preload():
    """Render all sounds now (first time takes a few seconds, then cached in /tmp)."""
    set_system_volume()
    for name in SOUNDS:
        _path(name)


if __name__ == "__main__":
    args = sys.argv[1:]
    set_system_volume()
    if not args:
        for name in SOUNDS:
            print(name)
            play(name, wait=True)
            time.sleep(0.3)
    elif args[0] == "say":
        say(" ".join(args[1:]) or "Hello, I am Desk Buddy", wait=True)
    elif args[0] == "file" and len(args) > 1:
        play_file(args[1], wait=True)
    else:
        play(args[0], wait=True)
