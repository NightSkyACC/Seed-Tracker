import requests
import discord
import os
from discord.ext import commands, tasks
from datetime import date, datetime
from zoneinfo import ZoneInfo

# 👇 SEM VSTAVI NOV DISCORD BOT TOKEN
TOKEN = os.getenv("BOT_TOKEN")

COMMAND_PREFIX = "!"
AUTO_REFRESH_MINUTES = 10  # osveževanje vsake toliko minut

SERVERS = [
    ("20R",   30558421),
    ("BB",    2272069),
    ("RB",    27560507),
    ("SKIRA", 26984271),
    ("CI",    7843182),
    ("BIA",   18948335),
]

SERVERS_BY_SHORT = {short: sid for short, sid in SERVERS}
BM_API_BASE = "https://api.battlemetrics.com/servers/"

seed_notified = {}
last_status_message_id = None
last_status_channel_id = None


def now_str():
    lj_time = datetime.now(ZoneInfo("Europe/Ljubljana"))
    return lj_time.strftime("%d. %m. %Y %H:%M")


def get_bm_server_raw(server_id: int):
    url = f"{BM_API_BASE}{server_id}"
    resp = requests.get(url, timeout=10)
    resp.raise_for_status()
    data = resp.json()
    attrs = data.get("data", {}).get("attributes", {})
    return (
        attrs.get("players"),
        attrs.get("maxPlayers"),
        attrs.get("name"),
        attrs.get("details", {}) or {}
    )


def format_duration(raw):
    if raw is None:
        return "Unknown"
    if isinstance(raw, str):
        return raw
    try:
        sec = int(raw)
    except Exception:
        return "Unknown"
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def format_faction(name):
    if not name:
        return None
    # RGF_LO_CombinedArms -> RGF+CombinedArms
    cleaned = name.replace("_LO_", "_").replace("_", "+")
    return cleaned


def extract_server_info(short, sid):
    players, maxp, full_name, details = get_bm_server_raw(sid)

    # current layer – poskusimo več možnih ključev
    cur_layer = (
        details.get("squad_currentLayer")
        or details.get("squad_layer")
        or details.get("map")
    )

    # next layer – več možnih ključev
    nl_raw = (
        details.get("squad_nextLayer")
        or details.get("squad_nextlayer")
        or details.get("squad_nextLayerName")
        or details.get("mapNext")
    )
    nl_clean = nl_raw.strip() if isinstance(nl_raw, str) else nl_raw

    # frakcije (z nekaj fallbacki za različne servere)
    team_one = (
        details.get("squad_teamOne")
        or details.get("teamOne")
        or details.get("TeamOne")
        or details.get("squad_currentTeamOne")
    )

    team_two = (
        details.get("squad_teamTwo")
        or details.get("teamTwo")
        or details.get("TeamTwo")
        or details.get("squad_currentTeamTwo")
    )

    return {
        "short": short,
        "bm_name": full_name or "(no name)",
        "players": players,
        "max": maxp,
        "display": f"{players}/{maxp}" if players is not None and maxp is not None else None,
        "layer": cur_layer,
        "next_layer": nl_clean,
        "queue": details.get("squad_publicQueue"),
        "reserved": details.get("squad_playerReserveCount"),
        "reserved_queue": details.get("squad_reservedQueue"),
        "round": format_duration(details.get("squad_playTime")),
        "team_one": team_one,
        "team_two": team_two,
    }


def fetch_all_servers():
    return [extract_server_info(s, sid) for s, sid in SERVERS]


