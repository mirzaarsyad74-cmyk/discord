"""
Single-run script designed for GitHub Actions cron workflows or scheduled tasks.
Executes one monitoring cycle across CS.RIN.RU, Steam, FitGirl, DODI, and Reddit r/CrackWatch,
posts new releases with distinct signature colors to Discord Webhook, and exits cleanly.
"""
import os
import sys
import json
import logging
from dotenv import load_dotenv
from discord import SyncWebhook

from scraper import CsRinScraper, FORUM_URL
from monitor import ForumMonitor
from release_filter import classify_release
from discord_poster import (
    create_post_embed,
    create_title_change_embed,
    create_op_update_embed,
    create_new_thread_embed,
    safe_webhook_send,
    extract_metadata
)
from steam_client_watcher import create_steam_monitor_embed
from external_monitors import (
    create_fitgirl_embed,
    create_dodi_embed,
    create_crackwatch_embed,
    create_steamrip_embed,
    create_suo_embed,
    create_steam_deal_embed,
    create_steam_free_game_embed,
    create_onlinefix_embed,
    create_wemod_embed,
    create_fling_embed,
    FLING_ICON,
    create_denuvo_embed,
    create_steam_patch_embed,
    create_steam_free_weekend_embed,
    create_steam_new_launch_embed
)

# UTF-8 encoding support
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger("run_once")

load_dotenv()

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")


def load_config() -> dict:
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
        "watch_fitgirl": False,
        "watch_dodi": False,
        "watch_crackwatch_reddit": True,
        "watch_onlinefix": True,
        "watch_wemod": True,
        "watch_flingtrainer": True,
        "watch_csrin": False,
        "enable_global_feed": False,
        "subforum_feeds": [],
        "releases_only": True,
        "topics": [],
        "subforums": []
    }



