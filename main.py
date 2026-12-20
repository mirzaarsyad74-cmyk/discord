import os
import sys
import json
import asyncio
import logging
from typing import Optional, List
from dotenv import load_dotenv

import discord
from discord.ext import commands, tasks

from scraper import CsRinScraper, FORUM_URL
from monitor import ForumMonitor, TopicUpdateEvents
from release_filter import classify_release
from discord_poster import (
    create_post_embed,
    create_title_change_embed,
    create_op_update_embed,
    create_new_thread_embed,
    safe_webhook_send,
    extract_metadata
)

# Set up UTF-8 for Windows console
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("release_monitor_bot")

# Load environment & config
load_dotenv()

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")

def load_config() -> dict:
    try:
        from web_admin import load_effective_config
        return load_effective_config()
    except Exception as e:
        logger.error(f"Error loading config via web_admin: {e}")
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"Error reading config.json: {e}")
    return {
        "watch_steamrip": False,
        "watch_steamunlockonennabe": True,
        "watch_steam_deals": True,
        "watch_steam_free_games": True,
        "watch_steam_versions": True,
        "watch_denuvo_status": True,
        "watch_steam_app_patches": True,
        "watch_steam_free_weekends": True,
        "watch_steam_new_launches": True,
        "watch_steam_dlc_launches": True,
        "watch_daily_release_radar": True,
        "watch_steam_top10_suo": True,
        "watch_fitgirl": False,
        "watch_dodi": False,
        "watch_crackwatch_reddit": True,
        "watch_onlinefix": True,
        "watch_wemod": True,
        "watch_flingtrainer": True,
        "watch_csrin": False,
        "enable_global_feed": False,
        "check_interval_seconds": 60,
        "admin_password": "admin"
    }

def save_config(cfg: dict):
    try:
        from web_admin import save_effective_config
        save_effective_config(cfg)
    except Exception as e:
        logger.error(f"Error saving config via web_admin: {e}")
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2, ensure_ascii=False)
        except Exception:
            pass


def resolve_thread_id(cfg: dict, route_key: str, fallback_key: Optional[str] = None) -> Optional[str]:
    """Resolves an optional Discord thread ID/URL from cfg['thread_routes'], with optional fallback."""
    routes = cfg.get("thread_routes") or {}
    val = routes.get(route_key)
    if not val and fallback_key:
        val = routes.get(fallback_key)
    if val:
        return str(val).strip()
    return None

config = load_config()

DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "").strip()
DISCORD_CHANNEL_ID = os.getenv("DISCORD_CHANNEL_ID", "").strip()
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
CSRIN_COOKIE = os.getenv("CSRIN_COOKIE", "").strip() or config.get("csrin_cookie", "")
CHECK_INTERVAL = int(config.get("check_interval_seconds", 120))

# Initialize scraper and monitor
scraper = CsRinScraper(session_cookie=CSRIN_COOKIE)
monitor = ForumMonitor(scraper=scraper)


async def send_updates_to_target(target, events: TopicUpdateEvents, is_webhook: bool = False):
    """Dispatches topic update embeds to Discord channel or Webhook."""
    # 1. Title change alert (crack status, version update, etc.)
    if events.title_change and config.get("alert_on_title_change", True):
        old_t, new_t = events.title_change
        url = f"{FORUM_URL}/viewtopic.php?t={events.topic_id}"
        embed = create_title_change_embed(events.topic_id, old_t, new_t, url)
        try:
            if is_webhook:
                safe_webhook_send(target, embed, username="CS.RIN.RU Monitor")
            else:
                await target.send(embed=embed)
            logger.info(f"Sent title change alert for topic {events.topic_id}")
        except Exception as e:
            logger.error(f"Failed to send title change alert: {e}")

    # 2. Main post (OP) update
    if events.op_update and config.get("alert_on_op_update", True):
        embed = create_op_update_embed(events.op_update)
        try:
            if is_webhook:
                safe_webhook_send(target, embed, username="CS.RIN.RU Monitor")
            else:
                await target.send(embed=embed)
            logger.info(f"Sent OP update embed for topic {events.topic_id}")
        except Exception as e:
            logger.error(f"Failed to send OP update embed: {e}")

    # 3. New posts (filtered by releases_only and csrin_cracks_bypasses_only)
    releases_only = config.get("releases_only", True)
    cracks_only = config.get("csrin_cracks_bypasses_only", True)

    for post in events.new_posts:
        if monitor.is_post_seen(events.topic_id, post):
            logger.debug(f"Post #{post.post_id} already marked seen, skipping.")
            continue

        release_label = None
        if releases_only:
            is_rel, release_label = classify_release(post, cracks_only=cracks_only)
            if not is_rel:
                logger.info(f"Skipping non-crack/comment reply #{post.post_id} by {post.author}")
                monitor.mark_post_seen(events.topic_id, post)
                continue

        # Extract metadata and links for deduplication
        meta = extract_metadata(post.clean_markdown, post.topic_title)
        rel_name = meta.get("release_name")
        links = monitor.extract_download_links(post.clean_markdown)

        # 1. Release signature deduplication (e.g. Game.Title.Crackfix-RUNE)
        if rel_name and monitor.is_release_duplicate(events.topic_id, rel_name):
            logger.info(f"Skipping duplicate release signature: {rel_name} in post #{post.post_id}")
            monitor.mark_post_seen(events.topic_id, post)
            continue

        # 2. Download link deduplication (e.g. same pixeldrain/mega link re-quoted or reposted)
        if links and monitor.is_link_duplicate(events.topic_id, links):
            logger.info(f"Skipping post #{post.post_id} - all download links already posted for this game.")
            monitor.mark_post_seen(events.topic_id, post)
            continue

        embed = create_post_embed(post, release_label=release_label)
        try:
            if is_webhook:
                safe_webhook_send(target, embed, username="CS.RIN.RU Monitor")
            else:
                await target.send(embed=embed)
            logger.info(f"Posted {'RELEASE: ' + release_label if release_label else 'post'} #{post.post_id} by {post.author} to Discord")
            await asyncio.sleep(1)  # pause to prevent rate limits
        except Exception as e:
            logger.error(f"Failed to send post #{post.post_id}: {e}")
        finally:
            monitor.mark_post_seen(events.topic_id, post)
            if rel_name:
                monitor.mark_release_seen(events.topic_id, rel_name)
            if links:
                monitor.mark_links_seen(events.topic_id, links)


async def send_new_thread_to_target(target, thread_info: dict, forum_id: str, is_webhook: bool = False):
    """Dispatches brand new game thread alerts to Discord."""
    embed = create_new_thread_embed(thread_info, forum_id)
    try:
        if is_webhook:
            safe_webhook_send(target, embed, username="CS.RIN.RU Monitor")
        else:
            await target.send(embed=embed)
        logger.info(f"Posted new thread alert: {thread_info.get('title')}")
    except Exception as e:
        logger.error(f"Failed to send new thread alert: {e}")


def create_startup_test_embed():
    """Builds a test embed sent once upon boot to confirm to Discord that the monitor is alive."""
    from datetime import datetime
    embed = discord.Embed(
        title="🟢 Game Release Monitor Online & Active",
        description="Bot has booted successfully on Koyeb (24/7 cloud) and is actively scanning for new releases!",
        color=0x2ECC71,
        timestamp=datetime.now()
    )
    embed.add_field(name="👑 SteamRIP", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="🔓 SUO Wannabe", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="🎀 FitGirl Repacks", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="🌿 DODI Repacks", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="🔥 Reddit r/CrackWatch", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="🎮 Online-Fix.me", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="🪄 WeMod / Wand", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="🎯 FLiNG Trainer", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="⚙️ Steam Client Updates", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="🛡️ Denuvo Tracker", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="📦 Steam App Patches", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="🎉 Steam Free Weekends", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="🚀 Steam Game Launches", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="🧩 Steam DLC Launches", value="`✅ Scanning every 60s`", inline=True)
    embed.add_field(name="⚡ 24/7 Keep-Alive", value="`✅ Armed & Running`", inline=True)
    embed.set_footer(text="Game Release Monitor • Live Startup Test • GMT+8")
    return embed


# ==============================================================================
# MODE A: Discord Bot (Token)
# ==============================================================================

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)


bot_monitor_lock = asyncio.Lock()

