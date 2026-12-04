"""Gatekeeper - a small Discord moderation bot in one file.

Same shape as the big one, none of the machinery: a gate role on join,
/verify swaps it for the verified role, and strikes stack in sqlite until
the threshold puts the member in a timed-out corner.

Read this top to bottom once and you can change it. That is the point.
"""

import asyncio
import datetime
import os
import sqlite3

import discord
from discord import app_commands
from discord.ext import commands

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "gatekeeper.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    guild_id      INTEGER PRIMARY KEY,
    gate_role     INTEGER,
    verified_role INTEGER,
    jail_role     INTEGER,
    log_channel   INTEGER,
    threshold     INTEGER NOT NULL DEFAULT 3,
    jail_minutes  INTEGER NOT NULL DEFAULT 60,
    staff_verify_only INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS strikes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    moderator_id INTEGER NOT NULL,
    reason       TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS strikes_lookup ON strikes (guild_id, user_id);
"""


# ---------------------------------------------------------------- storage

def db():
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def _ensure_column(c, table, column, decl):
    """Old databases predate new columns, so add them once and move on."""
    names = [r[1] for r in c.execute("PRAGMA table_info(%s)" % table)]
    if column not in names:
        c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, column, decl))


def init_db():
    with db() as c:
        c.executescript(SCHEMA)
        _ensure_column(c, "settings", "staff_verify_only",
                       "INTEGER NOT NULL DEFAULT 0")
    return DB_PATH


def save_settings(guild_id, gate_role, verified_role, jail_role, log_channel,
                  threshold, jail_minutes, staff_verify_only=0):
    with db() as c:
        c.execute(
            """INSERT INTO settings (guild_id, gate_role, verified_role, jail_role,
                                     log_channel, threshold, jail_minutes,
                                     staff_verify_only)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(guild_id) DO UPDATE SET
                 gate_role=excluded.gate_role,
                 verified_role=excluded.verified_role,
                 jail_role=excluded.jail_role,
                 log_channel=excluded.log_channel,
                 threshold=excluded.threshold,
                 jail_minutes=excluded.jail_minutes,
                 staff_verify_only=excluded.staff_verify_only""",
            (guild_id, gate_role, verified_role, jail_role, log_channel,
             threshold, jail_minutes, 1 if staff_verify_only else 0),
        )


def load_settings(guild_id):
    with db() as c:
        return c.execute("SELECT * FROM settings WHERE guild_id=?", (guild_id,)).fetchone()


def add_strike(guild_id, user_id, moderator_id, reason):
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    with db() as c:
        c.execute(
            "INSERT INTO strikes (guild_id, user_id, moderator_id, reason, created_at)"
            " VALUES (?,?,?,?,?)",
            (guild_id, user_id, moderator_id, reason, now),
        )
        row = c.execute(
            "SELECT COUNT(*) AS n FROM strikes WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        ).fetchone()
    return row["n"]


def list_strikes(guild_id, user_id, limit=10):
    with db() as c:
        return c.execute(
            "SELECT * FROM strikes WHERE guild_id=? AND user_id=?"
            " ORDER BY id DESC LIMIT ?",
            (guild_id, user_id, limit),
        ).fetchall()


def clear_strikes(guild_id, user_id):
    with db() as c:
        c.execute("DELETE FROM strikes WHERE guild_id=? AND user_id=?", (guild_id, user_id))


def at_threshold(count, threshold):
    """The whole escalation rule, in one line so the tests can watch it."""
    return count >= threshold


# ---------------------------------------------------------------- bot

class Gatekeeper(commands.Bot):
    """The sync rule, in one place.

    Slash commands only exist in a server after this program has synced them
    there. Discord keeps that list on its side, so the bot has to push it.
    Syncing in setup_hook cannot work: setup_hook runs before the gateway
    connects, so self.guilds is still empty. Sync after the gateway says hello
    (on_ready) and again every time the bot is added to a server (on_guild_join).
    That covers both orders: invited first or launched first.
    """

    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True          # needed for on_member_join and role swaps
        super().__init__(command_prefix="!", intents=intents)
        self._synced_guilds = set()     # guild ids done in this process

    async def setup_hook(self):
        init_db()
        # No sync here on purpose. See the docstring.

    async def sync_guild(self, guild):
        """Copy the global command set into one guild and push it to Discord.

        Returns the synced commands, or None if something refused. Guild
        sync is instant; global sync can take an hour to show up.
        """
        try:
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
        except discord.Forbidden:
            print("SYNC FAILED %s (%s): missing the applications.commands scope."
                  " Re-invite the bot with that scope ticked." % (guild.name, guild.id))
            return None
        except app_commands.CommandSyncFailure as e:
            print("SYNC REJECTED %s (%s): Discord said %s" % (guild.name, guild.id, e))
            return None
        except discord.HTTPException as e:
            print("SYNC FAILED %s (%s): %s: %s" % (guild.name, guild.id, type(e).__name__, e))
            return None
        print("%s %d commands to %s (%s)" % ("resynced (same set)" if guild.id in self._synced_guilds else "synced", len(synced), guild.name, guild.id))
        return synced

    async def sync_all(self):
        """Every server the bot is in and has not synced in this process."""
        for guild in list(self.guilds):
            if guild.id in self._synced_guilds:
                continue
            if await self.sync_guild(guild) is not None:
                self._synced_guilds.add(guild.id)

    async def on_ready(self):
        print("Gatekeeper ready as %s | guilds: %d" % (self.user, len(self.guilds)))
        print("db: %s" % DB_PATH)
        await self.sync_all()


bot = Gatekeeper()
tree = bot.tree


async def log_line(guild, title, text=None, color=discord.Color.blurple(), fields=None):
    """One embed into the configured log channel; silence if it is not set."""
    cfg = load_settings(guild.id)
    if not cfg or not cfg["log_channel"]:
        return
    channel = guild.get_channel(cfg["log_channel"])
    if channel is None:
        return
    embed = discord.Embed(title=title, description=text, color=color,
                          timestamp=datetime.datetime.now(datetime.timezone.utc))
    for name, value in (fields or []):
        embed.add_field(name=name, value=value, inline=True)
    try:
        await channel.send(embed=embed)
    except discord.HTTPException:
        pass


@bot.event
async def on_guild_join(guild):
    """Added to a server while running: register the commands right away."""
    print("joined %s (%s) - syncing commands now" % (guild.name, guild.id))
    if await bot.sync_guild(guild) is not None:
        bot._synced_guilds.add(guild.id)


@bot.event
async def on_member_join(member):
    cfg = load_settings(member.guild.id)
    if not cfg or not cfg["gate_role"]:
        return
    role = member.guild.get_role(cfg["gate_role"])
    if role is None:
        return
    try:
        await member.add_roles(role, reason="gate role on join")
    except discord.Forbidden:
        print("CANNOT add gate role: move the bot's role above the gate role, "
              "and check Manage Roles.")
        return
    await log_line(member.guild, "Member joined", f"{member.mention} (`{member.id}`)")


@tree.command(name="setup", description="Set the gate, verified and jail roles plus the log channel.")
@app_commands.describe(gate_role="role given on join (the waiting room)",
                       verified_role="role members get after /verify",
                       log_channel="where moderation actions are logged",
                       jail_role="optional role applied at the strike threshold",
                       threshold="strikes before the timeout (default 3)",
                       jail_minutes="timeout length in minutes (default 60)",
                       staff_verify_only="true = only staff can /verify anyone (default: on for age-gated servers)")
@app_commands.checks.has_permissions(manage_guild=True)
async def setup_cmd(interaction: discord.Interaction,
                    gate_role: discord.Role,
                    verified_role: discord.Role,
                    log_channel: discord.TextChannel,
                    jail_role: discord.Role = None,
                    threshold: app_commands.Range[int, 1, 10] = 3,
                    jail_minutes: app_commands.Range[int, 1, 40320] = 60,
                    staff_verify_only: bool = None):
    await interaction.response.defer(ephemeral=True)
    if staff_verify_only is None:
        staff_verify_only = bool(getattr(interaction.guild, "nsfw", False))
    save_settings(interaction.guild.id, gate_role.id, verified_role.id,
                  jail_role.id if jail_role else None, log_channel.id,
                  threshold, jail_minutes, staff_verify_only)
    # sync this server's copy now so the commands are usable immediately
    pushed = await bot.sync_guild(interaction.guild)
    if pushed is not None:
        bot._synced_guilds.add(interaction.guild.id)
        synced = "commands synced to this server"
    else:
        synced = "sync FAILED, see the console log"
    await interaction.followup.send(
        "Saved. gate=%s verified=%s jail=%s log=%s threshold=%d timeout=%dm verify=%s (%s)"
        % (gate_role.name, verified_role.name, jail_role.name if jail_role else "none",
           log_channel.mention, threshold, jail_minutes,
           "staff-only" if staff_verify_only else "self-serve", synced),
        ephemeral=True)


def can_verify_others(perms):
    """Verifying somebody else needs an admin-ish role. Self-verify on a normal server never does."""
    return bool(getattr(perms, "manage_roles", False) or getattr(perms, "administrator", False))


def target_problem(target_id, is_member, bot_id):
    """None when /strike and /unjail can act on this target, else the line to show.

    discord.py hands back its own ClientUser for the bot's own account, and a plain
    User for somebody who left the server. Neither can be timed out or DM'd: a strike
    on one crashes on create_dm and leaves a half-written row behind.
    """
    if target_id is not None and target_id == bot_id:
        return "I can't strike myself. Pick a human member."
    if not is_member:
        return ("That user isn't a member of this server right now. A strike needs a "
                "member, because the timeout and the warning DM only work on one.")
    return None


def self_verify_allowed(guild_nsfw, perms, staff_only=False):
    """On an age-gated guild the gate is a real age check, so only staff clear it.

    A plain member self-verifying there would walk straight past the gate, which
    defeats the point of having one. staff_only is the server owner's explicit
    switch for guilds that are not flagged age-restricted. Unknown flag fails closed.
    """
    if staff_only or guild_nsfw is None:
        return can_verify_others(perms)
    return (not bool(guild_nsfw)) or can_verify_others(perms)


@tree.command(name="verify", description="Swap the gate role for the verified role. Empty target = yourself.")
@app_commands.guild_only()
@app_commands.describe(member="who to verify. Leave empty to verify yourself. Verifying someone else needs Manage Roles.")
async def verify_cmd(interaction: discord.Interaction, member: discord.Member = None):
    await interaction.response.defer(ephemeral=True)
    cfg = load_settings(interaction.guild.id)
    if not cfg:
        return await interaction.followup.send("No /setup yet on this server.", ephemeral=True)
    target = member or interaction.user
    by_staff = target.id != interaction.user.id
    if by_staff and not can_verify_others(interaction.user.guild_permissions):
        return await interaction.followup.send(
            "Verifying someone else is locked behind the admin role. "
            "Target yourself, or ask staff.", ephemeral=True)
    if not by_staff and not self_verify_allowed(
            getattr(interaction.guild, "nsfw", None),
            interaction.user.guild_permissions,
            bool(cfg["staff_verify_only"])):
        return await interaction.followup.send(
            "Self-verify is staff-only on this server. Ask staff to verify you.",
            ephemeral=True)
    gate = interaction.guild.get_role(cfg["gate_role"]) if cfg["gate_role"] else None
    verified = interaction.guild.get_role(cfg["verified_role"])
    if verified is None:
        return await interaction.followup.send("The verified role was deleted. Re-run /setup.", ephemeral=True)
    try:
        if gate and gate in target.roles:
            await target.remove_roles(gate, reason="verified")
        await target.add_roles(verified, reason="verified")
    except discord.Forbidden:
        return await interaction.followup.send(
            "I cannot move that role. Put my role above both roles and give me Manage Roles.",
            ephemeral=True)
    if by_staff:
        await interaction.followup.send(
            "Verified %s." % target.mention, ephemeral=True)
    else:
        await interaction.followup.send("Verified. Welcome in.", ephemeral=True)
    await log_line(interaction.guild, "Verified", None, discord.Color.green(),
                   [("member", target.mention + " (`%s`)" % target.id)]
                   + ([("staff", "%s (`%s`)" % (interaction.user.mention, interaction.user.id))]
                      if by_staff else []))


@tree.command(name="strike", description="Add a strike to a member; the threshold triggers a timeout.")
@app_commands.describe(member="who gets the strike", reason="why, in a few words")
@app_commands.checks.has_permissions(moderate_members=True)
async def strike_cmd(interaction: discord.Interaction, member: discord.Member,
                     reason: app_commands.Range[str, 3, 300] = "no reason given"):
    await interaction.response.defer(ephemeral=True)
    cfg = load_settings(interaction.guild.id)
    if not cfg:
        return await interaction.followup.send("No /setup yet on this server.", ephemeral=True)
    problem = target_problem(getattr(member, "id", None),
                             isinstance(member, discord.Member), bot.user.id)
    if problem:
        return await interaction.followup.send(problem, ephemeral=True)
    count = add_strike(interaction.guild.id, member.id, interaction.user.id, reason)
    hit = at_threshold(count, cfg["threshold"])
    msg = "Strike %d/%d on %s." % (count, cfg["threshold"], member.mention)
    if hit:
        jail = interaction.guild.get_role(cfg["jail_role"]) if cfg["jail_role"] else None
        try:
            await member.timeout(datetime.timedelta(minutes=cfg["jail_minutes"]),
                                 reason="strike threshold: %s" % reason)
            if jail:
                await member.add_roles(jail, reason="strike threshold")
            msg += " Threshold hit: %d min timeout%s." % (
                cfg["jail_minutes"], " + jail role" if jail else "")
        except discord.Forbidden:
            msg += " Threshold hit but I lack permission to time out. Check my role order."
    await interaction.followup.send(msg, ephemeral=True)
    await log_line(interaction.guild, "Strike", reason, discord.Color.orange(),
                   [("member", "%s (`%s`)" % (member.mention, member.id)),
                    ("staff", "%s (`%s`)" % (interaction.user.mention, interaction.user.id)),
                    ("count", "%d/%d" % (count, cfg["threshold"])),
                    ("timeout", "yes" if hit else "no")])
    try:
        await member.send("You got a strike in %s: %s" % (interaction.guild.name, reason))
    except discord.HTTPException:
        pass


@tree.command(name="strikes", description="Show a member's recent strikes.")
@app_commands.describe(member="whose record to read")
@app_commands.checks.has_permissions(moderate_members=True)
async def strikes_cmd(interaction: discord.Interaction, member: discord.Member):
    await interaction.response.defer(ephemeral=True)
    cfg = load_settings(interaction.guild.id)
    problem = target_problem(getattr(member, "id", None),
                             isinstance(member, discord.Member), bot.user.id)
    if problem:
        return await interaction.followup.send(problem, ephemeral=True)
    rows = list_strikes(interaction.guild.id, member.id, 10)
    if not rows:
        return await interaction.followup.send("Clean record.", ephemeral=True)
    lines = ["**%s** - %d strike(s), threshold %d" % (
        member, len(rows), cfg["threshold"] if cfg else 3)]
    for r in rows:
        lines.append("- <@%d> %s: %s" % (r["moderator_id"], r["created_at"][:16].replace("T", " "), r["reason"]))
    await interaction.followup.send("\n".join(lines), ephemeral=True)


@tree.command(name="unjail", description="Clear a timeout and the jail role, and wipe the strike record.")
@app_commands.describe(member="who to let out", clear="also delete their strikes (default yes)")
@app_commands.checks.has_permissions(moderate_members=True)
async def unjail_cmd(interaction: discord.Interaction, member: discord.Member, clear: bool = True):
    await interaction.response.defer(ephemeral=True)
    cfg = load_settings(interaction.guild.id)
    problem = target_problem(getattr(member, "id", None),
                             isinstance(member, discord.Member), bot.user.id)
    if problem:
        return await interaction.followup.send(problem, ephemeral=True)
    notes = []
    try:
        if member.is_timed_out():
            await member.timeout(None, reason="unjailed by %s" % interaction.user)
            notes.append("timeout cleared")
        jail = interaction.guild.get_role(cfg["jail_role"]) if cfg and cfg["jail_role"] else None
        if jail and jail in member.roles:
            await member.remove_roles(jail, reason="unjailed")
            notes.append("jail role removed")
    except discord.Forbidden:
        return await interaction.followup.send("No permission to edit that member's roles.", ephemeral=True)
    if clear:
        clear_strikes(interaction.guild.id, member.id)
        notes.append("strikes wiped")
    await interaction.followup.send("%s: %s" % (member.mention, ", ".join(notes) or "nothing to do"),
                                    ephemeral=True)
    await log_line(interaction.guild, "Unjailed", ", ".join(notes), discord.Color.green(),
                   [("member", "%s (`%s`)" % (member.mention, member.id)),
                    ("staff", interaction.user.mention)])


@tree.command(name="sync", description="Re-register this bot's slash commands in this server.")
@app_commands.checks.has_permissions(manage_guild=True)
async def sync_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    synced = await bot.sync_guild(interaction.guild)
    if synced is None:
        text = ("Sync failed. The console log says why; the usual one is that the bot "
                "was invited without the applications.commands scope.")
    else:
        bot._synced_guilds.add(interaction.guild.id)
        text = ("Synced %d commands. If your Discord still shows nothing, restart the "
                "client (Ctrl+R on desktop) so it drops its cached command list." % len(synced))
    await interaction.followup.send(text, ephemeral=True)


@tree.error
async def on_app_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.MissingPermissions):
        text = "You need: %s" % ", ".join(error.missing_permissions)
    elif isinstance(error, app_commands.CommandOnCooldown):
        text = "Slow down: retry in %.0fs" % error.retry_after
    else:
        text = "%s: %s" % (type(error).__name__, error)
    try:
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)
    except discord.HTTPException:
        pass
    print("command error: %s: %s" % (type(error).__name__, error))


def main():
    token = os.environ.get("DISCORD_TOKEN") or os.environ.get("BOT_TOKEN")
    if not token:
        print("NO TOKEN: set DISCORD_TOKEN (the app sets it from the token box).")
        return
    init_db()
    try:
        asyncio.run(bot.start(token, reconnect=True))
    except discord.PrivilegedIntentsRequired:
        print("MEMBERS INTENT IS OFF. Discord Developer Portal -> your app -> Bot")
        print("-> Privileged Gateway Intents -> turn on Server Members Intent. Then Run again.")
    except discord.LoginFailure:
        print("TOKEN REJECTED. Copy the bot token again from the Bot tab, not the client secret.")


if __name__ == "__main__":
    main()