def main():
    config = load_config()
    webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    csrin_cookie = os.getenv("CSRIN_COOKIE", "").strip() or config.get("csrin_cookie", "")

    if not webhook_url or not webhook_url.startswith("http"):
        logger.error("DISCORD_WEBHOOK_URL environment variable is missing or invalid!")
        sys.exit(1)

    try:
        webhook = SyncWebhook.from_url(webhook_url)
    except Exception as e:
        logger.error(f"Failed to connect to Discord Webhook: {e}")
        sys.exit(1)

    scraper = CsRinScraper(session_cookie=csrin_cookie)
    monitor = ForumMonitor(scraper=scraper)

    topics = config.get("topics", [])
    subforums = config.get("subforums", [])
    releases_only = config.get("releases_only", True)

    logger.info(f"Checking {len(topics)} topic(s)... (Releases Only: {releases_only})")

    # 1. Process Monitored Game Topics (CS.RIN.RU)
    if config.get("watch_csrin", False) and topics:
        for topic_raw in topics:
            t_id = scraper.extract_topic_id(topic_raw)
            logger.info(f"Processing topic ID: {t_id}")

            if t_id not in monitor.state.get("topics", {}):
                logger.info(f"First-time initialization for topic {t_id}...")
                monitor.check_topic(t_id, is_first_run_init=True)
                continue

            events = monitor.check_topic(t_id)

            # Title change
            if events.title_change and config.get("alert_on_title_change", True):
                old_t, new_t = events.title_change
                url = f"{FORUM_URL}/viewtopic.php?t={t_id}"
                embed = create_title_change_embed(t_id, old_t, new_t, url)
                safe_webhook_send(webhook, embed, username="CS.RIN.RU Monitor")
                logger.info(f"Sent title change alert for {t_id}: '{new_t}'")

            # OP update
            if events.op_update and config.get("alert_on_op_update", True):
                embed = create_op_update_embed(events.op_update)
                safe_webhook_send(webhook, embed, username="CS.RIN.RU Monitor")
                logger.info(f"Sent OP update for {t_id}")

            # New posts in topic
            for post in events.new_posts:
                if monitor.is_post_seen(t_id, post):
                    continue

                release_label = None
                cracks_only = config.get("csrin_cracks_bypasses_only", True)
                if releases_only:
                    is_rel, release_label = classify_release(post, cracks_only=cracks_only)
                    if not is_rel:
                        monitor.mark_post_seen(t_id, post)
                        continue

                # Release signature and download link deduplication
                meta = extract_metadata(post.clean_markdown, post.topic_title)
                rel_name = meta.get("release_name")
                links = monitor.extract_download_links(post.clean_markdown)

                if rel_name and monitor.is_release_duplicate(t_id, rel_name):
                    logger.info(f"Skipping duplicate release signature: {rel_name}")
                    monitor.mark_post_seen(t_id, post)
                    continue

                if links and monitor.is_link_duplicate(t_id, links):
                    logger.info(f"Skipping post #{post.post_id} - all download links already posted.")
                    monitor.mark_post_seen(t_id, post)
                    continue

                embed = create_post_embed(post, release_label=release_label)
                safe_webhook_send(webhook, embed, username="CS.RIN.RU Monitor")
                logger.info(f"Posted {release_label or 'post'} #{post.post_id} by {post.author}")
                monitor.mark_post_seen(t_id, post)
                if rel_name:
                    monitor.mark_release_seen(t_id, rel_name)
                if links:
                    monitor.mark_links_seen(t_id, links)

    # 2. Process Subforums (CS.RIN.RU)
    if config.get("watch_csrin", False) and subforums:
        for f_raw in subforums:
            f_id = scraper.extract_forum_id(f_raw)
            if f_id not in monitor.state.get("subforums", {}):
                monitor.check_subforum(f_id, is_first_run_init=True)
                continue

            new_threads = monitor.check_subforum(f_id)
            for th in new_threads:
                embed = create_new_thread_embed(th, f_id)
                safe_webhook_send(webhook, embed, username="CS.RIN.RU Monitor")

    # 3. Global Live Feeds (CS.RIN.RU)
    if config.get("watch_csrin", False) and config.get("enable_global_feed", False):
        feed_ids = config.get("subforum_feeds", ["10"])
        cracks_only = config.get("csrin_cracks_bypasses_only", True)
        for fid in feed_ids:
            logger.info(f"Checking CS.RIN.RU Global Live Feed (f={fid})...")
            feed_posts = monitor.check_live_feed(forum_id=fid)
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

    routes = config.get("thread_routes") or {}
    def resolve_tid(route_key, fallback_key=None):
        val = routes.get(route_key) or (routes.get(fallback_key) if fallback_key else None)
        return str(val).strip() if val else None

    # 4. SteamRIP Watcher (Signature Royal Indigo Color - https://steamrip.com/)
    if config.get("watch_steamrip", False):
        logger.info("Checking SteamRIP (https://steamrip.com/)...")
        sr_updates = monitor.check_steamrip_updates()
        if sr_updates:
            sr_tid = resolve_tid("steamrip")
            for upd in sr_updates:
                embed = create_steamrip_embed(upd)
                safe_webhook_send(webhook, embed, username="SteamRIP Monitor", thread_id=sr_tid)
                logger.info(f"Posted SteamRIP [{upd.get('type')}]: {upd['title']}")

    # 5. SteamUnlock Wannabe Watcher (https://steamunlockonennabe.click/)
    suo_new_appids = set()
    if config.get("watch_steamunlockonennabe", True):
        logger.info("Checking SUO Wannabe (https://steamunlockonennabe.click/)...")
        suo_updates = monitor.check_suo_updates()
        if suo_updates:
            suo_tid = resolve_tid("suo_new_games")
            for upd in suo_updates:
                suo_new_appids.add(str(upd.get("appid", "")))
                embed = create_suo_embed(upd)
                safe_webhook_send(webhook, embed, username="SUO Wannabe Monitor", thread_id=suo_tid)
                logger.info(f"Posted SUO Wannabe release: {upd['title']}")

    # 5b. SUO Bypass / Online / HV Status Upgrades
    if config.get("watch_suo_status_upgrades", True):
        from external_monitors import create_suo_upgrade_embed
        logger.info("Checking SUO Bypass / Online / HV status upgrades...")
        suo_upgrades = monitor.check_suo_status_upgrades(newly_added_appids=suo_new_appids)
        if suo_upgrades:
            suo_tid = resolve_tid("suo_new_games")
            for upd in suo_upgrades:
                safe_webhook_send(webhook, create_suo_upgrade_embed(upd), username="SUO Wannabe Monitor", thread_id=suo_tid)
                logger.info(f"Posted SUO Status Upgrade: {upd['title']}")

    # 6. Steam Deals & Promotions (Prices in MYR / RM)
    if config.get("watch_steam_deals", True):
        logger.info("Checking Steam Specials & Promotions (MYR/RM)...")
        deal_updates = monitor.check_steam_deals()
        if deal_updates:
            deals_tid = resolve_tid("steam_deals")
            for upd in deal_updates:
                embed = create_steam_deal_embed(upd)
                safe_webhook_send(webhook, embed, username="Steam Specials", thread_id=deals_tid)
                logger.info(f"Posted Steam Deal: {upd['name']} (-{upd['discount_percent']}%)")

    # 6b. Steam 100% Free Games Watcher (Free to Keep Forever)
    if config.get("watch_steam_free_games", True):
        logger.info("Checking 100% Free Steam Games & Giveaways...")
        free_updates = monitor.check_steam_free_games()
        if free_updates:
            free_tid = resolve_tid("steam_free_games")
            for upd in free_updates:
                embed = create_steam_free_game_embed(upd)
                safe_webhook_send(webhook, embed, username="Steam Free Games", thread_id=free_tid)
                logger.info(f"Posted Steam Free Game: {upd['title']}")

    # 7. Steam Client Version Watch (OpenSteam001/steam-monitor protobuf)
    if config.get("watch_steam_versions", True):
        logger.info("Checking official Valve sources for Steam Client updates...")
        steam_updates = monitor.check_steam_client_version()
        if steam_updates:
            sv_tid = resolve_tid("steam_versions")
            for upd in steam_updates:
                embed = create_steam_monitor_embed(upd)
                is_beta = "beta" in str(upd.get("channel_name", "")).lower()
                client_bot_name = "Steam Client Beta" if is_beta else "Steam Client Stable"
                safe_webhook_send(webhook, embed, username=client_bot_name, thread_id=sv_tid)
                logger.info(f"Posted Steam Client Update: {upd.get('title')} ({upd.get('branch_display')})")

    # 8. FitGirl Repacks Watcher (Signature Magenta Color)
    if config.get("watch_fitgirl", False):
        logger.info("Checking FitGirl Repacks official feed...")
        fg_updates = monitor.check_fitgirl_updates()
        if fg_updates:
            fg_tid = resolve_tid("fitgirl")
            for upd in fg_updates:
                embed = create_fitgirl_embed(upd)
                safe_webhook_send(webhook, embed, username="FitGirl Repacks", thread_id=fg_tid)
                logger.info(f"Posted FitGirl Repack: {upd['title']}")

    # 9. DODI Repacks Watcher (Signature Emerald Green Color)
    if config.get("watch_dodi", False):
        logger.info("Checking DODI Repacks official feed...")
        dodi_updates = monitor.check_dodi_updates()
        if dodi_updates:
            dodi_tid = resolve_tid("dodi")
            for upd in dodi_updates:
                embed = create_dodi_embed(upd)
                safe_webhook_send(webhook, embed, username="DODI Repacks", thread_id=dodi_tid)
                logger.info(f"Posted DODI Repack: {upd['title']}")

    # 7. Reddit r/CrackWatch Watcher (Signature Orange-Red Color)
    if config.get("watch_crackwatch_reddit", True):
        logger.info("Checking Reddit r/CrackWatch feed...")
        cw_updates = monitor.check_crackwatch_updates()
        if cw_updates:
            cw_tid = resolve_tid("crackwatch")
            for upd in cw_updates:
                embed = create_crackwatch_embed(upd)
                safe_webhook_send(webhook, embed, username="Reddit CrackWatch", thread_id=cw_tid)
                logger.info(f"Posted r/CrackWatch: {upd['title']}")

    # 8. Online-Fix.me Watcher (Signature Neon Electric Aqua Color)
    if config.get("watch_onlinefix", True):
        logger.info("Checking Online-Fix.me feed...")
        of_updates = monitor.check_onlinefix_updates()
        if of_updates:
            of_tid = resolve_tid("onlinefix")
            for upd in of_updates:
                embed = create_onlinefix_embed(upd)
                safe_webhook_send(webhook, embed, username="Online-Fix.me", thread_id=of_tid)
                logger.info(f"Posted Online-Fix: {upd['title']}")

    # 9. WeMod / Wand Watcher (Signature Electric Iris / Wand Indigo Color)
    if config.get("watch_wemod", True):
        logger.info("Checking WeMod / Wand trainer releases & updates...")
        wm_updates = monitor.check_wemod_updates()
        if wm_updates:
            wemod_tid = resolve_tid("wemod", "trainers")
            for upd in wm_updates:
                embed = create_wemod_embed(upd)
                safe_webhook_send(webhook, embed, username="WeMod / Wand", thread_id=wemod_tid)
                logger.info(f"Posted WeMod Trainer: {upd['game_name']} ({upd['action_type']})")

    # 10. FLiNG Trainer Watcher (Signature Steel Cobalt Blue Color)
    if config.get("watch_flingtrainer", True) or config.get("watch_fling", True):
        logger.info("Checking FLiNG Trainer releases & updates...")
        fling_updates = monitor.check_fling_updates()
        if fling_updates:
            fling_tid = resolve_tid("fling", "trainers")
            for upd in fling_updates:
                embed = create_fling_embed(upd)
                safe_webhook_send(webhook, embed, username="FLiNG Trainer", avatar_url=FLING_ICON, thread_id=fling_tid)
                logger.info(f"Posted FLiNG Trainer: {upd['game_name']} ({upd['action_type']})")

    # 11. Denuvo Removal & Addition Tracker
    if config.get("watch_denuvo_status", True):
        logger.info("Checking Denuvo Status & Removal Tracker...")
        denuvo_updates = monitor.check_denuvo_status(config.get("denuvo_watchlist"))
        if denuvo_updates:
            denuvo_tid = resolve_tid("denuvo")
            for upd in denuvo_updates:
                embed = create_denuvo_embed(upd)
                safe_webhook_send(webhook, embed, username="Denuvo Tracker", thread_id=denuvo_tid)
                logger.info(f"Posted Denuvo alert: {upd.get('title')}")

    # 12. Steam App Patches & Depot Watcher
    if config.get("watch_steam_app_patches", True):
        logger.info("Checking Steam App Patches & Announcements...")
        patch_updates = monitor.check_steam_app_patches(config.get("monitored_steam_apps"))
        if patch_updates:
            patch_tid = resolve_tid("steam_app_patches")
            for upd in patch_updates:
                embed = create_steam_patch_embed(upd)
                safe_webhook_send(webhook, embed, username="Steam App Patches", thread_id=patch_tid)
                logger.info(f"Posted Steam Patch: {upd.get('title')}")

    # 13. Steam Free Weekend Watcher
    if config.get("watch_steam_free_weekends", True):
        logger.info("Checking Steam Free Weekend promotions...")
        fw_updates = monitor.check_steam_free_weekends()
        if fw_updates:
            fw_tid = resolve_tid("steam_free_weekends")
            for upd in fw_updates:
                embed = create_steam_free_weekend_embed(upd)
                safe_webhook_send(webhook, embed, username="Steam Free Weekend", thread_id=fw_tid)
                logger.info(f"Posted Steam Free Weekend: {upd.get('title')}")

    # 14. Steam New Game & DLC Launches Watcher
    if config.get("watch_steam_new_launches", True) or config.get("watch_steam_dlc_launches", True):
        logger.info("Checking Steam New Game & DLC Launches...")
        inc_games = config.get("watch_steam_new_launches", True)
        inc_dlc = config.get("watch_steam_dlc_launches", True)
        launch_updates = monitor.check_steam_new_launches(include_games=inc_games, include_dlc=inc_dlc)
        if launch_updates:
            game_tid = resolve_tid("steam_new_launches")
            dlc_tid = resolve_tid("steam_dlc_launches")
            for upd in launch_updates:
                is_dlc = upd.get("item_type") == "dlc"
                u_name = "Steam DLC Launches" if is_dlc else "Steam Game Launches"
                embed = create_steam_new_launch_embed(upd)
                safe_webhook_send(webhook, embed, username=u_name, thread_id=(dlc_tid if is_dlc else game_tid))
                logger.info(f"Posted Steam Launch [{upd.get('item_type')}]: {upd.get('title')}")

    # 15. Daily Steam Release Radar (12:00 AM GMT+8)
    if config.get("watch_daily_release_radar", True):
        logger.info("Checking Daily Steam Release Radar (12:00 AM GMT+8)...")
        from daily_release_radar import create_daily_release_radar_embed
        daily_data = monitor.check_daily_release_radar()
        if daily_data:
            embed = create_daily_release_radar_embed(daily_data)
            embed.set_image(url="attachment://daily_radar.png")
            safe_webhook_send(
                webhook,
                embed,
                username="Steam Release Radar",
                file_path=daily_data["poster_path"],
                file_name="daily_radar.png",
                thread_id=resolve_tid("daily_radar"),
            )
            logger.info("Posted Daily Steam Release Radar!")

    # 16. SUO Top 10 Downloads Radars (Hourly, Daily 12am, Weekly Mon 12am, Monthly Month-End 12am)
    if config.get("watch_steam_top10_suo", True):
        logger.info("Checking SUO Top 10 Radars...")
        from steam_top10_radar import create_steam_top10_radar_embed
        due_radars = monitor.check_all_due_steam_top10_radars()
        for top10_data in due_radars:
            cadence_name = top10_data.get("cadence_name", "Hourly Radar")
            cad_key = top10_data.get("cadence", "hourly")
            top10_tid = resolve_tid(
                "suo_top10_hourly" if cad_key == "hourly" else "suo_top10_recaps",
                "suo_top10",
            )
            embed = create_steam_top10_radar_embed(top10_data)
            embed.set_image(url="attachment://steam_top10_radar.png")
            safe_webhook_send(
                webhook,
                embed,
                username=f"Steam Top 10 ({cadence_name})",
                file_path=top10_data["poster_path"],
                file_name="steam_top10_radar.png",
                thread_id=top10_tid,
            )
            logger.info(f"Posted SUO Top 10 ({cadence_name})!")

    logger.info("Single-run execution finished successfully!")


if __name__ == "__main__":
    main()