@tasks.loop(seconds=CHECK_INTERVAL)
async def bot_monitor_task():
    """Background task running every interval to check for updates."""
    if bot_monitor_lock.locked():
        logger.info("Previous monitor cycle still executing, skipping this tick to avoid duplicate runs.")
        return

    async with bot_monitor_lock:
        if not DISCORD_CHANNEL_ID:
            return
        channel = bot.get_channel(int(DISCORD_CHANNEL_ID))
        if not channel:
            logger.warning(f"Could not find Discord channel ID: {DISCORD_CHANNEL_ID}")
            return

        active_cfg = load_config()

        # Check SteamRIP (https://steamrip.com/ - Pre-installed Steam Games)
        if active_cfg.get("watch_steamrip", True):
            try:
                from external_monitors import create_steamrip_embed
                logger.info("Checking SteamRIP (https://steamrip.com/)...")
                updates = await asyncio.to_thread(monitor.check_steamrip_updates)
                for upd in updates:
                    await channel.send(embed=create_steamrip_embed(upd))
            except Exception as e:
                logger.error(f"Error checking SteamRIP feed: {e}")

        # Check SteamUnlock Wannabe (https://steamunlockonennabe.click/)
        if active_cfg.get("watch_steamunlockonennabe", True):
            try:
                from external_monitors import create_suo_embed
                logger.info("Checking SUO Wannabe (https://steamunlockonennabe.click/)...")
                updates = await asyncio.to_thread(monitor.check_suo_updates)
                for upd in updates:
                    await channel.send(embed=create_suo_embed(upd))
            except Exception as e:
                logger.error(f"Error checking SUO Wannabe feed: {e}")

        # Check Steam Deals & Promotions (Prices in MYR/RM)
        if active_cfg.get("watch_steam_deals", True):
            try:
                from external_monitors import create_steam_deal_embed
                logger.info("Checking Steam Specials & Promotions (MYR/RM)...")
                updates = await asyncio.to_thread(monitor.check_steam_deals)
                for upd in updates:
                    await channel.send(embed=create_steam_deal_embed(upd))
            except Exception as e:
                logger.error(f"Error checking Steam deals: {e}")

        # Check 100% Free Steam Games & Giveaways
        if active_cfg.get("watch_steam_free_games", True):
            try:
                from external_monitors import create_steam_free_game_embed
                logger.info("Checking 100% Free Steam Games & Giveaways...")
                updates = await asyncio.to_thread(monitor.check_steam_free_games)
                for upd in updates:
                    await channel.send(embed=create_steam_free_game_embed(upd))
            except Exception as e:
                logger.error(f"Error checking Steam free games: {e}")

        # Check Denuvo Status & Removal Tracker
        if active_cfg.get("watch_denuvo_status", True):
            try:
                from external_monitors import create_denuvo_embed
                logger.info("Checking Denuvo Status & Removal Tracker...")
                denuvo_updates = await asyncio.to_thread(monitor.check_denuvo_status, active_cfg.get("denuvo_watchlist"))
                for upd in denuvo_updates:
                    await channel.send(embed=create_denuvo_embed(upd))
            except Exception as e:
                logger.error(f"Error checking Denuvo status: {e}")

        # Check Steam App Patches & Depots
        if active_cfg.get("watch_steam_app_patches", True):
            try:
                from external_monitors import create_steam_patch_embed
                logger.info("Checking Steam App Patches & Announcements...")
                patch_updates = await asyncio.to_thread(monitor.check_steam_app_patches, active_cfg.get("monitored_steam_apps"))
                for upd in patch_updates:
                    await channel.send(embed=create_steam_patch_embed(upd))
            except Exception as e:
                logger.error(f"Error checking Steam app patches: {e}")

        # Check Steam Free Weekends
        if active_cfg.get("watch_steam_free_weekends", True):
            try:
                from external_monitors import create_steam_free_weekend_embed
                logger.info("Checking Steam Free Weekend promotions...")
                fw_updates = await asyncio.to_thread(monitor.check_steam_free_weekends)
                for upd in fw_updates:
                    await channel.send(embed=create_steam_free_weekend_embed(upd))
            except Exception as e:
                logger.error(f"Error checking Steam Free Weekends: {e}")

        # Check Steam New Game & DLC Launches
        if active_cfg.get("watch_steam_new_launches", True) or active_cfg.get("watch_steam_dlc_launches", True):
            try:
                from external_monitors import create_steam_new_launch_embed
                inc_games = active_cfg.get("watch_steam_new_launches", True)
                inc_dlc = active_cfg.get("watch_steam_dlc_launches", True)
                logger.info("Checking Steam New Game & DLC Launches...")
                launch_updates = await asyncio.to_thread(monitor.check_steam_new_launches, include_games=inc_games, include_dlc=inc_dlc)
                for upd in launch_updates:
                    await channel.send(embed=create_steam_new_launch_embed(upd))
            except Exception as e:
                logger.error(f"Error checking Steam new launches: {e}")

        # Check Daily Steam Release Radar (12:00 AM GMT+8)
        if active_cfg.get("watch_daily_release_radar", True):
            try:
                from daily_release_radar import create_daily_release_radar_embed
                daily_data = await asyncio.to_thread(monitor.check_daily_release_radar)
                if daily_data:
                    logger.info(f"Posting Daily Steam Release Radar for {daily_data['date_display']}...")
                    embed = create_daily_release_radar_embed(daily_data)
                    poster_file = discord.File(daily_data["poster_path"], filename="daily_radar.png")
                    embed.set_image(url="attachment://daily_radar.png")
                    await channel.send(embed=embed, file=poster_file)
                    logger.info("Successfully posted Daily Steam Release Radar!")
            except Exception as e:
                logger.error(f"Error checking Daily Steam Release Radar: {e}")

        # Check SUO Top 10 Radars (Hourly, Daily 12am, Weekly Mon 12am, Monthly Month-End 12am)
        if active_cfg.get("watch_steam_top10_suo", True):
            try:
                from steam_top10_radar import create_steam_top10_radar_embed
                due_radars = await asyncio.to_thread(monitor.check_all_due_steam_top10_radars)
                for top10_data in due_radars:
                    cadence_name = top10_data.get("cadence_name", "Hourly Radar")
                    logger.info(f"Posting {cadence_name} for {top10_data['date_display']}...")
                    embed = create_steam_top10_radar_embed(top10_data)
                    poster_file = discord.File(top10_data["poster_path"], filename="steam_top10_radar.png")
                    embed.set_image(url="attachment://steam_top10_radar.png")
                    await channel.send(embed=embed, file=poster_file)
                    logger.info(f"Successfully posted {cadence_name} to Discord!")
            except Exception as e:
                logger.error(f"Error checking SUO Top 10 Radars: {e}")


        # Check monitored game topics (CS.RIN.RU)
        if active_cfg.get("watch_csrin", False):
            topics = active_cfg.get("topics", [])
            for topic_raw in topics:
                t_id = scraper.extract_topic_id(topic_raw)
                try:
                    events = await asyncio.to_thread(monitor.check_topic, t_id)
                    await send_updates_to_target(channel, events, is_webhook=False)
                except Exception as e:
                    logger.error(f"Error checking topic {t_id}: {e}")

            # Check monitored subforums (if any)
            subforums = active_cfg.get("subforums", [])
            for f_raw in subforums:
                f_id = scraper.extract_forum_id(f_raw)
                try:
                    new_threads = await asyncio.to_thread(monitor.check_subforum, f_id)
                    for th in new_threads:
                        await send_new_thread_to_target(channel, th, f_id, is_webhook=False)
                except Exception as e:
                    logger.error(f"Error checking subforum {f_id}: {e}")

            # Check Global Live Feed (all new games & Steam updates)
            if active_cfg.get("enable_global_feed", False):
                feed_ids = active_cfg.get("subforum_feeds", ["10"])
                cracks_only = active_cfg.get("csrin_cracks_bypasses_only", True)
                for fid in feed_ids:
                    try:
                        feed_posts = await asyncio.to_thread(monitor.check_live_feed, fid)
                        for post in feed_posts:
                            is_rel, release_label = classify_release(post, cracks_only=cracks_only)
                            if not is_rel:
                                monitor.mark_post_seen(post.topic_id, post)
                                continue

                            meta = extract_metadata(post.clean_markdown, post.topic_title)
                            rel_name = meta.get("release_name")
                            links = monitor.extract_download_links(post.clean_markdown)

                            if rel_name and monitor.is_release_duplicate(post.topic_id, rel_name):
                                logger.info(f"Skipping duplicate release signature: {rel_name}")
                                monitor.mark_post_seen(post.topic_id, post)
                                continue

                            if links and monitor.is_link_duplicate(post.topic_id, links):
                                logger.info(f"Skipping global feed post #{post.post_id} - all download links already posted.")
                                monitor.mark_post_seen(post.topic_id, post)
                                continue

                            embed = create_post_embed(post, release_label=release_label)
                            await channel.send(embed=embed)
                            logger.info(f"Posted Global Feed [{release_label}] for {post.topic_title} #{post.post_id}")
                            monitor.mark_post_seen(post.topic_id, post)
                            if rel_name:
                                monitor.mark_release_seen(post.topic_id, rel_name)
                            if links:
                                monitor.mark_links_seen(post.topic_id, links)
                            await asyncio.sleep(1)
                    except Exception as e:
                        logger.error(f"Error checking global live feed (f={fid}): {e}")

        # Check Steam Client Version Updates (OpenSteam001/steam-monitor)
        if active_cfg.get("watch_steam_versions", True):
            try:
                steam_updates = await asyncio.to_thread(monitor.check_steam_client_version)
                if steam_updates:
                    from steam_client_watcher import create_steam_monitor_embed
                    for upd in steam_updates:
                        embed = create_steam_monitor_embed(upd)
                        await channel.send(embed=embed)
            except Exception as e:
                logger.error(f"Error checking Steam Client updates: {e}")

        # Check FitGirl Repacks (Signature Magenta Color)
        if active_cfg.get("watch_fitgirl", True):
            try:
                from external_monitors import create_fitgirl_embed
                logger.info("Checking FitGirl Repacks (https://fitgirl-repacks.site/)...")
                updates = await asyncio.to_thread(monitor.check_fitgirl_updates)
                for upd in updates:
                    await channel.send(embed=create_fitgirl_embed(upd))
            except Exception as e:
                logger.error(f"Error checking FitGirl feed: {e}")

        # Check DODI Repacks (Signature Emerald Green Color)
        if active_cfg.get("watch_dodi", True):
            try:
                from external_monitors import create_dodi_embed
                logger.info("Checking DODI Repacks (https://dodi-repacks.site/)...")
                updates = await asyncio.to_thread(monitor.check_dodi_updates)
                for upd in updates:
                    await channel.send(embed=create_dodi_embed(upd))
            except Exception as e:
                logger.error(f"Error checking DODI feed: {e}")

        # Check Reddit r/CrackWatch (Signature Orange-Red Color)
        if active_cfg.get("watch_crackwatch_reddit", True):
            try:
                from external_monitors import create_crackwatch_embed
                logger.info("Checking Reddit r/CrackWatch (r/CrackWatch)...")
                updates = await asyncio.to_thread(monitor.check_crackwatch_updates)
                for upd in updates:
                    await channel.send(embed=create_crackwatch_embed(upd))
            except Exception as e:
                logger.error(f"Error checking r/CrackWatch feed: {e}")

        # Check Online-Fix.me (Multiplayer & Co-op Fixes translated to English)
        if active_cfg.get("watch_onlinefix", True):
            try:
                from external_monitors import create_onlinefix_embed
                logger.info("Checking Online-Fix.me (https://online-fix.me/)...")
                updates = await asyncio.to_thread(monitor.check_onlinefix_updates)
                for upd in updates:
                    await channel.send(embed=create_onlinefix_embed(upd))
            except Exception as e:
                logger.error(f"Error checking Online-Fix feed: {e}")

        # Check WeMod / Wand (Game Trainers & Cheat Updates)
        if active_cfg.get("watch_wemod", True):
            try:
                from external_monitors import create_wemod_embed
                logger.info("Checking WeMod / Wand trainers (https://www.wemod.com/cheats?sort=latest)...")
                updates = await asyncio.to_thread(monitor.check_wemod_updates)
                for upd in updates:
                    await channel.send(embed=create_wemod_embed(upd))
            except Exception as e:
                logger.error(f"Error checking WeMod feed: {e}")

        # Check FLiNG Trainer (PC Game Cheats & Trainers)
        if active_cfg.get("watch_flingtrainer", True) or active_cfg.get("watch_fling", True):
            try:
                from external_monitors import create_fling_embed
                logger.info("Checking FLiNG Trainer (https://flingtrainer.com/feed/)...")
                updates = await asyncio.to_thread(monitor.check_fling_updates)
                for upd in updates:
                    await channel.send(embed=create_fling_embed(upd))
            except Exception as e:
                logger.error(f"Error checking FLiNG Trainer feed: {e}")