def build_status_embed(status_list):
    embed = discord.Embed(
        title="✈️ Squad Server Status",
        description=f"Auto-refresh every {AUTO_REFRESH_MINUTES} min.",
        color=discord.Color.dark_blue()
    )
    for info in status_list:
        short = info["short"]
        display = info["display"]
        full_name = info["bm_name"]
        layer = info.get("layer") or "N/A"

        icon = ""
        label = ""
        players_line = "N/A"
        if display:
            players_line = f"{display} players"
            try:
                cur = int(display.split("/")[0])
                if cur >= 60:
                    icon, label = "🟢", "LIVE"
                elif cur >= 20:
                    icon, label = "🟡", "WARM-UP"
                else:
                    icon, label = "🔴", "DEAD"
            except Exception:
                pass

        name = f"{short} {icon} - {full_name}" if icon else f"{short} - {full_name}"
        suffix = f" — {label}" if label else ""
        val = f"{players_line}{suffix}\nLayer: {layer}"
        embed.add_field(name=name, value=val, inline=False)
    return embed


def build_current_layer_block(info):
    """Mapa + frakcije v enem code blocku (mapa vedno prva, z emoji)."""

    layer = (
        info.get("layer")
        or info.get("map")
        or "Unknown layer"
    )

    t1 = info.get("team_one")
    t2 = info.get("team_two")

    lines = [f"🗺️ {layer}"]  # mapa vedno prva vrstica

    if t1:
        f1 = format_faction(t1)
        if f1:
            lines.append(f1)

    if t2:
        f2 = format_faction(t2)
        if f2:
            lines.append(f2)

    return "\n".join(lines)


def build_detail_embed(info):
    embed = discord.Embed(
        title=info["bm_name"],
        description=f"Short tag: **{info['short']}**",
        color=discord.Color.blurple()
    )

    players = info["players"]
    maxp = info["max"]
    queue = info["queue"]
    reserved = info["reserved"]
    rq = info["reserved_queue"]
    rnd = info["round"]

    status_icon = ""
    status_label = ""
    if players is not None and maxp is not None:
        if players >= 60:
            status_icon, status_label = "🟢", "LIVE"
        elif players >= 20:
            status_icon, status_label = "🟡", "WARM-UP"
        else:
            status_icon, status_label = "🔴", "DEAD"

    players_text = "N/A"
    if players is not None and maxp is not None:
        players_text = f"{players}/{maxp} players"
        if queue:
            players_text += f" (+{queue} queue)"
        players_text += f" — {status_icon} {status_label}"

    embed.add_field(name="Players", value=players_text, inline=True)
    embed.add_field(name="Round Duration", value=rnd, inline=True)
    embed.add_field(
        name="Queue / Reserved",
        value=f"Queue: **{queue or 0}**\nReserved Queue: **{rq or 0}**\nReserved Slots: **{reserved or 0}**",
        inline=False
    )

    # CURRENT LAYER: mapa + frakcije v enem code blocku
    current_block = build_current_layer_block(info)
    embed.add_field(
        name="Current Layer",
        value=f"```{current_block}```",
        inline=False
    )

    # NEXT LAYER: samo mapa (z emoji)
    next_layer_name = info.get("next_layer") or "Unknown layer"
    embed.add_field(
        name="Next Layer",
        value=f"```🗺️ {next_layer_name}```",
        inline=False
    )

    embed.set_footer(text=f"Last refreshed: {now_str()} • Click the button below to refresh")
    return embed


def build_seed_embed(info):
    embed = discord.Embed(
        title=f"{info['short']} seeded! 🎉",
        description=info["bm_name"],
        color=discord.Color.green()
    )
    players = info["players"]
    maxp = info["max"]
    players_text = f"{players}/{maxp} players" if players is not None and maxp is not None else "N/A"
    embed.add_field(name="Players", value=players_text, inline=False)

    # Current layer v enem blocku (mapa + frakcije)
    current_block = build_current_layer_block(info)
    embed.add_field(
        name="Current Layer",
        value=f"```{current_block}```",
        inline=False
    )

    # Next layer samo mapa
    next_layer_name = info.get("next_layer") or "Unknown layer"
    embed.add_field(
        name="Next Layer",
        value=f"```🗺️ {next_layer_name}```",
        inline=False
    )

    embed.set_footer(text=f"Seeded at {now_str()}")
    return embed


