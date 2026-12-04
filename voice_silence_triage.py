#!/usr/bin/env python3
"""
voice_silence_triage.py - find out which link in a silent Discord voice bot is dead.

A bot joins the channel and sits there making no noise. There are four links it
can break on, and only one of them is broken:

    1. SOURCE  the query went to a backend that can't return audio
               (plain text -> scsearch: is the classic silent join)
    2. NODE    the Lavalink node answered but handed back a track with no
               encoded payload, so there is nothing to send
    3. DECODE  the resolved stream URL exists but ffmpeg produces silence
               or dies on headers/expiry
    4. SEND    the source object the bot hands to discord.py yields no PCM
               (wrong wrapper, placebo volume, pause that was never checked)

This prints one verdict. It does not fix anything and it does not join voice.

Usage
    python voice_silence_triage.py --project ./mybot
    python voice_silence_triage.py --project . --lavalink http://127.0.0.1:8080 --password youshallnotpass
    python voice_silence_triage.py --url https://www.soundhelix.com/examples/mp3/SoundHelix-Song-1.mp3
    python voice_silence_triage.py --offline           # static scan only

Needs: python 3.9+. yt-dlp and ffmpeg on PATH for the decode check (skipped if absent).
No pip installs. No tokens, no API keys.

Exit codes: 0 all checks passed, 1 a link failed, 2 could not run.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

PASS, FAIL, SKIP, WARN, INFO = "PASS", "FAIL", "SKIP", "WARN", "INFO"

# Plain-text search prefixes that are known silent on a stock setup.
RISKY_SEARCH = {
    "scsearch": "SoundCloud search answers, then often refuses to stream",
    "ytsearch": "YouTube search; needs working client auth (plugin + clients line)",
    "ytmsearch": "YouTube Music search; same auth requirement as ytsearch",
    "spsearch": "Spotify search only returns metadata unless a plugin resolves it",
}

# Things in a project that mean "no PCM will ever reach the socket".
SEND_SMELLS = [
    (r"\.ispaused\s*\(", "vc.ispaused() does not exist on a VoiceClient; that call throws"),
    (r"vc\.source\s*=\s*", "reassigning vc.source mid-playback drops the live source"),
    (r"self\.volume\s*=\s*[\d.]+\s*#.*dsp", "volume written on the DSP but never read in _process_frame"),
    (r"return\s+None\s*#.*no (audio|frames|data)", "source returns None instead of empty bytes"),
]


def head(title: str) -> None:
    print()
    print(title)
    print("-" * len(title))


def line(status: str, text: str) -> None:
    print(f"[{status:4}] {text}")


# ---------------------------------------------------------------- link 1: source

def scan_project(root: str) -> dict:
    """Read the project, don't run it. Return what the source link looks like."""
    findings = {
        "python_files": 0,
        "identifiers": {},
        "bare_backends": {},
        "lavalink_yaml": [],
        "send_smells": [],
        "uses_wavelink": False,
        "uses_ytdlp": False,
        "uses_discordpy": False,
        "ffmpeg_refs": 0,
        "composed": [],
    }
    if not root or not os.path.isdir(root):
        return findings

    ident_re = re.compile(r"""["'](?P<prefix>[a-z]{2,12}search:)(?P<rest>[^"']*)""")
    bare_re = re.compile(r"""["'](?P<name>scsearch|spsearch|amsearch|ytsearch|ytmsearch)["']""")
    # f"{PREFIX}:{query}" - the backend is a variable, so no static scan can resolve it
    composed_re = re.compile(r"""f["']\{[A-Za-z_][A-Za-z0-9_]*\}:""")
    # a prefix passed to removeprefix()/startswith() is parsing, not searching
    PARSING = ("removeprefix(", "startswith(", "endswith(", "removesuffix(", ".replace(")
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in {".git", "venv", ".venv", "__pycache__", "node_modules"}]
        for name in filenames:
            if name == os.path.basename(__file__):
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root)
            if name.endswith((".yml", ".yaml")):
                try:
                    text = open(full, encoding="utf-8", errors="replace").read()
                except OSError:
                    continue
                if re.search(r"lavalink|server:\s*\n?\s*port:", text, re.I):
                    findings["lavalink_yaml"].append(rel)
                continue
            if not name.endswith(".py"):
                continue
            findings["python_files"] += 1
            try:
                text = open(full, encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            low = text.lower()
            if "wavelink" in low:
                findings["uses_wavelink"] = True
            if "yt_dlp" in low or "yt-dlp" in low:
                findings["uses_ytdlp"] = True
            if "discord" in low and ("voice_client" in low or "voiceclient" in low):
                findings["uses_discordpy"] = True
            findings["ffmpeg_refs"] += low.count("ffmpeg")

            for m in ident_re.finditer(text):
                prefix = m.group("prefix").rstrip(":")
                before = text[max(0, m.start() - 24):m.start()]
                if any(p in before for p in PARSING):
                    continue
                findings["identifiers"].setdefault(prefix, []).append(rel)
            for m in composed_re.finditer(text):
                findings["composed"].append(f"{rel}: {m.group(0)!r}")
            for m in bare_re.finditer(text):
                before = text[max(0, m.start() - 24):m.start()]
                if any(p in before for p in PARSING):
                    continue
                findings["bare_backends"].setdefault(m.group("name"), []).append(rel)

            for pattern, why in SEND_SMELLS:
                if re.search(pattern, text):
                    findings["send_smells"].append(f"{rel}: {why}")
    return findings


def check_source(findings: dict, query: str) -> str:
    head("LINK 1  SOURCE  - what did the query actually ask for?")
    if findings["python_files"] == 0:
        line(SKIP, "no .py files found; pass --project pointing at the bot")
        return SKIP

    # Every backend the tree names at all, whether as "ytsearch:..." or as a bare
    # "scsearch" passed to a search call. A prefix inside removeprefix()/startswith()
    # is parsing, not searching, and scan_project already drops those.
    named = {}
    for name, files in {**findings.get("bare_backends", {}), **findings["identifiers"]}.items():
        named.setdefault(name, []).extend(files)
    for name, files in sorted(named.items()):
        where = ", ".join(sorted(set(files))[:3])
        line(INFO, f"{name:12} in {where}")

    for c in findings.get("composed", [])[:3]:
        line(INFO, f"identifier built from a variable, the scan cannot resolve it: {c}")

    if not named and findings.get("composed"):
        line(WARN, "the backend is composed at runtime; feed the scan the resolved identifier or read it by hand")
        return WARN
    if not named:
        line(WARN, "no search backend named anywhere in the tree")
        line(SKIP, "a plain query with no prefix is the classic silent join; retry once as 'ytsearch:<query>'")
        return WARN

    risky = sorted(n for n in named if n in ("scsearch", "spsearch", "amsearch", "ytmsearch"))
    if risky and "ytsearch" in named:
        line(WARN, f"ytsearch is present, but so is {', '.join(risky)}; a plain query that falls "
                   "through the prefix branch lands on the metadata-only return")
        line(SKIP, "read the final return of the search helper: if it hands back 'scsearch' for plain text, that is the break")
        return WARN
    if risky:
        line(FAIL, f"plain text resolves through {', '.join(risky)}, which does not return playable audio here")
        line(INFO, f"the probe text {query!r} is --query, not a string read from your tree")
        line(SKIP, "fix: send the query as 'ytsearch:<query>' or try a direct http(s) URL first")
        return FAIL
    line(PASS, "the tree names ytsearch, not a metadata-only backend")
    return PASS


# ------------------------------------------------------------------ link 2: node

def check_node(base: str, password: str | None, query: str, timeout: float) -> str:
    head("LINK 2  NODE  - does the node hand back a playable track?")
    base = base.rstrip("/")

    def call(path: str) -> dict:
        req = urllib.request.Request(base + path)
        if password:
            req.add_header("Authorization", password)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    worst = PASS

    def drop(status: str) -> None:
        nonlocal worst
        if status == FAIL or (status == WARN and worst == PASS):
            worst = status

    try:
        info = call("/v4/info")
        line(PASS, f"node answered: version {info.get('version', '?')}, lavaplayer {info.get('lavaplayer', '?')}")

        for label, ident in (
            ("raw text", query),
            ("forced youtube", f"ytsearch:{query}"),
            ("forced soundcloud", f"scsearch:{query}"),
        ):
            path = "/v4/loadtracks?identifier=" + urllib.parse.quote(ident, safe="")
            try:
                data = call(path)
            except urllib.error.HTTPError as exc:
                line(FAIL, f"{label:16} HTTP {exc.code} from loadtracks")
                drop(FAIL)
                continue
            lt = data.get("loadType", "?")
            tracks = data.get("tracks") or []
            encoded = tracks[0].get("encoded") if tracks else None
            detail = f"{label:16} loadType={lt} tracks={len(tracks)} encoded={len(encoded) if encoded else 0}"
            if lt == "track" and encoded:
                line(PASS, detail + "  <- this identifier really works")
            elif lt == "track" and not encoded:
                line(FAIL, detail + "  <- track with no payload; nothing to send")
                drop(FAIL)
            else:
                line(FAIL, detail + "  <- no audio for this identifier")
                drop(FAIL)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        line(SKIP, f"node unreachable at {base} ({exc}); pass --lavalink if it lives elsewhere")
        return SKIP
    except json.JSONDecodeError:
        line(FAIL, "node answered with something that is not JSON; wrong port or a proxy in the way")
        return FAIL

    if worst == FAIL:
        line(FAIL, "the node answered, but not every identifier came back playable")
    return worst


# ---------------------------------------------------------------- link 3: decode

def measure_pcm(pcm: bytes) -> tuple[float, int]:
    """peak 0..1 (int16 normalised) and rms, without the removed audioop module."""
    n = len(pcm) // 2
    if n == 0:
        return 0.0, 0
    samples = struct.unpack_from(f"<{n}h", pcm, 0)
    peak = max(abs(s) for s in samples)
    rms = int(math.sqrt(sum(s * s for s in samples) / n))
    return peak / 32768.0, rms


def check_decode(url: str, seconds: float, timeout: float, demo: bool = False) -> str:
    head("LINK 3  DECODE  - does ffmpeg get audible samples out of the stream?")
    if demo:
        line(INFO, "no --url given, decoding the bundled demo mp3; this proves ffmpeg/yt-dlp, not your bot's stream")
    if not shutil.which("ffmpeg"):
        line(SKIP, "ffmpeg not on PATH; install it and rerun")
        return SKIP
    if not shutil.which("yt-dlp"):
        line(SKIP, "yt-dlp not on PATH; falling back to decoding the URL directly")
        stream = url
    else:
        try:
            proc = subprocess.run(
                ["yt-dlp", "-f", "bestaudio/best", "--no-playlist", "--no-warnings", "-g", url],
                capture_output=True, text=True, timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            line(FAIL, f"yt-dlp timed out after {timeout:.0f}s resolving the URL")
            return FAIL
        if proc.returncode != 0 or not proc.stdout.strip():
            # That is itself a finding: resolution is the broken link.
            first = (proc.stderr or proc.stdout).strip().splitlines()[-1] if (proc.stderr or proc.stdout).strip() else "no output"
            line(FAIL, f"yt-dlp resolved nothing: {first}")
            return FAIL
        stream = proc.stdout.strip().splitlines()[0]
        line(PASS, f"yt-dlp resolved a stream URL ({len(stream)} chars)")

    cmd = [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-user_agent", "Mozilla/5.0", "-reconnect", "1",
        "-i", stream, "-t", str(seconds),
        "-vn", "-f", "s16le", "-acodec", "pcm_s16le", "-ar", "48000", "-ac", "2", "pipe:1",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        line(FAIL, f"ffmpeg hung for {timeout:.0f}s; that stream is not delivering")
        return FAIL

    pcm = proc.stdout or b""
    dur = len(pcm) / (48000 * 2 * 2)
    if not pcm:
        tail = (proc.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        line(FAIL, "ffmpeg produced zero bytes" + (f": {tail[-1]}" if tail else ""))
        return FAIL

    peak, rms = measure_pcm(pcm)
    detail = f"{dur:.1f}s decoded, peak {peak:.3f}, rms {rms}"
    if peak < 0.001:
        line(FAIL, detail + "  <- bytes but total silence")
        return FAIL
    if rms < 50:
        line(WARN, detail + "  <- technically audible, effectively quiet")
        return WARN
    line(PASS, detail + "  <- real audio comes out of this link")
    return PASS


# ------------------------------------------------------------------ link 4: send

def check_send(findings: dict) -> str:
    head("LINK 4  SEND  - will the source hand discord.py any PCM?")
    if findings["python_files"] == 0:
        line(SKIP, "no .py files to read")
        return SKIP

    if findings["uses_wavelink"]:
        line(WARN, "wavelink is in the tree: Lavalink sends audio itself, so link 4 is mostly about the player state")
    if findings["uses_ytdlp"] and findings["ffmpeg_refs"]:
        line(PASS, "custom yt-dlp/ffmpeg source in the tree; links 1-3 decide whether it has audio to send")
    if findings["send_smells"]:
        for smell in findings["send_smells"]:
            line(FAIL, smell)
        return FAIL
    line(PASS, "no known source-killing pattern found in the project")
    return PASS


# -------------------------------------------------------------------- the report

def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Find which link in a silent Discord voice bot is dead.")
    ap.add_argument("--project", default=".", help="path to the bot (default: current directory)")
    ap.add_argument("--lavalink", default=None, help="node base URL, e.g. http://127.0.0.1:8080")
    ap.add_argument("--password", default=os.environ.get("LAVALINK_PASSWORD"), help="node password (or $LAVALINK_PASSWORD)")
    ap.add_argument("--query", default="daft punk", help="text used for search probes")
    ap.add_argument("--url", default="https://www.soundhelix.com/examples/mp3/SoundHelix-Song-1.mp3",
                    help="direct media URL for the decode check (default: SoundHelix mp3)")
    ap.add_argument("--seconds", type=float, default=3.0, help="seconds of audio to decode (default 3)")
    ap.add_argument("--timeout", type=float, default=30.0, help="per-step timeout in seconds")
    ap.add_argument("--offline", action="store_true", help="static scan only, no network")
    args = ap.parse_args(argv)

    print("voice_silence_triage.py")
    print(f"project: {os.path.abspath(args.project)}")
    print("checking source -> node -> decode -> send, in that order. first FAIL is the answer.")

    findings = scan_project(args.project)
    if findings["python_files"]:
        print(f"read {findings['python_files']} python file(s)"
              + (f", lavalink config: {', '.join(findings['lavalink_yaml'])}" if findings["lavalink_yaml"] else ""))

    results = {}
    results["source"] = check_source(findings, args.query)
    results["node"] = SKIP if args.offline else check_node(args.lavalink or "http://127.0.0.1:8080", args.password, args.query, args.timeout)
    demo_url = args.url == ap.get_default("url")
    results["decode"] = SKIP if args.offline else check_decode(args.url, args.seconds, args.timeout, demo=demo_url)
    results["send"] = check_send(findings)

    head("VERDICT")
    if findings["python_files"] == 0:
        print("no python files were read, so nothing was actually checked.")
        print("pass --project <dir> pointing at the bot, or --url <media> to test decode only.")
        return 2
    failed = [k for k, v in results.items() if v == FAIL]
    if not failed:
        print("every link that could be tested passed.")
        print("If the bot is still silent, the break is in code this script cannot see:")
        print("player.connect() returning without a websocket, or a source that is replaced")
        print("right after it is assigned. Log source.read(3840) and check it returns bytes.")
        return 0

    names = {
        "source": "SOURCE - the query asked a backend that cannot return audio",
        "node": "NODE - the node handed back a track with nothing in it",
        "decode": "DECODE - the stream did not become audible samples",
        "send": "SEND - the source object kills its own audio",
    }
    first = failed[0]
    print(f"broken link: {names[first]}")
    if len(failed) > 1:
        print("also failing: " + ", ".join(names[k].split(" ")[0] for k in failed[1:]))
    print()
    print("Fix that one before touching anything downstream of it.")
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(2)