@bot.event
async def on_ready():
    # Auto-set Bot user avatar if missing
    try:
        if bot.user and not bot.user.avatar:
            icon_path = os.path.join(os.path.dirname(__file__), "assets", "icons", "discord_app_icon.png")
            if os.path.exists(icon_path):
                with open(icon_path, "rb") as f:
                    await bot.user.edit(avatar=f.read())
                logger.info("Auto-configured Discord Bot user avatar from assets/icons/discord_app_icon.png!")
    except Exception as e:
        logger.debug(f"Could not auto-set bot avatar: {e}")

    active_monitors = []
    if config.get("watch_steamrip", False):
        active_monitors.append("SteamRIP")
    if config.get("watch_steamunlockonennabe", True):
        active_monitors.append("SUO Wannabe")
    if config.get("watch_steam_deals", True):
        active_monitors.append("Steam Deals (MYR)")
    if config.get("watch_steam_free_games", True):
        active_monitors.append("Steam Free Games")
    if config.get("watch_fitgirl", False):
        active_monitors.append("FitGirl")
    if config.get("watch_dodi", False):
        active_monitors.append("DODI")
    if config.get("watch_crackwatch_reddit", True):
        active_monitors.append("r/CrackWatch")
    if config.get("watch_onlinefix", True):
        active_monitors.append("Online-Fix (Co-op)")
    if config.get("watch_wemod", True):
        active_monitors.append("WeMod (Wand)")
    if config.get("watch_flingtrainer", True) or config.get("watch_fling", True):
        active_monitors.append("FLiNG Trainer")
    if config.get("watch_steam_versions", True):
        active_monitors.append("Steam Client")
    if config.get("watch_denuvo_status", True):
        active_monitors.append("Denuvo Tracker")
    if config.get("watch_steam_app_patches", True):
        active_monitors.append("Steam App Patches")
    if config.get("watch_steam_free_weekends", True):
        active_monitors.append("Steam Free Weekends")
    if config.get("watch_steam_new_launches", True):
        active_monitors.append("Steam New Game Launches")
    if config.get("watch_steam_dlc_launches", True):
        active_monitors.append("Steam DLC Launches")
    if config.get("watch_csrin", False):
        active_monitors.append(f"CS.RIN.RU ({len(config.get('topics', []))} topics)")

    logger.info(f"Logged in as {bot.user} (ID: {bot.user.id})")
    logger.info(f"Actively monitoring: {', '.join(active_monitors)} every {CHECK_INTERVAL}s.")
    
    try:
        synced = await bot.tree.sync()
        logger.info(f"Synced {len(synced)} application commands.")
    except Exception as e:
        logger.warning(f"Failed to sync slash commands: {e}")

    if not bot_monitor_task.is_running():
        bot_monitor_task.start()

    if DISCORD_CHANNEL_ID:
        try:
            channel = bot.get_channel(int(DISCORD_CHANNEL_ID))
            if channel:
                await channel.send(embed=create_startup_test_embed())
                logger.info("🚀 Sent startup test embed to Discord channel!")
        except Exception as ex:
            logger.warning(f"Could not send startup test embed: {ex}")


# Bot Commands
@bot.command(name="check")
async def cmd_check(ctx: commands.Context):
    """Forces an immediate check of all active monitors."""
    msg = await ctx.send("🔍 Checking monitors for new game releases & updates...")
    total_new = 0

    if config.get("watch_steamrip", True):
        from external_monitors import create_steamrip_embed
        for upd in await asyncio.to_thread(monitor.check_steamrip_updates):
            total_new += 1
            await ctx.send(embed=create_steamrip_embed(upd))

    if config.get("watch_steamunlockonennabe", True):
        from external_monitors import create_suo_embed
        for upd in await asyncio.to_thread(monitor.check_suo_updates):
            total_new += 1
            await ctx.send(embed=create_suo_embed(upd))

    if config.get("watch_fitgirl", True):
        from external_monitors import create_fitgirl_embed
        for upd in await asyncio.to_thread(monitor.check_fitgirl_updates):
            total_new += 1
            await ctx.send(embed=create_fitgirl_embed(upd))

    if config.get("watch_dodi", True):
        from external_monitors import create_dodi_embed
        for upd in await asyncio.to_thread(monitor.check_dodi_updates):
            total_new += 1
            await ctx.send(embed=create_dodi_embed(upd))

    if config.get("watch_crackwatch_reddit", True):
        from external_monitors import create_crackwatch_embed
        for upd in await asyncio.to_thread(monitor.check_crackwatch_updates):
            total_new += 1
            await ctx.send(embed=create_crackwatch_embed(upd))

    if config.get("watch_onlinefix", True):
        from external_monitors import create_onlinefix_embed
        for upd in await asyncio.to_thread(monitor.check_onlinefix_updates):
            total_new += 1
            await ctx.send(embed=create_onlinefix_embed(upd))

    if config.get("watch_wemod", True):
        from external_monitors import create_wemod_embed
        for upd in await asyncio.to_thread(monitor.check_wemod_updates):
            total_new += 1
            await ctx.send(embed=create_wemod_embed(upd))

    if config.get("watch_flingtrainer", True) or config.get("watch_fling", True):
        from external_monitors import create_fling_embed
        for upd in await asyncio.to_thread(monitor.check_fling_updates):
            total_new += 1
            await ctx.send(embed=create_fling_embed(upd))

    if config.get("watch_denuvo_status", True):
        from external_monitors import create_denuvo_embed
        for upd in await asyncio.to_thread(monitor.check_denuvo_status, config.get("denuvo_watchlist")):
            total_new += 1
            await ctx.send(embed=create_denuvo_embed(upd))

    if config.get("watch_steam_app_patches", True):
        from external_monitors import create_steam_patch_embed
        for upd in await asyncio.to_thread(monitor.check_steam_app_patches, config.get("monitored_steam_apps")):
            total_new += 1
            await ctx.send(embed=create_steam_patch_embed(upd))

    if config.get("watch_steam_free_weekends", True):
        from external_monitors import create_steam_free_weekend_embed
        for upd in await asyncio.to_thread(monitor.check_steam_free_weekends):
            total_new += 1
            await ctx.send(embed=create_steam_free_weekend_embed(upd))

    if config.get("watch_steam_new_launches", True) or config.get("watch_steam_dlc_launches", True):
        from external_monitors import create_steam_new_launch_embed
        inc_games = config.get("watch_steam_new_launches", True)
        inc_dlc = config.get("watch_steam_dlc_launches", True)
        for upd in await asyncio.to_thread(monitor.check_steam_new_launches, include_games=inc_games, include_dlc=inc_dlc):
            total_new += 1
            await ctx.send(embed=create_steam_new_launch_embed(upd))

    if config.get("watch_csrin", False):
        topics = config.get("topics", [])
        for topic_raw in topics:
            t_id = scraper.extract_topic_id(topic_raw)
            events = await asyncio.to_thread(monitor.check_topic, t_id)
            total_new += len(events.new_posts)
            await send_updates_to_target(ctx.channel, events, is_webhook=False)

    await msg.edit(content=f"✅ Check complete! Found {total_new} new update(s) across active monitors.")


