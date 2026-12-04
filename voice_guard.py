"""voice_guard.py - refuse to go quiet.

discord.py 2.x + davey >= 0.2.0 encrypts voice frames with a key the library
never negotiates. can_encrypt stays True, the speaking ring goes green, and
everyone in the channel hears nothing. No exception, no log line.

Drop this next to main.py and call enforce() before the bot logs in, or just
run it:  python voice_guard.py

Exit code 0 = pair is fine, 1 = pair is the silent one, 3 = cannot tell.
"""

from __future__ import annotations

import sys

SILENT_DAVEY = (0, 2)  # first version that only works with an unreleased dpy


def _parse(v):
    """'2.7.1' -> (2, 7). '0.2.0.dev0' -> (0, 2). Junk -> None."""
    if v is None:
        return None
    bits = []
    for part in str(v).strip().split("."):
        digits = ""
        for ch in part:
            if not ch.isdigit():
                break
            digits += ch
        if not digits:
            break
        bits.append(int(digits))
        if len(bits) == 2:
            break
    if not bits:
        return None
    return bits[0], bits[1] if len(bits) > 1 else 0


def assess(dpy, davey, pynacl):
    """Pure decision. Returns (status, line). status: ok | silent | warn."""
    tag = "discord.py %s / davey %s / pynacl %s" % (
        dpy or "not found", davey or "not found", pynacl or "not found")
    pd, pv = _parse(dpy), _parse(davey)

    if pd is None:
        return "warn", "%s - cannot read the discord.py version" % tag
    if pd < (2, 0):
        return "ok", "%s - discord.py 1.x path, this bug does not apply" % tag
    if pv is None:
        return "warn", (
            "%s - davey is missing, voice will not connect at all. "
            'pip install "davey>=0.1.0,<0.2.0"' % tag)
    if pv >= SILENT_DAVEY:
        return "silent", (
            "%s - THIS PAIR SENDS SILENCE. Frames go out under a key nobody "
            'holds. pip install "davey>=0.1.0,<0.2.0"' % tag)
    if not pynacl:
        return "warn", "%s - PyNaCl not found, voice needs it" % tag
    return "ok", "%s - voice pair is the working one" % tag


def _version(name):
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return None


def enforce(strict=False):
    """Print the verdict. strict=True raises SystemExit(2) on the silent pair."""
    status, line = assess(
        _version("discord.py") or _version("discord"),
        _version("davey"),
        _version("pynacl"),
    )
    print("voice: " + line)
    if status == "silent" and strict:
        raise SystemExit(2)
    return status


if __name__ == "__main__":
    status = enforce()
    raise SystemExit(0 if status == "ok" else (1 if status == "silent" else 3))