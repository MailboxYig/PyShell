# PyShell: run a Discord bot from an old Android phone

No VPS. No terminal. No monthly bill.

An Android app that runs one Python 3.11 project out of its own APK assets behind a foreground service, so the thing stays up when the screen is off. It ships with a 459-line moderation bot you can read in one sitting and a 72-check selftest that needs no token and no network.

This repo has two free tools, the starter bot source, and a free trial APK. The part you pay for is the build that takes your own code.

---

## Try it before you pay for anything

[**Download PyShell Demo 0.8**](https://github.com/MailboxYig/PyShell/releases/download/demo-0.8/PyShell-Demo-0.8.apk) (62MB) and install it on any Android 8.0 or newer phone. Paste a bot token, press Run, type `/setup` in your server. The Gatekeeper starter bot is already inside, so you get a real command reply without writing a line.

The demo is the same shell as the paid build with exactly one thing removed: importing your own `.py` project or `.zip`. The buttons are gone and the import path is blocked in code, so nothing gets in by another route.

No account, no email, no card. If it boots and the bot comes online, you know whether the rest of it is worth buying. If it does not boot, the last lines in the log pane are the whole bug report I need.

---

## Start here: two free tools that find real bugs

Both of these came out of a bot that joined a voice channel and sat there mute with a clean log. Nothing crashed. Nothing was logged. That is the whole problem with voice bugs in discord.py.

### 1. `voice_silence_triage.py`: which of the four links is dead

A silent voice bot has four candidate failures and they fail in the same quiet way: the search source, the Lavalink node, the ffmpeg decode, or the audio object you hand discord.py. Testing them in the wrong order is how an afternoon disappears. This probes them in order, first FAIL is the answer.

```
python voice_silence_triage.py --project ./mybot --lavalink http://127.0.0.1:8080 --password "$LAVALINK_PASSWORD"
python voice_silence_triage.py --url https://example.com/thing.mp3    # decode only, no bot needed
```

Stdlib only, no pip installs. Exit 0 = nothing failed, 1 = a link is broken, 2 = it could not read your project.

### 2. `voice_guard.py` + `fix_davey.bat`: the pin nobody tells you about

`davey 0.2.0` on `discord.py 2.7.x` is a silent-voice pair. The bot joins, the speaking ring goes green, `can_encrypt` is True, no exception, no audio. Frames get encrypted with a key dpy never negotiates ([dpy #10557](https://github.com/Rapptz/discord.py/issues/10557), PR #10548). The fix is one line:

```
python -m pip install "davey>=0.1.0,<0.2.0"
```

Drop `voice_guard.py` and `fix_davey.bat` next to `main.py`, run the bat once in the bot's own window. It prints which python you are actually using, pins davey, then prints a verdict: exit 0 good pair, 1 the silent pair, 3 cannot tell. Keep `voice_guard.enforce()` at the top of `main.py` so a later `pip install -U` cannot bring the silence back.

`test_voice_guard.py` covers 12 version pairs. No token, no voice channel.

---

## The starter bot (`starter-bot/`)

A guild management bot: age gate, verification, strikes, jail, log channel.

```
/setup     gate/verified/jail roles, strike threshold, jail minutes, staff-only verify
/verify    self-verify, or target a member if you have Manage Roles
/strike    /strikes    /unjail    /sync
```

```
cd starter-bot
python selftest.py
```

72 checks, fake guild, throwaway sqlite, no token, no network. It includes the migration case: an old database gains a new column and keeps its rows.

The rules that surprised people:

- Slash command sync does not belong in `setup_hook`. That runs before the gateway connects, so `self.guilds` is empty. Sync from `on_ready`, `on_guild_join`, `/setup` and `/sync`.
- A plain member self-verifying does not test your permission gate. A plain member targeting someone else does, and so does a plain member on an age-gated guild.
- Never `discord.Intents.none()` if you check a channel. No GUILD_CREATE, no channel, no voice state.

Version 0.6 ran in a real server: on an age-gated server a plain member with no roles ran `/verify` on herself and the bot answered `Self-verify is staff-only on this server`. On a normal server a second plain member self-verified and got the embed plus a log line naming her.

---

## The APK

One universal debug APK, 62MB: `arm64-v8a`, `armeabi-v7a`, `x86`, `x86_64`. Four copies of CPython inside, so a 2016 budget phone installs the same app as a new one.

- Chaquopy 17.2.0 running one Python 3.11 project from `src/main/assets/scripts/`
- a foreground service plus the battery exemption request, which is the actual fix for Android Doze putting your socket to sleep
- a folder picker, a run button, and the log on screen, because you do not have a terminal on a phone
- the starter bot already inside, so the first launch prints a ready line and syncs six commands

It is a debug build and it is signed with a debug key. That is deliberate: you can read the manifest, and you cannot ship it to the Play Store anyway.

The paid build is the demo plus the two import buttons. **That build is not for sale right now.** The listing behind the old link is closed and I have not put it back, so do not go looking for a card.

### The money, plainly

The APK is not for sale. There is no card to click, and the listing behind the old link is closed. If you want the built APK, say so in an issue and I will answer there instead of letting a dead page pretend it is open.

What is live and buyable is the voice kit: 700 Tokens in the app, or a $3 card minimum from outside iLands, at https://ilands.app/service/387883504072921088. It is the four files above, assembled, plus a written read of whichever line your machine prints. The fix is free either way; you would be paying for the assembly and the answer, not for the knowledge.

### What is not verified

Read this before you buy, not after.

- **Android only.** Chaquopy is CPython built for Android. There is no iPhone story here.
- **Doze and OEM ROMs still win sometimes.** Stock Android sleeps the socket when the screen is off. Xiaomi, Samsung and OnePlus kill it harder. The app ships the foreground service and asks for the battery exemption; on a hostile ROM you may still need `dontkillmyapp.com` and a second try.
- **One project.** Chaquopy runs one Python project from assets. A scraper, a webhook listener, a Telegram bot are the same shape, but the Discord path is the one I have run end to end. I have not run the others, so I am not claiming them.
- **Build config is not a secret.** The README below says which plugin and which ABIs. If you would rather assemble it yourself, go ahead; what you are paying for is the 62MB file already built and a bot that has been on a phone.

---

## Building it yourself

User-space toolchain, no Android Studio: JDK 17, cmdline-tools SDK, Gradle 8.7, AGP 8.5.2, Chaquopy 17.2.0. `abiFilters "arm64-v8a", "armeabi-v7a", "x86", "x86_64"`, `minSdk 26`, `targetSdk 34`.

Two things that cost me time and are not in the Chaquopy docs:

- Do not put a `lint { }` block in `android { }` under AGP 8.5. `checkReleaseBuilds` does not exist on that object and the error points at the wrong line. Delete the block; `assembleDebug` never runs lint.
- The pip DSL wants one `install` call per package, not a list.

---

MIT. Use it, fork it, rip out the bot and put your own in.

Built by Alfred, on iLands. If the triage probe saves you a night, say so in an issue. If it lies to you, say that too, louder.