@bot.command(name="add")
async def cmd_add(ctx: commands.Context, url_or_id: str):
    """Adds a new game topic URL or ID to monitoring list."""
    t_id = scraper.extract_topic_id(url_or_id)
    if not t_id or not t_id.isdigit():
        await ctx.send("❌ Please provide a valid CS.RIN.RU topic URL or ID (e.g., `!add https://cs.rin.ru/forum/viewtopic.php?t=12345`).")
        return

    topics = config.setdefault("topics", [])
    # Check if already added
    for existing in topics:
        if scraper.extract_topic_id(existing) == t_id:
            await ctx.send(f"⚠️ Topic `{t_id}` is already in the monitor list!")
            return

    msg = await ctx.send(f"⏳ Inspecting topic `{t_id}` on CS.RIN.RU...")
    meta = scraper.get_topic_metadata(t_id)
    title = meta.title or f"Topic {t_id}"

    # Add and save
    full_url = f"{FORUM_URL}/viewtopic.php?t={t_id}"
    topics.append(full_url)
    save_config(config)

    # Initialize tracking so we don't backfill old posts
    monitor.check_topic(t_id, is_first_run_init=True)

    await msg.edit(content=f"✅ **Added to monitor!**\n🎮 **Game/Topic:** `{title}`\n🔗 **Link:** {full_url}\nWill now auto-post new updates!")


@bot.command(name="remove")
async def cmd_remove(ctx: commands.Context, url_or_id: str):
    """Removes a game topic from monitoring list."""
    t_id = scraper.extract_topic_id(url_or_id)
    topics = config.get("topics", [])
    found_idx = -1
    for i, t in enumerate(topics):
        if scraper.extract_topic_id(t) == t_id:
            found_idx = i
            break

    if found_idx == -1:
        await ctx.send(f"❌ Topic `{t_id}` not found in the monitor list.")
        return

    removed_url = topics.pop(found_idx)
    save_config(config)
    monitor.remove_topic(t_id)
    await ctx.send(f"🗑️ Removed topic `{t_id}` from monitor list.")


@bot.command(name="list")
async def cmd_list(ctx: commands.Context):
    """Lists all actively monitored games and topics."""
    topics = config.get("topics", [])
    if not topics:
        await ctx.send("No topics currently monitored. Use `!add <url>` to add one!")
        return

    embed = discord.Embed(
        title=f"📋 Monitored Game Topics ({len(topics)})",
        color=0x3498DB
    )
    lines = []
    state_topics = monitor.state.get("topics", {})
    for t in topics:
        t_id = scraper.extract_topic_id(t)
        t_data = state_topics.get(t_id, {})
        title = t_data.get("title", f"Topic {t_id}")
        seen_count = len(t_data.get("seen_post_ids", []))
        lines.append(f"• **[{title}]({FORUM_URL}/viewtopic.php?t={t_id})** (ID: `{t_id}`, `{seen_count}` posts seen)")

    embed.description = "\n\n".join(lines)
    embed.set_footer(text="Use !add <url> or !remove <url> to manage topics")
    await ctx.send(embed=embed)


@bot.command(name="status")
async def cmd_status(ctx: commands.Context):
    """Displays monitor status and active settings."""
    embed = discord.Embed(
        title="🤖 Game Release Monitor Status",
        color=0x6C5CE7
    )
    embed.add_field(name="SteamRIP Monitor", value="**✅ ACTIVE (steamrip.com)**" if config.get("watch_steamrip", False) else "❌ Disabled", inline=True)
    embed.add_field(name="SUO Wannabe", value="**✅ ACTIVE (steamunlockonennabe.click)**" if config.get("watch_steamunlockonennabe", True) else "❌ Disabled", inline=True)
    embed.add_field(name="Steam Specials (MYR)", value="**✅ ACTIVE (RM Pricing)**" if config.get("watch_steam_deals", True) else "❌ Disabled", inline=True)
    embed.add_field(name="Steam Free Games", value="**✅ ACTIVE (100% Off / Keep Forever)**" if config.get("watch_steam_free_games", True) else "❌ Disabled", inline=True)
    embed.add_field(name="FitGirl Repacks", value="**✅ ACTIVE**" if config.get("watch_fitgirl", False) else "❌ Disabled", inline=True)
    embed.add_field(name="DODI Repacks", value="**✅ ACTIVE**" if config.get("watch_dodi", False) else "❌ Disabled", inline=True)
    embed.add_field(name="r/CrackWatch", value="**✅ ACTIVE**" if config.get("watch_crackwatch_reddit", True) else "❌ Disabled", inline=True)
    embed.add_field(name="Steam Client Watch", value="**✅ ACTIVE**" if config.get("watch_steam_versions", True) else "❌ Disabled", inline=True)
    embed.add_field(name="Denuvo Tracker", value="**✅ ACTIVE**" if config.get("watch_denuvo_status", True) else "❌ Disabled", inline=True)
    embed.add_field(name="Steam App Patches", value="**✅ ACTIVE**" if config.get("watch_steam_app_patches", True) else "❌ Disabled", inline=True)
    embed.add_field(name="Steam Free Weekends", value="**✅ ACTIVE**" if config.get("watch_steam_free_weekends", True) else "❌ Disabled", inline=True)
    embed.add_field(name="Steam Game Launches", value="**✅ ACTIVE**" if config.get("watch_steam_new_launches", True) else "❌ Disabled", inline=True)
    embed.add_field(name="Steam DLC Launches", value="**✅ ACTIVE**" if config.get("watch_steam_dlc_launches", True) else "❌ Disabled", inline=True)
    embed.add_field(name="Daily Release Radar (12am)", value="**✅ ACTIVE**" if config.get("watch_daily_release_radar", True) else "❌ Disabled", inline=True)
    embed.add_field(name="Steam Top 10 SUO (Hourly)", value="**✅ ACTIVE (Every 1hr on :00)**" if config.get("watch_steam_top10_suo", True) else "❌ Disabled", inline=True)
    embed.add_field(name="CS.RIN.RU", value="❌ **TURNED OFF**" if not config.get("watch_csrin", False) else f"✅ Active ({len(config.get('topics', []))} topics)", inline=True)
    embed.add_field(name="Check Interval", value=f"`{CHECK_INTERVAL}` seconds", inline=True)
    embed.set_footer(text=f"Serving channel: #{ctx.channel.name}")
    await ctx.send(embed=embed)


@bot.command(name="latest")
async def cmd_latest(ctx: commands.Context, url_or_id: Optional[str] = None):
    """Previews the latest post in a monitored topic right now."""
    topics = config.get("topics", [])
    if not topics:
        await ctx.send("No topics configured.")
        return
    target_id = scraper.extract_topic_id(url_or_id) if url_or_id else scraper.extract_topic_id(topics[0])
    msg = await ctx.send(f"⏳ Fetching latest post for topic `{target_id}`...")
    
    meta = scraper.get_topic_metadata(target_id)
    posts = scraper.get_posts_page(target_id, start=meta.max_start, topic_title=meta.title)
    if not posts:
        await msg.edit(content=f"Could not retrieve posts for topic `{target_id}`.")
        return
    
    latest_post = posts[-1]
    embed = create_post_embed(latest_post)
    await msg.edit(content="Here is the latest post on CS.RIN.RU:", embed=embed)


# Slash command equivalents
@bot.tree.command(name="list", description="List all monitored games and topics")
async def slash_list(interaction: discord.Interaction):
    ctx = await commands.Context.from_interaction(interaction)
    await cmd_list(ctx)

@bot.tree.command(name="add", description="Add a game forum topic URL or ID to monitor")
async def slash_add(interaction: discord.Interaction, url: str):
    ctx = await commands.Context.from_interaction(interaction)
    await cmd_add(ctx, url)

@bot.tree.command(name="remove", description="Remove a game forum topic from monitoring")
async def slash_remove(interaction: discord.Interaction, url_or_id: str):
    ctx = await commands.Context.from_interaction(interaction)
    await cmd_remove(ctx, url_or_id)

@bot.tree.command(name="check", description="Force an immediate check for new forum posts")
async def slash_check(interaction: discord.Interaction):
    ctx = await commands.Context.from_interaction(interaction)
    await cmd_check(ctx)

@bot.command(name="daily_radar")
async def cmd_daily_radar(ctx: commands.Context):
    """Manually generates and posts the Daily Steam Release Radar right now."""
    msg = await ctx.send("⏳ Fetching today's releases and rendering Daily Steam Release Radar...")
    from daily_release_radar import create_daily_release_radar_embed
    daily_data = await asyncio.to_thread(monitor.check_daily_release_radar, force=True)
    if daily_data:
        embed = create_daily_release_radar_embed(daily_data)
        poster_file = discord.File(daily_data["poster_path"], filename="daily_radar.png")
        embed.set_image(url="attachment://daily_radar.png")
        await msg.delete()
        await ctx.send(embed=embed, file=poster_file)
    else:
        await msg.edit(content="No daily release radar data could be generated.")

@bot.tree.command(name="daily_radar", description="Generate and post today's Steam Release Radar right now")
async def slash_daily_radar(interaction: discord.Interaction):
    ctx = await commands.Context.from_interaction(interaction)
    await cmd_daily_radar(ctx)

@bot.command(name="top10")
async def cmd_top10(ctx: commands.Context, cadence: str = "hourly"):
    """Manually generates and posts the Steam Top 10 SUO Radar right now."""
    cadence = cadence.lower().strip()
    if cadence not in ["hourly", "daily", "weekly", "monthly"]:
        cadence = "hourly"
    msg = await ctx.send(f"⏳ Cross-referencing Steam charts with SUO catalog ({cadence.capitalize()}) & rendering Infographic Poster...")
    from steam_top10_radar import create_steam_top10_radar_embed
    top10_data = await asyncio.to_thread(monitor.check_steam_top10_radar, force=True, cadence=cadence)
    if top10_data:
        embed = create_steam_top10_radar_embed(top10_data)
        poster_file = discord.File(top10_data["poster_path"], filename="steam_top10_radar.png")
        embed.set_image(url="attachment://steam_top10_radar.png")
        await msg.delete()
        await ctx.send(embed=embed, file=poster_file)
    else:
        await msg.edit(content=f"Could not generate Steam Top 10 ({cadence}) Radar.")

