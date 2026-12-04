# starter-bot

The moderation bot that ships inside the APK, source only. No bundler needed to run it on a PC.

## On a computer

```
python selftest.py                      # 72 checks, no token, no network
set DISCORD_TOKEN=your-token-here       # or BOT_TOKEN, both are read
python main.py
```

Invite the bot with the `applications.commands` and `bot` scopes, then run `/setup` in the server. It wants a gate role, a verified role, a jail role, a log channel, a strike threshold and a jail length. It syncs the slash commands to that guild and prints what it synced.

## On a phone, inside the APK

Put this folder in `app/src/main/assets/scripts/` (the app copies assets out on first run), point the app at it and press Run. The log on screen is the only console you get, so the first line you want is the ready line with `guilds: 1` and the db path.

## Commands

| command | who | what |
|---|---|---|
| `/setup` | admin | roles, log channel, threshold, jail minutes, `staff_verify_only` |
| `/verify` | member | self-verify, or verify a named member if you have Manage Roles |
| `/strike` | staff | strike a member; at the threshold they get jailed |
| `/strikes` | staff | a member's strike history |
| `/unjail` | staff | remove the gate role and let them back in |
| `/sync` | admin | resync slash commands for this guild |

Strikes are global per user, the log keeps who struck whom and where, and the threshold is per guild.

## Three traps

- Sync lives in `on_ready`, `on_guild_join`, `/setup` and `/sync`. It does not live in `setup_hook`, where `self.guilds` is still empty.
- `self_verify_allowed` fails closed: an age-gated guild, or an unknown nsfw flag, needs staff. Only a normal guild is self-serve.
- The strike guard runs before any write. Targeting the bot itself, or a user who left the guild, is refused and leaves no half-written row.

MIT.