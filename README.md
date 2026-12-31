# Abdel Baset Hamouda — Discord Music Bot

A custom Discord music bot with private, per-user playlists and an interactive music panel.

## Included in this first build
- Personal playlists: each user can only list, add to, remove from, play, and delete their own playlists.
- `/playlist create`, `/playlist list`, `/playlist add`, `/playlist remove`, `/playlist delete`, `/playlist play`.
- The `/playlist list` command shows a private dropdown selector.
- `/play`, `/pause`, `/resume`, `/skip`, `/stop`, `/queue`, `/nowplaying`, `/volume`, `/shuffle`.
- SQLite persistence for playlist metadata and URLs.
- Gold-accented Now Playing embed and interactive controls.

## Requirements
- Python 3.10+.
- Discord bot application with the `bot` and `applications.commands` scopes and Connect/Speak permissions.
- Lavalink v4.2.2+ and Wavelink 3.5.1+ (current Discord voice connections require DAVE-capable versions).
- A Lavalink source configured in a way that complies with the source provider's terms. This repository does not bundle source plugins.

## Setup
1. Install: `python -m pip install -r requirements.txt`.
2. Set `DISCORD_TOKEN`, `LAVALINK_URI`, and `LAVALINK_PASSWORD` as environment variables in your host's secret settings.
3. Run: `python bot.py`.
4. Keep the `data/` directory on persistent storage so playlists survive restarts.

Never commit your bot token or send it in chat. Do not put secrets in this repository.

## Notes
- This is the initial functional foundation, not a claim that a live audio source or hosting service is already configured.
- Audio playback stays unavailable until a compatible Lavalink node and an authorized audio source are configured.
- Seek, previous-track history, loop modes, autoplay, 24/7 reconnect, and per-guild DJ permissions are planned follow-up features.