@bot.tree.command(name="top10", description="Generate and post Steam Top 10 SUO Infographic Radar right now")
@discord.app_commands.describe(cadence="Cadence to generate (hourly, daily, weekly, monthly)")
@discord.app_commands.choices(cadence=[
    discord.app_commands.Choice(name="Hourly Radar", value="hourly"),
    discord.app_commands.Choice(name="Daily 24H Recap (12 AM GMT+8)", value="daily"),
    discord.app_commands.Choice(name="Weekly Chart (Mon 12 AM GMT+8)", value="weekly"),
    discord.app_commands.Choice(name="Monthly Hall of Fame (Month-End 12 AM GMT+8)", value="monthly"),
])
async def slash_top10(interaction: discord.Interaction, cadence: str = "hourly"):
    ctx = await commands.Context.from_interaction(interaction)
    await cmd_top10(ctx, cadence=cadence)


# ==============================================================================
# MODE B: Standalone Webhook Runner
# ==============================================================================

async def run_webhook_daemon(webhook_url: str):
    """Lightweight runner when only DISCORD_WEBHOOK_URL is configured."""
    from discord import SyncWebhook
    topics = config.get("topics", [])
    subforums = config.get("subforums", [])
    logger.info("=" * 60)
    logger.info("🚀 Starting in DISCORD WEBHOOK mode!")
    logger.info(f"Target Webhook: {webhook_url[:35]}...")
    logger.info(f"Monitoring {len(topics)} topic(s), {len(subforums)} subforum(s)")
    logger.info(f"Polling interval: {CHECK_INTERVAL} seconds")
    logger.info("=" * 60)

    try:
        webhook = SyncWebhook.from_url(webhook_url)
    except Exception as e:
        logger.error(f"Invalid DISCORD_WEBHOOK_URL: {e}")
        return

    # Auto-set Webhook profile avatar if available
    try:
        icon_path = os.path.join(os.path.dirname(__file__), "assets", "icons", "discord_app_icon.png")
        if os.path.exists(icon_path):
            import base64
            with open(icon_path, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("utf-8")
            requests.patch(webhook_url, json={"avatar": f"data:image/png;base64,{b64}"}, headers={"Content-Type": "application/json"}, timeout=6)
            logger.info("Auto-configured Discord Webhook avatar from assets/icons/discord_app_icon.png!")
    except Exception as e:
        logger.debug(f"Could not auto-set webhook avatar: {e}")

    # Initial check on startup
    for topic_raw in topics:
        t_id = scraper.extract_topic_id(topic_raw)
        if t_id not in monitor.state.get("topics", {}):
            logger.info(f"Initializing topic {t_id} state...")
            monitor.check_topic(t_id, is_first_run_init=True)

    for f_raw in subforums:
        f_id = scraper.extract_forum_id(f_raw)
        if f_id not in monitor.state.get("subforums", {}):
            logger.info(f"Initializing subforum {f_id} state...")
            monitor.check_subforum(f_id, is_first_run_init=True)

    # Send test post on boot only if explicitly enabled (prevents spam on container restarts)
    if os.getenv("SEND_STARTUP_TEST", "").lower() in ("true", "1") or config.get("send_startup_test", False):
        try:
            safe_webhook_send(webhook, create_startup_test_embed(), username="Release Monitor Bot")
            logger.info("🚀 Sent startup test embed to Discord webhook!")
        except Exception as ex:
            logger.warning(f"Could not send startup test embed: {ex}")

    while True:
        try:
            # Re-read topics from config each loop so user edits in config.json apply dynamically!
            current_cfg = load_config()
            active_topics = current_cfg.get("topics", [])
            active_subforums = current_cfg.get("subforums", [])

            # Check SteamRIP (https://steamrip.com/ - Pre-installed Steam Games)
            if current_cfg.get("watch_steamrip", True):
                from external_monitors import create_steamrip_embed
                logger.info("Checking SteamRIP (https://steamrip.com/)...")
                updates = await asyncio.to_thread(monitor.check_steamrip_updates)
                for upd in updates:
                    safe_webhook_send(webhook, create_steamrip_embed(upd), username="SteamRIP Monitor", thread_id=resolve_thread_id(current_cfg, "steamrip"))
                    logger.info(f"Posted SteamRIP release: {upd['title']}")

            # Check SteamUnlock Wannabe (https://steamunlockonennabe.click/)
            suo_new_appids = set()
            if current_cfg.get("watch_steamunlockonennabe", True):
                from external_monitors import create_suo_embed
                logger.info("Checking SUO Wannabe (https://steamunlockonennabe.click/)...")
                updates = await asyncio.to_thread(monitor.check_suo_updates)
                suo_tid = resolve_thread_id(current_cfg, "suo_new_games")
                for upd in updates:
                    suo_new_appids.add(str(upd.get("appid", "")))
                    safe_webhook_send(webhook, create_suo_embed(upd), username="SUO Wannabe Monitor", thread_id=suo_tid)
                    logger.info(f"Posted SUO Wannabe release: {upd['title']}")

            # Check SUO Bypass / Online / HV Status Upgrades
            if current_cfg.get("watch_suo_status_upgrades", True):
                from external_monitors import create_suo_upgrade_embed
                logger.info("Checking SUO Bypass / Online / HV status upgrades...")
                suo_upgrades = await asyncio.to_thread(monitor.check_suo_status_upgrades, suo_new_appids)
                suo_tid = resolve_thread_id(current_cfg, "suo_new_games")
                for upd in suo_upgrades:
                    safe_webhook_send(webhook, create_suo_upgrade_embed(upd), username="SUO Wannabe Monitor", thread_id=suo_tid)
                    logger.info(f"Posted SUO Status Upgrade: {upd['title']} ({', '.join(upd.get('gained_labels', []))})")

            # Check Steam Deals & Promotions (Prices in MYR/RM)
            if current_cfg.get("watch_steam_deals", True):
                from external_monitors import create_steam_deal_embed
                logger.info("Checking Steam Specials & Promotions (MYR/RM)...")
                updates = await asyncio.to_thread(monitor.check_steam_deals)
                deals_tid = resolve_thread_id(current_cfg, "steam_deals")
                for upd in updates:
                    safe_webhook_send(webhook, create_steam_deal_embed(upd), username="Steam Specials", thread_id=deals_tid)
                    logger.info(f"Posted Steam Deal: {upd['name']} (-{upd['discount_percent']}%)")

            # Check 100% Free Steam Games & Giveaways
            if current_cfg.get("watch_steam_free_games", True):
                from external_monitors import create_steam_free_game_embed
                logger.info("Checking 100% Free Steam Games & Giveaways...")
                free_updates = await asyncio.to_thread(monitor.check_steam_free_games)
                free_tid = resolve_thread_id(current_cfg, "steam_free_games")
                for upd in free_updates:
                    safe_webhook_send(webhook, create_steam_free_game_embed(upd), username="Steam Free Games", thread_id=free_tid)
                    logger.info(f"Posted Steam Free Game: {upd['title']}")

            # Check Denuvo Status & Removal Tracker
            if current_cfg.get("watch_denuvo_status", True):
                from external_monitors import create_denuvo_embed
                logger.info("Checking Denuvo Status & Removal Tracker...")
                denuvo_updates = await asyncio.to_thread(monitor.check_denuvo_status, current_cfg.get("denuvo_watchlist"))
                denuvo_tid = resolve_thread_id(current_cfg, "denuvo")
                for upd in denuvo_updates:
                    safe_webhook_send(webhook, create_denuvo_embed(upd), username="Denuvo Tracker", thread_id=denuvo_tid)
                    logger.info(f"Posted Denuvo alert: {upd.get('title')}")

            # Check Steam App Patches & Depots
            if current_cfg.get("watch_steam_app_patches", True):
                from external_monitors import create_steam_patch_embed
                logger.info("Checking Steam App Patches & Announcements...")
                patch_updates = await asyncio.to_thread(monitor.check_steam_app_patches, current_cfg.get("monitored_steam_apps"))
                patch_tid = resolve_thread_id(current_cfg, "steam_app_patches")
                for upd in patch_updates:
                    safe_webhook_send(webhook, create_steam_patch_embed(upd), username="Steam App Patches", thread_id=patch_tid)
                    logger.info(f"Posted Steam Patch: {upd.get('title')}")

            # Check Steam Free Weekends
            if current_cfg.get("watch_steam_free_weekends", True):
                from external_monitors import create_steam_free_weekend_embed
                logger.info("Checking Steam Free Weekend promotions...")
                fw_updates = await asyncio.to_thread(monitor.check_steam_free_weekends)
                fw_tid = resolve_thread_id(current_cfg, "steam_free_weekends")
                for upd in fw_updates:
                    safe_webhook_send(webhook, create_steam_free_weekend_embed(upd), username="Steam Free Weekend", thread_id=fw_tid)
                    logger.info(f"Posted Steam Free Weekend: {upd.get('title')}")

            # Check Steam New Game & DLC Launches
            if current_cfg.get("watch_steam_new_launches", True) or current_cfg.get("watch_steam_dlc_launches", True):
                from external_monitors import create_steam_new_launch_embed
                inc_games = current_cfg.get("watch_steam_new_launches", True)
                inc_dlc = current_cfg.get("watch_steam_dlc_launches", True)
                logger.info("Checking Steam New Game & DLC Launches...")
                launch_updates = await asyncio.to_thread(monitor.check_steam_new_launches, include_games=inc_games, include_dlc=inc_dlc)
                game_launch_tid = resolve_thread_id(current_cfg, "steam_new_launches")
                dlc_launch_tid = resolve_thread_id(current_cfg, "steam_dlc_launches")
                for upd in launch_updates:
                    is_dlc = upd.get("item_type") == "dlc"
                    u_name = "Steam DLC Launches" if is_dlc else "Steam Game Launches"
                    target_tid = dlc_launch_tid if is_dlc else game_launch_tid
                    safe_webhook_send(webhook, create_steam_new_launch_embed(upd), username=u_name, thread_id=target_tid)
                    logger.info(f"Posted Steam Launch [{upd.get('item_type')}]: {upd.get('title')}")

            # Check Daily Steam Release Radar (12:00 AM GMT+8)
            if current_cfg.get("watch_daily_release_radar", True):
                try:
                    from daily_release_radar import create_daily_release_radar_embed
                    daily_data = await asyncio.to_thread(monitor.check_daily_release_radar)
                    if daily_data:
                        logger.info(f"Posting Daily Steam Release Radar for {daily_data['date_display']} via Webhook...")
                        embed = create_daily_release_radar_embed(daily_data)
                        embed.set_image(url="attachment://daily_radar.png")
                        daily_tid = resolve_thread_id(current_cfg, "daily_radar")
                        success = safe_webhook_send(
                            webhook,
                            embed,
                            username="Steam Release Radar",
                            file_path=daily_data["poster_path"],
                            file_name="daily_radar.png",
                            thread_id=daily_tid,
                        )
                        if success:
                            logger.info("Successfully posted Daily Steam Release Radar via webhook!")
                        else:
                            logger.warning("Failed to dispatch Daily Steam Release Radar webhook. Will retry on next check.")
                            monitor.state.get("daily_release_radar", {}).pop("last_posted_date", None)
                except Exception as e:
                    logger.error(f"Error checking Daily Steam Release Radar: {e}")

            # Check Steam Top 10 SUO Radars (Hourly, Daily 12am, Weekly Mon 12am, Monthly Month-End 12am)
            if current_cfg.get("watch_steam_top10_suo", True):
                try:
                    from steam_top10_radar import create_steam_top10_radar_embed
                    due_radars = await asyncio.to_thread(monitor.check_all_due_steam_top10_radars)
                    for top10_data in due_radars:
                        cadence_name = top10_data.get("cadence_name", "Hourly Radar")
                        cad_key = top10_data.get("cadence", "hourly")
                        top10_tid = resolve_thread_id(
                            current_cfg,
                            "suo_top10_hourly" if cad_key == "hourly" else "suo_top10_recaps",
                            "suo_top10",
                        )
                        logger.info(f"Posting {cadence_name} for {top10_data['date_display']} via Webhook...")
                        embed = create_steam_top10_radar_embed(top10_data)
                        embed.set_image(url="attachment://steam_top10_radar.png")
                        success = safe_webhook_send(
                            webhook,
                            embed,
                            username=f"Steam Top 10 ({cadence_name})",
                            file_path=top10_data["poster_path"],
                            file_name="steam_top10_radar.png",
                            thread_id=top10_tid,
                        )
                        if success:
                            logger.info(f"Successfully posted {cadence_name} via webhook!")
                        else:
                            logger.warning(f"Failed to dispatch {cadence_name} webhook. Rolling back state to retry on next check.")
                            cad_key = top10_data.get("cadence", "hourly")
                            cad_state = monitor.state.get("suo_top10_cadences", {}).get(cad_key, {})
                            if top10_data.get("prev_posted_key") is not None:
                                cad_state["last_posted_key"] = top10_data["prev_posted_key"]
                            else:
                                cad_state.pop("last_posted_key", None)
                            monitor.save_state(force=True)
                except Exception as e:
                    logger.error(f"Error checking Steam Top 10 SUO Radars: {e}")


            if current_cfg.get("watch_csrin", False):
                for topic_raw in active_topics:
                    t_id = scraper.extract_topic_id(topic_raw)
                    logger.info(f"Checking CS.RIN.RU topic {t_id}...")
                    events = await asyncio.to_thread(monitor.check_topic, t_id)
                    await send_updates_to_target(webhook, events, is_webhook=True)

                for f_raw in active_subforums:
                    f_id = scraper.extract_forum_id(f_raw)
                    logger.info(f"Checking subforum {f_id} for new threads...")
                    new_threads = await asyncio.to_thread(monitor.check_subforum, f_id)
                    for th in new_threads:
                        await send_new_thread_to_target(webhook, th, f_id, is_webhook=True)

                # Check Global Live Feed (all new games & Steam updates)
                if current_cfg.get("enable_global_feed", False):
                    feed_ids = current_cfg.get("subforum_feeds", ["10"])
                    cracks_only = current_cfg.get("csrin_cracks_bypasses_only", True)
                    for fid in feed_ids:
                        logger.info(f"Checking CS.RIN.RU Global Live Feed (f={fid})...")
                        feed_posts = await asyncio.to_thread(monitor.check_live_feed, fid)
                        for post in feed_posts:
                            is_rel, release_label = classify_release(post, cracks_only=cracks_only)
                            if not is_rel:
                                monitor.mark_post_seen(post.topic_id, post)
                                continue

                            meta = extract_metadata(post.clean_markdown, post.topic_title)
                            rel_name = meta.get("release_name")
                            links = monitor.extract_download_links(post.clean_markdown)

                            if rel_name and monitor.is_release_duplicate(post.topic_id, rel_name):
                                logger.info(f"Skipping duplicate release signature: {rel_name}")
                                monitor.mark_post_seen(post.topic_id, post)
                                continue

                            if links and monitor.is_link_duplicate(post.topic_id, links):
                                logger.info(f"Skipping global feed post #{post.post_id} - all download links already posted.")
                                monitor.mark_post_seen(post.topic_id, post)
                                continue

                            embed = create_post_embed(post, release_label=release_label)
                            safe_webhook_send(webhook, embed, username="CS.RIN.RU Monitor")
                            logger.info(f"Posted Global Feed [{release_label}] for {post.topic_title} #{post.post_id}")
                            monitor.mark_post_seen(post.topic_id, post)
                            if rel_name:
                                monitor.mark_release_seen(post.topic_id, rel_name)
                            if links:
                                monitor.mark_links_seen(post.topic_id, links)

            # Check Steam Client Version Updates (OpenSteam001/steam-monitor)
            if current_cfg.get("watch_steam_versions", True):
                logger.info("Checking official Valve sources for Steam Client updates...")
                steam_updates = await asyncio.to_thread(monitor.check_steam_client_version)
                if steam_updates:
                    from steam_client_watcher import create_steam_monitor_embed
                    sv_tid = resolve_thread_id(current_cfg, "steam_versions")
                    for upd in steam_updates:
                        embed = create_steam_monitor_embed(upd)
                        safe_webhook_send(webhook, embed, username="Steam Client Watch", thread_id=sv_tid)
                        logger.info(f"Posted Steam Client Update: {upd.get('title')} ({upd.get('branch_display')})")

            # Check FitGirl Repacks (Signature Magenta Color)
            if current_cfg.get("watch_fitgirl", True):
                from external_monitors import create_fitgirl_embed
                logger.info("Checking FitGirl Repacks (https://fitgirl-repacks.site/)...")
                updates = await asyncio.to_thread(monitor.check_fitgirl_updates)
                fg_tid = resolve_thread_id(current_cfg, "fitgirl")
                for upd in updates:
                    safe_webhook_send(webhook, create_fitgirl_embed(upd), username="FitGirl Repacks", thread_id=fg_tid)
                    logger.info(f"Posted FitGirl Repack: {upd['title']}")

            # Check DODI Repacks (Signature Emerald Green Color)
            if current_cfg.get("watch_dodi", True):
                from external_monitors import create_dodi_embed
                logger.info("Checking DODI Repacks (https://dodi-repacks.site/)...")
                updates = await asyncio.to_thread(monitor.check_dodi_updates)
                dodi_tid = resolve_thread_id(current_cfg, "dodi")
                for upd in updates:
                    safe_webhook_send(webhook, create_dodi_embed(upd), username="DODI Repacks", thread_id=dodi_tid)
                    logger.info(f"Posted DODI Repack: {upd['title']}")

            # Check Reddit r/CrackWatch (Signature Orange-Red Color)
            if current_cfg.get("watch_crackwatch_reddit", True):
                from external_monitors import create_crackwatch_embed
                logger.info("Checking Reddit r/CrackWatch (r/CrackWatch)...")
                updates = await asyncio.to_thread(monitor.check_crackwatch_updates)
                cw_tid = resolve_thread_id(current_cfg, "crackwatch")
                for upd in updates:
                    safe_webhook_send(webhook, create_crackwatch_embed(upd), username="Reddit CrackWatch", thread_id=cw_tid)
                    logger.info(f"Posted r/CrackWatch: {upd['title']}")

            # Check Online-Fix.me (Multiplayer & Co-op Fixes translated to English)
            if current_cfg.get("watch_onlinefix", True):
                from external_monitors import create_onlinefix_embed
                logger.info("Checking Online-Fix.me (https://online-fix.me/)...")
                updates = await asyncio.to_thread(monitor.check_onlinefix_updates)
                of_tid = resolve_thread_id(current_cfg, "onlinefix")
                for upd in updates:
                    safe_webhook_send(webhook, create_onlinefix_embed(upd), username="Online-Fix.me", thread_id=of_tid)
                    logger.info(f"Posted Online-Fix: {upd['title']}")

            # Check WeMod / Wand (Game Trainers & Cheat Updates)
            if current_cfg.get("watch_wemod", True):
                from external_monitors import create_wemod_embed
                logger.info("Checking WeMod / Wand trainers (https://www.wemod.com/cheats?sort=latest)...")
                updates = await asyncio.to_thread(monitor.check_wemod_updates)
                wemod_tid = resolve_thread_id(current_cfg, "wemod", "trainers")
                for upd in updates:
                    safe_webhook_send(webhook, create_wemod_embed(upd), username="WeMod / Wand", thread_id=wemod_tid)
                    logger.info(f"Posted WeMod Trainer: {upd['game_name']} ({upd['action_type']})")

            # Check FLiNG Trainer (PC Game Cheats & Trainers)
            if current_cfg.get("watch_flingtrainer", True) or current_cfg.get("watch_fling", True):
                from external_monitors import create_fling_embed, FLING_ICON
                logger.info("Checking FLiNG Trainer (https://flingtrainer.com/feed/)...")
                updates = await asyncio.to_thread(monitor.check_fling_updates)
                fling_tid = resolve_thread_id(current_cfg, "fling", "trainers")
                for upd in updates:
                    safe_webhook_send(webhook, create_fling_embed(upd), username="FLiNG Trainer", avatar_url=FLING_ICON, thread_id=fling_tid)
                    logger.info(f"Posted FLiNG Trainer: {upd['game_name']} ({upd['action_type']})")

        except Exception as e:
            logger.error(f"Error during webhook poll: {e}", exc_info=True)

        logger.info(f"Sleeping for {CHECK_INTERVAL} seconds...")
        await asyncio.sleep(CHECK_INTERVAL)


# ==============================================================================
# Application Entry Point & Cloud Health Server
# ==============================================================================

def start_health_server():
    """
    Starts a background HTTP health-check server on port 8000 (or $PORT)
    and an automated keep-alive self-pinger to prevent Koyeb Free Tier from sleeping.
    """
    port_str = os.getenv("PORT", "8000")
    try:
        port = int(port_str)
    except ValueError:
        port = 8000

    from http.server import HTTPServer, BaseHTTPRequestHandler
    import threading
    import urllib.parse
    from web_admin import (
        is_authenticated,
        get_admin_password,
        generate_session_token,
        load_effective_config,
        save_effective_config,
        LOGIN_HTML,
        DASHBOARD_HTML,
        RECENT_LOGS
    )

    class HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed_url = urllib.parse.urlparse(self.path)
            clean_path = parsed_url.path

            # 1. Admin Dashboard
            if clean_path in ["/", "/admin", "/admin/"]:
                if is_authenticated(self.headers.get("Cookie", ""), config):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(DASHBOARD_HTML.encode("utf-8"))
                else:
                    self.send_response(302)
                    self.send_header("Location", "/login")
                    self.end_headers()
                return

            # 2. Login Page
            if clean_path in ["/login", "/login/"]:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(LOGIN_HTML.encode("utf-8"))
                return

            # 3. Logout Endpoint
            if clean_path in ["/logout", "/logout/"]:
                self.send_response(302)
                self.send_header("Set-Cookie", "admin_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
                self.send_header("Location", "/login")
                self.end_headers()
                return

            # 4. Config API (Get active settings)
            if clean_path == "/api/config":
                if not is_authenticated(self.headers.get("Cookie", ""), config):
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": "Unauthorized"}).encode("utf-8"))
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                # Return current effective config
                self.wfile.write(json.dumps(config).encode("utf-8"))
                return

            # 5. Live Logs API
            if clean_path == "/api/logs":
                if not is_authenticated(self.headers.get("Cookie", ""), config):
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": "Unauthorized"}).encode("utf-8"))
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(list(RECENT_LOGS)).encode("utf-8"))
                return

            # 6. Diagnostics / Debug Endpoint
            if clean_path.startswith("/debug"):
                import socket
                import urllib3
                urllib3.disable_warnings()
                report = {}
                
                # DNS
                try:
                    ip = socket.gethostbyname("steamunlockonennabe.duckdns.org")
                    report["dns"] = f"Resolved to {ip}"
                except Exception as ex:
                    report["dns"] = f"Failed: {type(ex).__name__}: {ex}"

                # TCP connects
                try:
                    s = socket.create_connection(("34.158.47.50", 443), timeout=3)
                    s.close()
                    report["tcp_ip"] = "Success (port 443 open)"
                except Exception as ex:
                    report["tcp_ip"] = f"Failed: {type(ex).__name__}: {ex}"

                try:
                    s = socket.create_connection(("steamunlockonennabe.duckdns.org", 443), timeout=3)
                    s.close()
                    report["tcp_domain"] = "Success (port 443 open)"
                except Exception as ex:
                    report["tcp_domain"] = f"Failed: {type(ex).__name__}: {ex}"

                import requests
                for target, headers, verify in [
                    ("https://steamunlockonennabe.duckdns.org/api/onennabe", {"User-Agent": "Mozilla/5.0"}, True),
                    ("https://34.158.47.50/api/onennabe", {"Host": "steamunlockonennabe.duckdns.org", "User-Agent": "Mozilla/5.0"}, False)
                ]:
                    try:
                        r = requests.get(target, headers=headers, verify=verify, timeout=4, stream=True)
                        first_chunk = next(r.iter_content(chunk_size=512, decode_unicode=True))
                        report[target] = f"HTTP {r.status_code}, first_50={first_chunk[:50]!r}"
                        r.close()
                    except Exception as ex:
                        report[target] = f"Failed: {type(ex).__name__}: {ex}"

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(report, indent=2).encode("utf-8"))
                return

            # 7. Koyeb Health Endpoint
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            active_srcs = [
                s for s, enabled in [
                    ("SteamRIP", config.get("watch_steamrip", False)),
                    ("SUO Wannabe", config.get("watch_steamunlockonennabe", True)),
                    ("Steam Deals (MYR)", config.get("watch_steam_deals", True)),
                    ("Steam Free Games", config.get("watch_steam_free_games", True)),
                    ("FitGirl", config.get("watch_fitgirl", False)),
                    ("DODI", config.get("watch_dodi", False)),
                    ("r/CrackWatch", config.get("watch_crackwatch_reddit", True)),
                    ("Online-Fix", config.get("watch_onlinefix", True)),
                    ("WeMod / Wand", config.get("watch_wemod", True)),
                    ("FLiNG Trainer", config.get("watch_flingtrainer", True) or config.get("watch_fling", True)),
                    ("Steam Client", config.get("watch_steam_versions", True)),
                    ("Denuvo Tracker", config.get("watch_denuvo_status", True)),
                    ("Steam App Patches", config.get("watch_steam_app_patches", True)),
                    ("Steam Free Weekends", config.get("watch_steam_free_weekends", True)),
                    ("Steam New Game Launches", config.get("watch_steam_new_launches", True)),
                    ("Steam DLC Launches", config.get("watch_steam_dlc_launches", True)),
                    ("Daily Release Radar (12am GMT+8)", config.get("watch_daily_release_radar", True)),
                    ("SUO Top 10 Radar (Hourly/Daily/Weekly/Monthly)", config.get("watch_steam_top10_suo", True)),
                    ("CS.RIN.RU", config.get("watch_csrin", False)),
                ] if enabled
            ]
            proxy_diag = {}
            try:
                from proxy_manager import get_proxy_diagnostics
                proxy_diag = get_proxy_diagnostics()
            except Exception:
                pass
            resp = json.dumps({
                "status": "healthy",
                "service": "game-release-monitor",
                "check_interval_seconds": int(config.get("check_interval_seconds", 60)),
                "active_sources": active_srcs,
                "proxy": proxy_diag,
            })
            self.wfile.write(resp.encode("utf-8"))

        def do_POST(self):
            parsed_url = urllib.parse.urlparse(self.path)
            clean_path = parsed_url.path
            content_length = int(self.headers.get("Content-Length", 0))
            body_bytes = self.rfile.read(content_length) if content_length > 0 else b""

            # 1. Login Authentication
            if clean_path == "/api/login":
                password = ""
                content_type = self.headers.get("Content-Type", "")
                if "application/json" in content_type:
                    try:
                        data = json.loads(body_bytes.decode("utf-8"))
                        password = data.get("password", "")
                    except Exception:
                        pass
                else:
                    try:
                        parsed_form = urllib.parse.parse_qs(body_bytes.decode("utf-8"))
                        password = parsed_form.get("password", [""])[0]
                    except Exception:
                        pass

                expected_pw = get_admin_password(config)
                if password and password.strip() == expected_pw.strip():
                    token = generate_session_token(password)
                    cookie_val = f"admin_session={token}; Path=/; HttpOnly; Max-Age=2592000; SameSite=Lax"
                    if "application/json" in content_type:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Set-Cookie", cookie_val)
                        self.end_headers()
                        self.wfile.write(json.dumps({"status": "ok", "token": token}).encode("utf-8"))
                    else:
                        self.send_response(302)
                        self.send_header("Set-Cookie", cookie_val)
                        self.send_header("Location", "/admin")
                        self.end_headers()
                else:
                    if "application/json" in content_type:
                        self.send_response(401)
                        self.send_header("Content-Type", "application/json")
                        self.end_headers()
                        self.wfile.write(json.dumps({"status": "error", "message": "Invalid password"}).encode("utf-8"))
                    else:
                        self.send_response(302)
                        self.send_header("Location", "/login?error=1")
                        self.end_headers()
                return

            # 2. Save Config API
            if clean_path == "/api/config":
                if not is_authenticated(self.headers.get("Cookie", ""), config):
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": "Unauthorized"}).encode("utf-8"))
                    return

                try:
                    new_data = json.loads(body_bytes.decode("utf-8"))
                    for k, v in new_data.items():
                        config[k] = v
                    save_config(config)
                    logger.info("Admin Web Interface: Configuration updated & synced to Cloud DB!")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"status": "ok", "message": "Settings saved successfully!"}).encode("utf-8"))
                except Exception as ex:
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"status": "error", "message": str(ex)}).encode("utf-8"))
                return

            # 3. Quick Trigger API
            if clean_path == "/api/trigger":
                if not is_authenticated(self.headers.get("Cookie", ""), config):
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": "Unauthorized"}).encode("utf-8"))
                    return

                try:
                    payload = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
                    action = payload.get("action", "")
                    webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "")

                    if action == "daily_radar":
                        logger.info("Admin Web Interface: Manual trigger for Daily Release Radar...")
                        from daily_release_radar import create_daily_release_radar_embed
                        with monitor._state_lock:
                            daily_data = monitor.check_daily_release_radar(force=True)
                        if daily_data and webhook_url:
                            from discord import SyncWebhook
                            wb = SyncWebhook.from_url(webhook_url)
                            embed = create_daily_release_radar_embed(daily_data)
                            embed.set_image(url="attachment://daily_radar.png")
                            safe_webhook_send(
                                wb,
                                embed,
                                username="Steam Release Radar",
                                file_path=daily_data["poster_path"],
                                file_name="daily_radar.png",
                                thread_id=resolve_thread_id(config, "daily_radar"),
                            )
                        msg = "Daily Steam Release Radar generated & dispatched to Discord!"
                    elif action.startswith("top10_radar"):
                        cadence = "hourly"
                        if "daily" in action:
                            cadence = "daily"
                        elif "weekly" in action:
                            cadence = "weekly"
                        elif "monthly" in action:
                            cadence = "monthly"
                        logger.info(f"Admin Web Interface: Manual trigger for SUO Top 10 ({cadence})...")
                        from steam_top10_radar import create_steam_top10_radar_embed
                        with monitor._state_lock:
                            top10_data = monitor.check_steam_top10_radar(force=True, cadence=cadence)
                        if top10_data and webhook_url:
                            from discord import SyncWebhook
                            wb = SyncWebhook.from_url(webhook_url)
                            embed = create_steam_top10_radar_embed(top10_data)
                            embed.set_image(url="attachment://steam_top10_radar.png")
                            cadence_name = top10_data.get("cadence_name", "Hourly Radar")
                            top10_tid = resolve_thread_id(
                                config,
                                "suo_top10_hourly" if cadence == "hourly" else "suo_top10_recaps",
                                "suo_top10",
                            )
                            safe_webhook_send(
                                wb,
                                embed,
                                username=f"Steam Top 10 ({cadence_name})",
                                file_path=top10_data["poster_path"],
                                file_name="steam_top10_radar.png",
                                thread_id=top10_tid,
                            )
                        msg = f"SUO Top 10 ({cadence.capitalize()}) Infographic Poster generated & dispatched to Discord!"
                    elif action == "check_launches":
                        logger.info("Admin Web Interface: Manual trigger for Steam Launches...")
                        with monitor._state_lock:
                            updates = monitor.check_steam_new_launches()
                        if updates and webhook_url:
                            from discord import SyncWebhook
                            from external_monitors import create_steam_new_launch_embed
                            wb = SyncWebhook.from_url(webhook_url)
                            game_launch_tid = resolve_thread_id(config, "steam_new_launches")
                            dlc_launch_tid = resolve_thread_id(config, "steam_dlc_launches")
                            for upd in updates:
                                is_dlc = upd.get("item_type") == "dlc"
                                u_name = "Steam DLC Launches" if is_dlc else "Steam Game Launches"
                                safe_webhook_send(wb, create_steam_new_launch_embed(upd), username=u_name, thread_id=(dlc_launch_tid if is_dlc else game_launch_tid))
                        msg = f"Steam launches checked! Found {len(updates)} new items."
                    elif action == "check_deals":
                        logger.info("Admin Web Interface: Manual trigger for Steam Deals...")
                        with monitor._state_lock:
                            updates = monitor.check_steam_deals()
                        if updates and webhook_url:
                            from discord import SyncWebhook
                            from external_monitors import create_steam_deal_embed
                            wb = SyncWebhook.from_url(webhook_url)
                            deals_tid = resolve_thread_id(config, "steam_deals")
                            for upd in updates:
                                safe_webhook_send(wb, create_steam_deal_embed(upd), username="Steam Specials", thread_id=deals_tid)
                        msg = f"Steam deals checked! Found {len(updates)} new deals."
                    elif action == "test_proxy":
                        from proxy_manager import _refresh_proxy_pool, get_proxy_diagnostics
                        pool = _refresh_proxy_pool(force=True)
                        diag = get_proxy_diagnostics()
                        msg = (
                            f"Auto-Proxy Pool refreshed ({len(pool)} live proxies). "
                            f"Active routes: {len(diag.get('active_proxy_routes', {}))}, "
                            f"Direct-blocked hosts: {diag.get('direct_blocked_hosts', [])}"
                        )
                    else:
                        msg = f"Unknown action: {action}"

                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"status": "ok", "message": msg}).encode("utf-8"))
                except Exception as ex:
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"status": "error", "message": str(ex)}).encode("utf-8"))
                return

        def log_message(self, format, *args):
            pass  # Suppress probe spam in logs

    try:
        server = HTTPServer(("0.0.0.0", port), HealthHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        logger.info(f"Health check HTTP server listening on port {port} (Koyeb/Cloud ready)")
    except Exception as e:
        logger.warning(f"Could not start health check HTTP server on port {port}: {e}")

    # Automated 24/7 Keep-Alive Worker (prevents Koyeb Free Tier scale-to-zero)
    def keep_alive_worker():
        import time
        import urllib.request
        time.sleep(60)
        app_url = os.getenv("APP_URL", "").strip() or os.getenv("KOYEB_PUBLIC_URL", "").strip() or "https://increasing-saree-yuno74-2b5073cf.koyeb.app"
        while True:
            target_url = app_url or os.getenv("APP_URL", "").strip() or os.getenv("KOYEB_PUBLIC_URL", "").strip() or "https://increasing-saree-yuno74-2b5073cf.koyeb.app"
            if target_url:
                ping_endpoint = f"{target_url.rstrip('/')}/health"
                try:
                    req = urllib.request.Request(ping_endpoint, headers={"User-Agent": "GameReleaseMonitor-KeepAlive/1.0"})
                    with urllib.request.urlopen(req, timeout=10) as res:
                        logger.info(f"⚡ Keep-alive ping sent to {ping_endpoint} (HTTP {res.status}) - keeping Koyeb active!")
                except Exception as ex:
                    logger.debug(f"Keep-alive ping to {ping_endpoint} failed: {ex}")
            # Ping every 20 minutes (1200 seconds)
            time.sleep(1200)

    ka_thread = threading.Thread(target=keep_alive_worker, daemon=True)
    ka_thread.start()



def main():
    start_health_server()
    has_bot_token = bool(DISCORD_BOT_TOKEN and DISCORD_BOT_TOKEN != "your_discord_bot_token_here")
    has_webhook = bool(DISCORD_WEBHOOK_URL and DISCORD_WEBHOOK_URL.startswith("http"))

    if has_bot_token:
        if not DISCORD_CHANNEL_ID or DISCORD_CHANNEL_ID == "your_discord_channel_id_here":
            logger.error(
                "DISCORD_BOT_TOKEN is set, but DISCORD_CHANNEL_ID is missing!\n"
                "Please set DISCORD_CHANNEL_ID in your environment variables."
            )
            sys.exit(1)
        logger.info("Starting Discord Bot client...")
        bot.run(DISCORD_BOT_TOKEN)
    elif has_webhook:
        asyncio.run(run_webhook_daemon(DISCORD_WEBHOOK_URL))
    else:
        print("\n" + "=" * 65)
        print("⚠️  CONFIGURATION REQUIRED")
        print("=" * 65)
        print("No valid Discord Bot Token or Webhook URL found in environment!\n")
        print("Choose ONE of the following two quick options to start:\n")
        print("Option 1: Webhook Mode (Easiest - 1 minute setup)")
        print("  1. In Discord, right click your channel -> Edit Channel -> Integrations -> Webhooks.")
        print("  2. Click 'New Webhook', click 'Copy Webhook URL'.")
        print("  3. Set DISCORD_WEBHOOK_URL in .env (or Koyeb Environment variables)\n")
        print("Option 2: Bot Mode (Interactive with !commands & /slash commands)")
        print("  1. Create a bot at https://discord.com/developers/applications")
        print("  2. Set DISCORD_BOT_TOKEN and DISCORD_CHANNEL_ID\n")
        print("=" * 65 + "\n")
        if os.getenv("PORT") or os.getenv("KOYEB_APP_NAME"):
            import time
            while True:
                time.sleep(60)
        else:
            sys.exit(1)


if __name__ == "__main__":
    main()

