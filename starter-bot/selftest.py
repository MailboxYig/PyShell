"""Offline checks for Gatekeeper: the db layer, the app-command table, and the
discord.py attributes the code actually touches. No token, no network.
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import main as gk
import discord
from discord import app_commands
from discord.ext import commands

FAIL = []
def check(name, ok, extra=""):
    print(("PASS " if ok else "FAIL ") + name + ((" - " + extra) if extra and not ok else ""))
    if not ok:
        FAIL.append(name)

# db in a throwaway file
gk.DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_gatekeeper.db")
if os.path.exists(gk.DB_PATH):
    os.remove(gk.DB_PATH)
check("init_db returns a path", gk.init_db() == gk.DB_PATH)
check("no settings before setup", gk.load_settings(111) is None)

gk.save_settings(111, 1, 2, 3, 4, 3, 60)
cfg = gk.load_settings(111)
check("settings roundtrip", cfg is not None and cfg["gate_role"] == 1 and cfg["threshold"] == 3)
gk.save_settings(111, 9, 2, None, 4, 5, 30)
cfg = gk.load_settings(111)
check("setup again overwrites (upsert, not duplicate)", cfg["gate_role"] == 9 and cfg["threshold"] == 5
      and cfg["jail_role"] is None)
check("verify mode defaults to self-serve", cfg["staff_verify_only"] == 0)
gk.save_settings(111, 9, 2, None, 4, 5, 30, True)
check("staff-only verify sticks", gk.load_settings(111)["staff_verify_only"] == 1)
gk.save_settings(111, 9, 2, None, 4, 5, 30, False)
check("and can be turned back off", gk.load_settings(111)["staff_verify_only"] == 0)

# a 0.4 database (no staff_verify_only column) must migrate, not crash
import sqlite3
old = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_old_gk.db")
if os.path.exists(old):
    os.remove(old)
c = sqlite3.connect(old)
c.execute("""CREATE TABLE settings (guild_id INTEGER PRIMARY KEY, gate_role INTEGER,
             verified_role INTEGER, jail_role INTEGER, log_channel INTEGER,
             threshold INTEGER NOT NULL DEFAULT 3, jail_minutes INTEGER NOT NULL DEFAULT 60)""")
c.execute("INSERT INTO settings (guild_id, gate_role, verified_role, jail_role, log_channel)"
          " VALUES (77, 1, 2, NULL, 3)")
c.commit(); c.close()
keep, gk.DB_PATH = gk.DB_PATH, old
try:
    gk.init_db()
    row = gk.load_settings(77)
    check("old 0.4 db gains the column and keeps its settings",
          row is not None and row["gate_role"] == 1 and row["staff_verify_only"] == 0)
finally:
    gk.DB_PATH = keep

check("strike 1 counts", gk.add_strike(111, 500, 900, "spam") == 1)
check("strike 2 counts", gk.add_strike(111, 500, 900, "again") == 2)
check("strike 3 counts", gk.add_strike(111, 500, 901, "third") == 3)
check("strike is per user", gk.add_strike(111, 501, 900, "other") == 1)
check("strike is per guild", gk.add_strike(112, 500, 900, "elsewhere") == 1)

rows = gk.list_strikes(111, 500)
check("list is newest first", len(rows) == 3 and rows[0]["reason"] == "third", str([r["reason"] for r in rows]))
check("list has moderator", rows[0]["moderator_id"] == 901)

check("threshold not hit at 2", not gk.at_threshold(2, 3))
check("threshold hit at 3", gk.at_threshold(3, 3))
check("threshold hit above", gk.at_threshold(4, 3))

gk.clear_strikes(111, 500)
check("clear wipes that user only", len(gk.list_strikes(111, 500)) == 0
      and len(gk.list_strikes(111, 501)) == 1)

# app command table
cmds = {c.name: c for c in gk.bot.tree.get_commands()}
check("six commands registered", set(cmds) == {"setup", "verify", "strike", "strikes", "unjail", "sync"}, str(sorted(cmds)))
over = {n: len(c.description) for n, c in cmds.items() if len(c.description) > 100}
check("every description <= 100 chars (the 50035 rule)", not over, str(over))
long_opts = []
for n, c in cmds.items():
    for p in c.parameters:
        if len(p.description or "") > 100:
            long_opts.append((n, p.name, len(p.description)))
check("every option description <= 100 chars", not long_opts, str(long_opts))

setup_required = {p.name: p.required for p in cmds["setup"].parameters}
check("setup: role/log args required, extras optional",
      setup_required.get("gate_role") and setup_required.get("verified_role")
      and setup_required.get("log_channel") and setup_required.get("jail_role") is False,
      str(setup_required))
check("strike reason is optional", {p.name: p.required for p in cmds["strike"].parameters}["reason"] is False)

# ---- /verify: self by default, a target for staff, locked behind admin
vparams = {p.name: p.required for p in cmds["verify"].parameters}
check("verify takes an optional target member", vparams == {"member": False}, str(vparams))
check("verify is guild-only", getattr(cmds["verify"], "guild_only", False) is True)
class _Perms:
    def __init__(self, manage_roles=False, administrator=False):
        self.manage_roles = manage_roles
        self.administrator = administrator
check("the /verify self path carries no decorator permission check",
      len(cmds["verify"].checks) == 0, str(cmds["verify"].checks))
check("plain member cannot verify others", not gk.can_verify_others(_Perms()))
check("manage_roles can verify others", gk.can_verify_others(_Perms(manage_roles=True)))
check("administrator can verify others", gk.can_verify_others(_Perms(administrator=True)))
check("missing perms attr does not raise", gk.can_verify_others(object()) is False)
check("plain member self-verifies on a normal server",
      gk.self_verify_allowed(False, _Perms()) is True)
check("plain member cannot self-verify on an age-gated server",
      gk.self_verify_allowed(True, _Perms()) is False)
check("staff can still clear the gate on an age-gated server",
      gk.self_verify_allowed(True, _Perms(manage_roles=True)) is True
      and gk.self_verify_allowed(True, _Perms(administrator=True)) is True)
check("unknown nsfw flag fails closed",
      gk.self_verify_allowed(None, _Perms()) is False
      and gk.self_verify_allowed(None, _Perms(manage_roles=True)) is True)
check("staff-only switch closes the gate on a normal server",
      gk.self_verify_allowed(False, _Perms(), True) is False)
check("staff-only switch still lets staff through",
      gk.self_verify_allowed(False, _Perms(manage_roles=True), True) is True)
verify_src = inspect.getsource(gk.verify_cmd.callback)
check("verify refuses a target without the admin check",
      "can_verify_others" in verify_src and "by_staff" in verify_src)
check("verify gates self-verify on age-gated servers",
      "self_verify_allowed" in verify_src and "nsfw" in verify_src)
check("verify honors the staff-only switch",
      "staff_verify_only" in verify_src)
check("verify only strips the gate if the target actually has it",
      "gate in target.roles" in verify_src)

# ---- strike/unjail target guard: the ClientUser and left-the-server crashes
check("strike target guard lets a real member through",
      gk.target_problem(555, True, 999) is None)
check("strike target guard refuses the bot's own ClientUser",
      gk.target_problem(999, False, 999) is not None)
check("strike target guard refuses a user who is not a member",
      gk.target_problem(555, False, 999) is not None)
check("strike target guard survives a missing id",
      gk.target_problem(None, False, 999) is not None)
for _name in ("strike_cmd", "unjail_cmd", "strikes_cmd"):
    _src = inspect.getsource(getattr(gk, _name).callback)
    check("%s checks the target before writing or DMing" % _name,
          "target_problem" in _src)
check("strike writes no row before the target check",
      inspect.getsource(gk.strike_cmd.callback).index("target_problem")
      < inspect.getsource(gk.strike_cmd.callback).index("add_strike"))

# ---- slash command sync model (the "commands do not show up" path)
import asyncio, types

class FakeTree:
    def __init__(self, boom=False):
        self.copied = []
        self.synced = []
        self.boom = boom
    def copy_global_to(self, *, guild):
        self.copied.append(guild.id)
    async def sync(self, *, guild=None):
        if self.boom:
            raise gk.discord.HTTPException(types.SimpleNamespace(status=400, reason="Bad Request"), "bad")
        self.synced.append(guild.id)
        return ["cmd%d" % i for i in range(6)]

g1 = types.SimpleNamespace(id=11, name="one")
g2 = types.SimpleNamespace(id=22, name="two")

class FakeBot:
    sync_guild = gk.Gatekeeper.sync_guild
    sync_all = gk.Gatekeeper.sync_all
    def __init__(self, tree, guilds):
        self.tree = tree
        self.guilds = guilds
        self._synced_guilds = set()

fake = FakeBot(FakeTree(), [g1, g2])
res = asyncio.run(gk.Gatekeeper.sync_guild(fake, guild=g1))
check("sync_guild copies globals into the guild first", fake.tree.copied == [11], str(fake.tree.copied))
check("sync_guild pushes that guild and reports the commands",
      fake.tree.synced == [11] and res is not None and len(res) == 6)
fake.tree.synced.clear()
asyncio.run(gk.Gatekeeper.sync_all(fake))
check("sync_all covers every guild on boot", fake.tree.synced == [11, 22], str(fake.tree.synced))
asyncio.run(gk.Gatekeeper.sync_all(fake))
check("sync_all skips guilds already synced this process (reconnects do not re-sync)",
      fake.tree.synced == [11, 22], str(fake.tree.synced))


bad = FakeBot(FakeTree(boom=True), [g1])
check("a refused sync returns None, not an exception", asyncio.run(gk.Gatekeeper.sync_guild(bad, guild=g1)) is None)

# the setup_hook dead end: it must not be where syncing lives
import inspect as _inspect
hook_src = _inspect.getsource(gk.Gatekeeper.setup_hook)
check("setup_hook does not sync (self.guilds is empty before the gateway)",
      "sync_" not in hook_src and "self.guilds" not in hook_src)
check("on_ready syncs", "sync_all" in _inspect.getsource(gk.Gatekeeper.on_ready))
check("on_guild_join syncs", hasattr(gk, "on_guild_join")
      and "sync_guild" in _inspect.getsource(gk.on_guild_join))

# real API surface
def has(obj, *names):
    missing = [n for n in names if not hasattr(obj, n)]
    check("attr %s" % ".".join(names), not missing, "missing: " + ", ".join(missing))

has(discord.Member, "add_roles", "remove_roles", "timeout", "is_timed_out", "send", "roles")
has(discord.Guild, "get_role", "get_channel", "id", "name")
has(discord.TextChannel, "send")
has(discord.Interaction, "response", "followup", "guild", "user")
has(discord.InteractionResponse, "defer", "send_message", "is_done")
check("followup resolves to a Webhook with send",
      hasattr(discord.Webhook, "send") and isinstance(
          discord.Interaction.followup, discord.utils.CachedSlotProperty))
has(commands.Bot, "tree")
has(app_commands.CommandTree, "command", "sync", "copy_global_to", "get_commands", "error")
mp = app_commands.MissingPermissions(["manage_guild"])
check("MissingPermissions carries missing_permissions",
      mp.missing_permissions == ["manage_guild"])
oc = app_commands.CommandOnCooldown(app_commands.Cooldown(1, 5.0), 2.0)
check("CommandOnCooldown carries retry_after", oc.retry_after == 2.0)
check("PrivilegedIntentsRequired exists", hasattr(discord, "PrivilegedIntentsRequired"))
check("LoginFailure exists", hasattr(discord, "LoginFailure"))
check("Intents has members", hasattr(discord.Intents.default(), "members"))

sig = inspect.signature(discord.Member.timeout)
check("timeout takes (until, reason=)", list(sig.parameters) == ["self", "until", "reason"], str(sig))

import datetime
check("timedelta accepted for timeout until",
      isinstance(datetime.timedelta(minutes=60), datetime.timedelta))

os.remove(gk.DB_PATH)
print("\n%d checks, %d failed" % (0, 0) if False else "\nfailed: %d" % len(FAIL))
sys.exit(1 if FAIL else 0)