async def check_and_announce_seed(status_list, channel):
    today = date.today().isoformat()
    for info in status_list:
        pl = info["players"]
        mx = info["max"]
        if pl is None or mx is None:
            continue
        if pl >= 60:
            if seed_notified.get(info["short"]) != today:
                seed_notified[info["short"]] = today
                await channel.send(embed=build_seed_embed(info))


class StatusRefreshView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Refresh Status", style=discord.ButtonStyle.primary)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button):
        status = fetch_all_servers()
        embed = build_status_embed(status)
        embed.set_footer(text=f"Updated manually • Last refreshed: {now_str()}")
        await check_and_announce_seed(status, interaction.channel)
        await interaction.response.edit_message(embed=embed, view=StatusRefreshView())


class SingleServerRefreshView(discord.ui.View):
    def __init__(self, short_tag):
        super().__init__(timeout=None)
        self.short_tag = short_tag.upper()

    @discord.ui.button(label="Refresh", style=discord.ButtonStyle.secondary)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button):
        sid = SERVERS_BY_SHORT.get(self.short_tag)
        if not sid:
            await interaction.response.send_message("Server not configured.", ephemeral=True)
            return
        info = extract_server_info(self.short_tag, sid)
        embed = build_detail_embed(info)
        await interaction.response.edit_message(embed=embed, view=SingleServerRefreshView(self.short_tag))


intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix=COMMAND_PREFIX, intents=intents)


@bot.event
async def on_ready():
    print("Bot ready:", bot.user)
    if not auto_refresh_loop.is_running():
        auto_refresh_loop.start()


@bot.command(name="status")
async def status_cmd(ctx):
    await ctx.send("Checking servers…")
    status = fetch_all_servers()
    embed = build_status_embed(status)
    embed.set_footer(text=f"Click the button to refresh • Last refreshed: {now_str()}")
    msg = await ctx.send(embed=embed, view=StatusRefreshView())
    global last_status_message_id, last_status_channel_id
    last_status_message_id = msg.id
    last_status_channel_id = msg.channel.id
    await check_and_announce_seed(status, msg.channel)


async def send_single_server(ctx, tag):
    sid = SERVERS_BY_SHORT.get(tag.upper())
    if not sid:
        await ctx.send(f"Unknown server `{tag}`")
        return
    info = extract_server_info(tag.upper(), sid)
    await ctx.send(embed=build_detail_embed(info), view=SingleServerRefreshView(tag.upper()))


@bot.command(name="20r")
async def cmd_20r(ctx):
    await send_single_server(ctx, "20R")


@bot.command(name="bb")
async def cmd_bb(ctx):
    await send_single_server(ctx, "BB")


@bot.command(name="rb")
async def cmd_rb(ctx):
    await send_single_server(ctx, "RB")


@bot.command(name="skira")
async def cmd_skira(ctx):
    await send_single_server(ctx, "SKIRA")


@bot.command(name="ci")
async def cmd_ci(ctx):
    await send_single_server(ctx, "CI")


@bot.command(name="bia")
async def cmd_bia(ctx):
    await send_single_server(ctx, "BIA")


@tasks.loop(minutes=AUTO_REFRESH_MINUTES)
async def auto_refresh_loop():
    global last_status_message_id, last_status_channel_id

    if not last_status_message_id or not last_status_channel_id:
        return

    channel = bot.get_channel(last_status_channel_id)
    if not channel:
        return

    try:
        msg = await channel.fetch_message(last_status_message_id)

        status = fetch_all_servers()
        embed = build_status_embed(status)
        embed.set_footer(text=f"Auto-refreshed • Last refreshed: {now_str()}")

        await check_and_announce_seed(status, channel)
        await msg.edit(embed=embed, view=StatusRefreshView())

    except discord.NotFound:
        # ✅ SPOROČILO JE BILO IZBRISANO → resetiraj auto refresh
        print("Auto refresh message was deleted. Auto refresh paused.")
        last_status_message_id = None
        last_status_channel_id = None

    except Exception as e:
        print("Auto refresh error:", e)


bot.run(TOKEN)





