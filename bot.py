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
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("abdel-baset-music")

TOKEN = os.getenv("DISCORD_TOKEN")
LAVALINK_URI = os.getenv("LAVALINK_URI")
LAVALINK_PASSWORD = os.getenv("LAVALINK_PASSWORD")
DB_PATH = os.getenv("DATABASE_PATH", "data/playlists.sqlite3")
GOLD = discord.Color.from_rgb(196, 158, 70)


class Store:
    def __init__(self):
        self.db: aiosqlite.Connection | None = None

    async def open(self):
        os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
        self.db = await aiosqlite.connect(DB_PATH)
        await self.db.execute("PRAGMA foreign_keys=ON")
        await self.db.executescript("""
        CREATE TABLE IF NOT EXISTS playlists(
          id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL,
          name TEXT NOT NULL COLLATE NOCASE, UNIQUE(owner_id,name));
        CREATE TABLE IF NOT EXISTS tracks(
          id INTEGER PRIMARY KEY, playlist_id INTEGER NOT NULL
          REFERENCES playlists(id) ON DELETE CASCADE,
          position INTEGER NOT NULL, url TEXT NOT NULL,
          UNIQUE(playlist_id,position));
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

    async def mine(self, owner: int):
        cur = await self.db.execute("""
          SELECT p.id,p.name,COUNT(t.id) FROM playlists p
          LEFT JOIN tracks t ON t.playlist_id=p.id
          WHERE p.owner_id=? GROUP BY p.id ORDER BY p.name
        """, (owner,))
        return await cur.fetchall()

    async def get(self, owner: int, name: str):
        cur = await self.db.execute(
            "SELECT id,name FROM playlists WHERE owner_id=? AND name=?", (owner,name))
        return await cur.fetchone()

    async def delete(self, owner: int, name: str):
        cur = await self.db.execute(
            "DELETE FROM playlists WHERE owner_id=? AND name=?", (owner,name))
        await self.db.commit()
        return cur.rowcount > 0

    async def add(self, pid: int, url: str):
        cur = await self.db.execute(
            "SELECT COALESCE(MAX(position),0)+1 FROM tracks WHERE playlist_id=?", (pid,))
        (pos,) = await cur.fetchone()
        await self.db.execute(
            "INSERT INTO tracks(playlist_id,position,url) VALUES(?,?,?)", (pid,pos,url))
        await self.db.commit()
        return pos

    async def tracks(self, pid: int):
        cur = await self.db.execute(
            "SELECT position,url FROM tracks WHERE playlist_id=? ORDER BY position", (pid,))
        return await cur.fetchall()

    async def remove(self, pid: int, pos: int):
        cur = await self.db.execute(
            "DELETE FROM tracks WHERE playlist_id=? AND position=?", (pid,pos))
        await self.db.commit()
        if not cur.rowcount:
            return False
        await self.db.execute(
            "UPDATE tracks SET position=position-1 WHERE playlist_id=? AND position>?", (pid,pos))
        await self.db.commit()
        return True


store = Store()


def embed_for(track: wavelink.Playable, user: discord.abc.User):
    e = discord.Embed(title="🎵 NOW PLAYING", color=GOLD)
    e.description = f"**[{track.title}]({track.uri})**"
    e.add_field(name="Artist", value=track.author or "Unknown", inline=True)
    e.add_field(name="Requested by", value=user.mention, inline=True)
    if track.length:
        e.add_field(name="Duration", value=f"{track.length//60000}:{(track.length//1000)%60:02d}", inline=True)
    if track.artwork:
        e.set_thumbnail(url=track.artwork)
    e.set_footer(text="ABDEL BASET HAMOUDA • MUSIC")
    return e


async def voice_player(inter: discord.Interaction, connect: bool = False):
    if not inter.guild or not isinstance(inter.user, discord.Member):
        await inter.response.send_message("استخدم الأمر داخل سيرفر.", ephemeral=True)
        return None
    if not inter.user.voice or not inter.user.voice.channel:
        await inter.response.send_message("ادخل روم صوتي الأول.", ephemeral=True)
        return None
    if not LAVALINK_URI or not LAVALINK_PASSWORD:
        await inter.response.send_message("محرك الصوت غير مضبوط بعد. إعدادات القوائم متاحة، والتشغيل ينتظر ربط Lavalink.", ephemeral=True)
        return None
    player = inter.guild.voice_client
    if player is None and connect:
        player = await inter.user.voice.channel.connect(cls=wavelink.Player)
    elif player and player.channel != inter.user.voice.channel:
        await player.move_to(inter.user.voice.channel)
    return player


async def queue_track(player: wavelink.Player, track: wavelink.Playable):
    await player.queue.put_wait(track)
    if not player.playing and not player.paused:
        nxt = player.queue.get()
        if nxt:
            await player.play(nxt)


class Panel(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=3600)

    async def interaction_check(self, inter: discord.Interaction) -> bool:
        player = inter.guild.voice_client if inter.guild else None
        if not player or not isinstance(inter.user, discord.Member) or not inter.user.voice or inter.user.voice.channel != player.channel:
            await inter.response.send_message("لازم تكون في نفس الروم الصوتي.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Previous", emoji="⏮️", style=discord.ButtonStyle.secondary)
    async def previous(self, inter: discord.Interaction, button: discord.ui.Button):
        await inter.response.send_message("ميزة الرجوع للأغنية السابقة هتتضاف في المرحلة التالية.", ephemeral=True)

    @discord.ui.button(label="Pause / Resume", emoji="⏯️", style=discord.ButtonStyle.secondary)
    async def pause_resume(self, inter: discord.Interaction, button: discord.ui.Button):
        p = inter.guild.voice_client
        await p.pause(not p.paused)
        await inter.response.send_message("تم تحديث التشغيل.", ephemeral=True)

    @discord.ui.button(label="Skip", emoji="⏭️", style=discord.ButtonStyle.secondary)
    async def skip(self, inter: discord.Interaction, button: discord.ui.Button):
        p = inter.guild.voice_client
        if not p.playing:
            return await inter.response.send_message("مفيش أغنية شغالة.", ephemeral=True)
        await p.skip()
        await inter.response.send_message("تم التخطي.", ephemeral=True)

    @discord.ui.button(label="Shuffle", emoji="🔀", style=discord.ButtonStyle.secondary)
    async def shuffle(self, inter: discord.Interaction, button: discord.ui.Button):
        inter.guild.voice_client.queue.shuffle()
        await inter.response.send_message("تم خلط الانتظار.", ephemeral=True)

    @discord.ui.button(label="Stop", emoji="⏹️", style=discord.ButtonStyle.danger)
    async def stop(self, inter: discord.Interaction, button: discord.ui.Button):
        p = inter.guild.voice_client
        p.queue.clear()
        await p.stop()
        await inter.response.send_message("تم إيقاف الموسيقى.", ephemeral=True)


class PlaylistPicker(discord.ui.Select):
    def __init__(self, owner_id: int, rows):
        self.owner_id = owner_id
        options = [
            discord.SelectOption(label=name[:100], description=f"{count} tracks")
            for _, name, count in rows[:25]
        ]
        super().__init__(placeholder="اختار قائمة التشغيل...", min_values=1, max_values=1, options=options)

    async def callback(self, inter: discord.Interaction):
        if inter.user.id != self.owner_id:
            return await inter.response.send_message("القائمة دي خاصة بصاحبها.", ephemeral=True)
        playlist = await store.get(self.owner_id, self.values[0])
        if not playlist:
            return await inter.response.send_message("القائمة مش موجودة.", ephemeral=True)
        items = await store.tracks(playlist[0])
        if not items:
            return await inter.response.send_message("القائمة فاضية.", ephemeral=True)
        player = await voice_player(inter, connect=True)
        if not player:
            return
        await inter.response.defer()
        loaded = 0
        for _, url in items:
            try:
                result = await wavelink.Playable.search(url)
                if result:
                    track = result[0] if isinstance(result, list) else result.tracks[0]
                    await queue_track(player, track)
                    loaded += 1
            except Exception:
                log.exception("Playlist track failed to load")
        await inter.followup.send(f"🎶 تمت إضافة {loaded} أغنية من **{playlist[1]}** إلى الانتظار.")


class PlaylistPickerView(discord.ui.View):
    def __init__(self, owner_id: int, rows):
        super().__init__(timeout=120)
        self.add_item(PlaylistPicker(owner_id, rows))


class PlaylistGroup(app_commands.Group):
    def __init__(self):
        super().__init__(name="playlist", description="قوائم التشغيل الشخصية")

    @app_commands.command(name="create", description="إنشاء قائمة خاصة بك")
    async def create(self, inter: discord.Interaction, name: str):
        name = name.strip()
        if not 2 <= len(name) <= 40:
            return await inter.response.send_message("اسم القائمة لازم يكون من 2 إلى 40 حرفاً.", ephemeral=True)
        ok = await store.create(inter.user.id, name)
        await inter.response.send_message("✅ اتعملت قائمتك." if ok else "عندك قائمة بنفس الاسم بالفعل.", ephemeral=True)

    @app_commands.command(name="list", description="عرض قوائمك واختيار واحدة للتشغيل")
    async def list_playlists(self, inter: discord.Interaction):
        rows = await store.mine(inter.user.id)
        if not rows:
            return await inter.response.send_message("لسه معندكش قوائم. استخدم /playlist create.", ephemeral=True)
        e = discord.Embed(title="📚 قوائم التشغيل الخاصة بك", color=GOLD)
        for _, name, count in rows[:25]:
            e.add_field(name=name, value=f"{count} أغنية", inline=True)
        await inter.response.send_message(embed=e, view=PlaylistPickerView(inter.user.id, rows), ephemeral=True)

    @app_commands.command(name="delete", description="حذف قائمة تملكها")
    async def delete(self, inter: discord.Interaction, name: str):
        ok = await store.delete(inter.user.id, name)
        await inter.response.send_message("تم حذف القائمة." if ok else "القائمة مش موجودة ضمن قوائمك.", ephemeral=True)

    @app_commands.command(name="add", description="إضافة رابط أغنية لقائمتك")
    async def add(self, inter: discord.Interaction, name: str, url: str):
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return await inter.response.send_message("أدخل رابط https صحيح.", ephemeral=True)
        playlist = await store.get(inter.user.id, name)
        if not playlist:
            return await inter.response.send_message("القائمة مش موجودة ضمن قوائمك.", ephemeral=True)
        pos = await store.add(playlist[0], url)
        await inter.response.send_message(f"➕ اتضاف الرابط لقائمتك في المركز {pos}.", ephemeral=True)

    @app_commands.command(name="remove", description="حذف أغنية من قائمتك برقمها")
    async def remove(self, inter: discord.Interaction, name: str, position: app_commands.Range[int, 1, 500]):
        playlist = await store.get(inter.user.id, name)
        if not playlist:
            return await inter.response.send_message("القائمة مش موجودة ضمن قوائمك.", ephemeral=True)
        ok = await store.remove(playlist[0], position)
        await inter.response.send_message("تم حذف الأغنية." if ok else "الرقم غير موجود.", ephemeral=True)

    @app_commands.command(name="play", description="تشغيل إحدى قوائمك")
    async def play_playlist(self, inter: discord.Interaction, name: str):
        playlist = await store.get(inter.user.id, name)
        if not playlist:
            return await inter.response.send_message("القائمة مش موجودة ضمن قوائمك.", ephemeral=True)
        items = await store.tracks(playlist[0])
        if not items:
            return await inter.response.send_message("القائمة فاضية.", ephemeral=True)
        player = await voice_player(inter, connect=True)
        if not player:
            return
        await inter.response.defer()
        loaded = 0
        for _, url in items:
            try:
                result = await wavelink.Playable.search(url)
                if result:
                    track = result[0] if isinstance(result, list) else result.tracks[0]
                    await queue_track(player, track)
                    loaded += 1
            except Exception:
                log.exception("Playlist track failed")
        await inter.followup.send(f"تمت إضافة {loaded} أغنية للانتظار.")


class MusicBot(commands.Bot):
    async def setup_hook(self):
        await store.open()
        if LAVALINK_URI and LAVALINK_PASSWORD:
            node = wavelink.Node(uri=LAVALINK_URI, password=LAVALINK_PASSWORD)
            await wavelink.Pool.connect(nodes=[node], client=self)
            log.info("Lavalink node connected")
        else:
            log.warning("Lavalink not configured; audio commands will explain setup requirement")
        await self.tree.sync()

    async def close(self):
        await store.close()
        await super().close()


bot = MusicBot(command_prefix="!", intents=discord.Intents.default())
bot.tree.add_command(PlaylistGroup())


@bot.tree.command(name="play", description="تشغيل أغنية من رابط أو بحث")
async def play(inter: discord.Interaction, query: str):
    player = await voice_player(inter, connect=True)
    if not player:
        return
    await inter.response.defer()
    try:
        result = await wavelink.Playable.search(query)
        if not result:
            return await inter.followup.send("ملقتش نتيجة من مصدر الصوت المتصل.")
        if isinstance(result, wavelink.Playlist):
            tracks = list(result.tracks)
            for track in tracks:
                await queue_track(player, track)
            return await inter.followup.send(f"تمت إضافة {len(tracks)} أغنية.")
        track = result[0]
        await queue_track(player, track)
        await inter.followup.send(embed=embed_for(track, inter.user), view=Panel())
    except Exception:
        log.exception("play failed")
        await inter.followup.send("تعذر تحميل الطلب من مصدر الصوت الحالي.")


@bot.tree.command(name="pause", description="إيقاف مؤقت")
async def pause(inter: discord.Interaction):
    p = await voice_player(inter)
    if p:
        await p.pause(True)
        await inter.response.send_message("⏸️ تم الإيقاف المؤقت.")


@bot.tree.command(name="resume", description="استكمال التشغيل")
async def resume(inter: discord.Interaction):
    p = await voice_player(inter)
    if p:
        await p.pause(False)
        await inter.response.send_message("▶️ تم استكمال التشغيل.")


@bot.tree.command(name="skip", description="تخطي الأغنية")
async def skip(inter: discord.Interaction):
    p = await voice_player(inter)
    if p:
        await p.skip()
        await inter.response.send_message("⏭️ تم التخطي.")


@bot.tree.command(name="stop", description="إيقاف الموسيقى ومسح الانتظار")
async def stop(inter: discord.Interaction):
    p = await voice_player(inter)
    if p:
        p.queue.clear()
        await p.stop()
        await inter.response.send_message("⏹️ تم الإيقاف.")


@bot.tree.command(name="queue", description="عرض قائمة الانتظار")
async def queue(inter: discord.Interaction):
    p = await voice_player(inter)
    if not p:
        return
    tracks = list(p.queue)[:10]
    if not tracks:
        return await inter.response.send_message("قائمة الانتظار فاضية.", ephemeral=True)
    e = discord.Embed(title="🎶 QUEUE", color=GOLD)
    e.description = "\n".join(f"{i}. {discord.utils.escape_markdown(t.title)}" for i, t in enumerate(tracks, 1))
    await inter.response.send_message(embed=e)


@bot.tree.command(name="nowplaying", description="عرض لوحة الموسيقى")
async def nowplaying(inter: discord.Interaction):
    p = await voice_player(inter)
    if not p or not p.current:
        return await inter.response.send_message("مفيش أغنية شغالة.", ephemeral=True)
    await inter.response.send_message(embed=embed_for(p.current, inter.user), view=Panel())


@bot.tree.command(name="volume", description="مستوى الصوت من 1 إلى 100")
async def volume(inter: discord.Interaction, level: app_commands.Range[int, 1, 100]):
    p = await voice_player(inter)
    if p:
        await p.set_volume(level)
        await inter.response.send_message(f"🔊 الصوت {level}%.")


@bot.tree.command(name="shuffle", description="خلط قائمة الانتظار")
async def shuffle(inter: discord.Interaction):
    p = await voice_player(inter)
    if p:
        p.queue.shuffle()
        await inter.response.send_message("🔀 تم خلط الانتظار.")


@bot.event
async def on_ready():
    log.info("Logged in as %s", bot.user)


@bot.event
async def on_wavelink_track_end(payload: wavelink.TrackEndEventPayload):
    player = payload.player
    if player and player.queue and not player.playing:
        nxt = player.queue.get()
        if nxt:
            await player.play(nxt)


if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN is missing. Add it to your host's secret environment variables.")
bot.run(TOKEN)
