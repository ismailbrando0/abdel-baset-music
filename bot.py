from __future__ import annotations

import logging
import os
from urllib.parse import urlparse

import aiosqlite
import discord
import wavelink
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("abdel-baset-music")

TOKEN = os.getenv("DISCORD_TOKEN")
LAVALINK_URI = os.getenv("LAVALINK_URI")
LAVALINK_PASSWORD = os.getenv("LAVALINK_PASSWORD")
DB_PATH = os.getenv("DATABASE_PATH", "data/playlists.sqlite3")
GOLD = discord.Color.from_rgb(190, 151, 65)


class PlaylistStore:
    def __init__(self, path: str):
        self.path = path
        self.db = None

    async def open(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        self.db = await aiosqlite.connect(self.path)
        await self.db.execute("PRAGMA foreign_keys = ON")
        await self.db.executescript("""
            CREATE TABLE IF NOT EXISTS playlists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                name TEXT NOT NULL COLLATE NOCASE,
                UNIQUE(owner_id, name)
            );
            CREATE TABLE IF NOT EXISTS playlist_tracks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                url TEXT NOT NULL,
                UNIQUE(playlist_id, position)
            );
        """)
        await self.db.commit()

    async def close(self):
        if self.db:
            await self.db.close()

    async def create(self, owner: int, name: str) -> bool:
        try:
            await self.db.execute("INSERT INTO playlists(owner_id,name) VALUES(?,?)", (owner, name))
            await self.db.commit()
            return True
        except aiosqlite.IntegrityError:
            return False

    async def get(self, owner: int, name: str):
        cur = await self.db.execute(
            "SELECT id,name FROM playlists WHERE owner_id=? AND name=?", (owner, name)
        )
        return await cur.fetchone()

    async def list(self, owner: int):
        cur = await self.db.execute("""
            SELECT p.id,p.name,COUNT(t.id)
            FROM playlists p LEFT JOIN playlist_tracks t ON t.playlist_id=p.id
            WHERE p.owner_id=? GROUP BY p.id ORDER BY p.name
        """, (owner,))
        return await cur.fetchall()

    async def delete(self, owner: int, name: str) -> bool:
        cur = await self.db.execute("DELETE FROM playlists WHERE owner_id=? AND name=?", (owner, name))
        await self.db.commit()
        return cur.rowcount > 0

    async def add(self, playlist_id: int, url: str) -> int:
        cur = await self.db.execute(
            "SELECT COALESCE(MAX(position),0)+1 FROM playlist_tracks WHERE playlist_id=?",
            (playlist_id,),
        )
        (position,) = await cur.fetchone()
        await self.db.execute(
            "INSERT INTO playlist_tracks(playlist_id,position,url) VALUES(?,?,?)",
            (playlist_id, position, url),
        )
        await self.db.commit()
        return position

    async def tracks(self, playlist_id: int):
        cur = await self.db.execute(
            "SELECT position,url FROM playlist_tracks WHERE playlist_id=? ORDER BY position",
            (playlist_id,),
        )
        return await cur.fetchall()

    async def remove(self, playlist_id: int, position: int) -> bool:
        cur = await self.db.execute(
            "DELETE FROM playlist_tracks WHERE playlist_id=? AND position=?",
            (playlist_id, position),
        )
        await self.db.commit()
        if not cur.rowcount:
            return False
        await self.db.execute(
            "UPDATE playlist_tracks SET position=position-1 WHERE playlist_id=? AND position>?",
            (playlist_id, position),
        )
        await self.db.commit()
        return True


store = PlaylistStore(DB_PATH)


async def player_for(interaction: discord.Interaction, connect: bool = False):
    if not interaction.guild or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message("استخدم الأمر داخل سيرفر Discord.", ephemeral=True)
        return None
    if not interaction.user.voice or not interaction.user.voice.channel:
        await interaction.response.send_message("ادخل روم صوتي الأول.", ephemeral=True)
        return None
    if not LAVALINK_URI or not LAVALINK_PASSWORD:
        await interaction.response.send_message(
            "محرك الصوت غير مربوط بعد. قوائمك محفوظة، لكن التشغيل يحتاج إعداد خادم صوتي.",
            ephemeral=True,
        )
        return None
    player = interaction.guild.voice_client
    if player is None and connect:
        player = await interaction.user.voice.channel.connect(cls=wavelink.Player)
    elif player and player.channel != interaction.user.voice.channel:
        await player.move_to(interaction.user.voice.channel)
    return player


async def enqueue(player: wavelink.Player, track: wavelink.Playable):
    await player.queue.put_wait(track)
    if not player.playing and not player.paused:
        upcoming = player.queue.get()
        if upcoming:
            await player.play(upcoming)


def panel_embed(track: wavelink.Playable, requester: discord.abc.User):
    embed = discord.Embed(title="🎵 NOW PLAYING", color=GOLD)
    embed.description = f"**[{track.title}]({track.uri})**"
    embed.add_field(name="Artist", value=track.author or "Unknown", inline=True)
    embed.add_field(name="Duration", value=f"{track.length // 60000}:{(track.length // 1000) % 60:02d}" if track.length else "Live", inline=True)
    embed.add_field(name="Requested by", value=requester.mention, inline=True)
    if track.artwork:
        embed.set_thumbnail(url=track.artwork)
    embed.set_footer(text="ABDEL BASET HAMOUDA • MUSIC")
    return embed


class MusicPanel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=3600)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            return False
        player = interaction.guild.voice_client
        if not player or not interaction.user.voice or interaction.user.voice.channel != player.channel:
            await interaction.response.send_message("لازم تكون في نفس الروم الصوتي.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Pause / Resume", emoji="⏯️", style=discord.ButtonStyle.secondary)
    async def pause_resume(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = interaction.guild.voice_client
        await player.pause(not player.paused)
        await interaction.response.send_message("تم تحديث التشغيل.", ephemeral=True)

    @discord.ui.button(label="Skip", emoji="⏭️", style=discord.ButtonStyle.secondary)
    async def skip(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = interaction.guild.voice_client
        if not player.playing:
            return await interaction.response.send_message("لا توجد أغنية شغالة.", ephemeral=True)
        await player.skip()
        await interaction.response.send_message("تم التخطي.", ephemeral=True)

    @discord.ui.button(label="Shuffle", emoji="🔀", style=discord.ButtonStyle.secondary)
    async def shuffle(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = interaction.guild.voice_client
        player.queue.shuffle()
        await interaction.response.send_message("تم خلط قائمة الانتظار.", ephemeral=True)

    @discord.ui.button(label="Stop", emoji="⏹️", style=discord.ButtonStyle.danger)
    async def stop(self, interaction: discord.Interaction, button: discord.ui.Button):
        player = interaction.guild.voice_client
        player.queue.clear()
        await player.stop()
        await interaction.response.send_message("تم إيقاف الموسيقى.", ephemeral=True)


class PlaylistCommands(app_commands.Group):
    def __init__(self):
        super().__init__(name="playlist", description="قوائم التشغيل الشخصية")

    @app_commands.command(name="create", description="إنشاء قائمة تشغيل خاصة بك")
    async def create(self, interaction: discord.Interaction, name: app_commands.Range[str, 2, 40]):
        if await store.create(interaction.user.id, name.strip()):
            msg = f"تم إنشاء قائمة {discord.utils.escape_markdown(name)} الخاصة بك."
        else:
            msg = "عندك قائمة بنفس الاسم بالفعل."
        await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(name="list", description="عرض قوائمك الشخصية")
    async def list_playlists(self, interaction: discord.Interaction):
        rows = await store.list(interaction.user.id)
        if not rows:
            return await interaction.response.send_message("لا توجد قوائم بعد. استخدم playlist create.", ephemeral=True)
        embed = discord.Embed(title="📚 قوائم التشغيل الخاصة بك", color=GOLD)
        for _, name, count in rows[:25]:
            embed.add_field(name=name, value=f"{count} أغنية", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="delete", description="حذف قائمة تملكها")
    async def delete(self, interaction: discord.Interaction, name: str):
        ok = await store.delete(interaction.user.id, name)
        await interaction.response.send_message("تم حذف القائمة." if ok else "القائمة غير موجودة ضمن قوائمك.", ephemeral=True)

    @app_commands.command(name="add", description="إضافة رابط أغنية لقائمتك")
    async def add(self, interaction: discord.Interaction, name: str, url: str):
        parsed = urlparse(url)
        if parsed.scheme not in ("https", "http") or not parsed.netloc:
            return await interaction.response.send_message("أدخل رابطاً صحيحاً يبدأ بـ https.", ephemeral=True)
        playlist = await store.get(interaction.user.id, name)
        if not playlist:
            return await interaction.response.send_message("القائمة غير موجودة ضمن قوائمك.", ephemeral=True)
        position = await store.add(playlist[0], url)
        await interaction.response.send_message(f"تمت إضافة الرابط إلى قائمتك، ترتيبه {position}.", ephemeral=True)

    @app_commands.command(name="remove", description="حذف أغنية من قائمتك برقمها")
    async def remove(self, interaction: discord.Interaction, name: str, position: app_commands.Range[int, 1, 500]):
        playlist = await store.get(interaction.user.id, name)
        if not playlist:
            return await interaction.response.send_message("القائمة غير موجودة ضمن قوائمك.", ephemeral=True)
        ok = await store.remove(playlist[0], position)
        await interaction.response.send_message("تم حذف الأغنية." if ok else "رقم الأغنية غير موجود.", ephemeral=True)

    @app_commands.command(name="play", description="تشغيل إحدى قوائمك")
    async def play(self, interaction: discord.Interaction, name: str):
        playlist = await store.get(interaction.user.id, name)
        if not playlist:
            return await interaction.response.send_message("القائمة غير موجودة ضمن قوائمك.", ephemeral=True)
        entries = await store.tracks(playlist[0])
        if not entries:
            return await interaction.response.send_message("القائمة فارغة.", ephemeral=True)
        player = await player_for(interaction, connect=True)
        if not player:
            return
        await interaction.response.defer()
        count = 0
        for _, url in entries:
            try:
                results = await wavelink.Playable.search(url)
                if results:
                    track = results[0] if isinstance(results, list) else results.tracks[0]
                    await enqueue(player, track)
                    count += 1
            except Exception:
                log.exception("Could not load a playlist item")
        await interaction.followup.send(f"أضفت {count} أغنية من قائمتك إلى الانتظار.")


class MusicBot(commands.Bot):
    async def setup_hook(self):
        await store.open()
        if LAVALINK_URI and LAVALINK_PASSWORD:
            await wavelink.Pool.connect(
                nodes=[wavelink.Node(uri=LAVALINK_URI, password=LAVALINK_PASSWORD)],
                client=self,
            )
            log.info("Lavalink connected")
        else:
            log.warning("Lavalink not configured; playlist storage is available, audio is disabled")
        await self.tree.sync()

    async def close(self):
        await store.close()
        await super().close()


intents = discord.Intents.default()
bot = MusicBot(command_prefix="!", intents=intents)
bot.tree.add_command(PlaylistCommands())


@bot.tree.command(name="play", description="تشغيل أغنية من رابط أو بحث")
async def play(interaction: discord.Interaction, query: str):
    player = await player_for(interaction, connect=True)
    if not player:
        return
    await interaction.response.defer()
    try:
        results = await wavelink.Playable.search(query)
        if not results:
            return await interaction.followup.send("لم يتم العثور على نتيجة من مصدر الصوت المتصل.")
        if isinstance(results, wavelink.Playlist):
            tracks = list(results.tracks)
            for track in tracks:
                await enqueue(player, track)
            return await interaction.followup.send(f"تمت إضافة {len(tracks)} أغنية إلى الانتظار.")
        track = results[0]
        await enqueue(player, track)
        await interaction.followup.send(embed=panel_embed(track, interaction.user), view=MusicPanel())
    except Exception:
        log.exception("Playback request failed")
        await interaction.followup.send("تعذر تحميل هذا الرابط أو البحث من مصدر الصوت الحالي.")

@bot.tree.command(name="pause", description="إيقاف مؤقت")
async def pause(interaction: discord.Interaction):
    player = await player_for(interaction)
    if not player:
        return
    await player.pause(True)
    await interaction.response.send_message("تم الإيقاف المؤقت.")

@bot.tree.command(name="resume", description="استكمال التشغيل")
async def resume(interaction: discord.Interaction):
    player = await player_for(interaction)
    if not player:
        return
    await player.pause(False)
    await interaction.response.send_message("تم استكمال التشغيل.")

@bot.tree.command(name="skip", description="تخطي الأغنية الحالية")
async def skip(interaction: discord.Interaction):
    player = await player_for(interaction)
    if not player:
        return
    await player.skip()
    await interaction.response.send_message("تم التخطي.")

@bot.tree.command(name="stop", description="إيقاف الموسيقى ومسح الانتظار")
async def stop(interaction: discord.Interaction):
    player = await player_for(interaction)
    if not player:
        return
    player.queue.clear()
    await player.stop()
    await interaction.response.send_message("تم إيقاف الموسيقى.")

@bot.tree.command(name="queue", description="عرض قائمة الانتظار")
async def queue(interaction: discord.Interaction):
    player = await player_for(interaction)
    if not player:
        return
    upcoming = list(player.queue)[:10]
    if not upcoming:
        return await interaction.response.send_message("قائمة الانتظار فارغة.", ephemeral=True)
    embed = discord.Embed(title="🎶 QUEUE", color=GOLD)
    embed.description = "\n".join(f"{i}. {discord.utils.escape_markdown(track.title)}" for i, track in enumerate(upcoming, 1))
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="nowplaying", description="عرض الأغنية الحالية ولوحة التحكم")
async def nowplaying(interaction: discord.Interaction):
    player = await player_for(interaction)
    if not player or not player.current:
        return await interaction.response.send_message("لا توجد أغنية شغالة.", ephemeral=True)
    await interaction.response.send_message(embed=panel_embed(player.current, interaction.user), view=MusicPanel())

@bot.tree.command(name="volume", description="تغيير الصوت من 1 إلى 100")
async def volume(interaction: discord.Interaction, level: app_commands.Range[int, 1, 100]):
    player = await player_for(interaction)
    if not player:
        return
    await player.set_volume(level)
    await interaction.response.send_message(f"مستوى الصوت: {level}%")

@bot.tree.command(name="shuffle", description="خلط قائمة الانتظار")
async def shuffle(interaction: discord.Interaction):
    player = await player_for(interaction)
    if not player:
        return
    player.queue.shuffle()
    await interaction.response.send_message("تم خلط قائمة الانتظار.")

@bot.event
async def on_ready():
    log.info("Logged in as %s", bot.user)

@bot.event
async def on_wavelink_track_end(payload: wavelink.TrackEndEventPayload):
    player = payload.player
    if player and player.queue and not player.playing:
        next_track = player.queue.get()
        if next_track:
            await player.play(next_track)


if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN is missing. Set it in the hosting environment.")

bot.run(TOKEN)
