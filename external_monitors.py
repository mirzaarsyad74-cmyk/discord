import os
import re
import json
import time
import logging
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
import warnings

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None

import proxy_manager

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
logger = logging.getLogger("external_monitors")

KL_TZ = timezone(timedelta(hours=8))  # Kuala Lumpur / Malaysia Time (UTC+08:00)

STEAMRIP_BASE_URL = "https://steamrip.com/"
STEAMRIP_UPDATED_URL = "https://steamrip.com/updated-games/"
SUO_BASE_URL = "https://steamunlockonennabe.click/"
SUO_API_URL = "https://steamunlockonennabe.duckdns.org/api/onennabe"
SUO_DIRECT_IP_URL = "https://34.158.47.50/api/onennabe"
FITGIRL_FEED_URL = "https://fitgirl-repacks.site/feed/"
DODI_FEED_URL = "https://dodi-repacks.site/feed/"
CRACKWATCH_RSS_URL = "https://www.reddit.com/r/CrackWatch/new/.rss"
ONLINEFIX_RSS_URL = "https://online-fix.me/rss.xml"
ONLINEFIX_TG_URL = "https://t.me/s/onlinefix"
WEMOD_LATEST_URL = "https://www.wemod.com/cheats?sort=latest"
WEMOD_FEED_URL = WEMOD_LATEST_URL
FLING_BASE_URL = "https://flingtrainer.com/"
FLING_FEED_URL = "https://flingtrainer.com/feed/"

# Brand Colors (Distinct spectrum - zero similar colors)
COLOR_STEAMRIP = 0x8B5CF6    # Vivid Royal Violet / Purple
COLOR_SUO = 0xF59E0B         # Cyber Amber Gold / Key Yellow
COLOR_FITGIRL = 0xFF1493     # Neon Magenta / Deep Pink
COLOR_DODI = 0x10B981        # Emerald / Forest Green
COLOR_CRACKWATCH = 0xFF5722  # Reddit Vibrant Flame Orange
COLOR_STEAM_DEAL = 0xE11D48  # Steam Sale Crimson / Discount Red
COLOR_ONLINEFIX = 0x00E5FF   # Neon Electric Aqua / Cyan
COLOR_WEMOD = 0x6366F1       # Electric Iris / Wand Indigo
COLOR_FLING = 0x0284C7       # FLiNG Steel Cobalt Blue
COLOR_STEAM_FREE = 0x9333EA  # Aesthetic Purple / Steam Free Violet
COLOR_DENUVO_REMOVED = 0x10B981  # Emerald Green (Clean / Denuvo Removed)
COLOR_DENUVO_ADDED = 0xEF4444    # Danger Crimson (Denuvo Added)
COLOR_STEAM_PATCH = 0x38BDF8     # Steam Engine Sky Blue
COLOR_FREE_WEEKEND = 0x06B6D4    # Electric Cyan
COLOR_STEAM_NEW_LAUNCH = 0x0284C7 # Steam Launch Valve Cyan / Blue
COLOR_STEAM_NEW_DLC = 0xD946EF   # Steam DLC Electric Fuchsia / Magenta

STEAMRIP_ICON = "https://steamrip.com/wp-content/uploads/2021/06/cropped-favicon1-192x192.png"
SUO_ICON = "https://raw.githubusercontent.com/mirzaarsyad74-cmyk/discord/main/assets/icons/suo_icon.png"
FITGIRL_ICON = "https://fitgirl-repacks.site/wp-content/uploads/2016/08/cropped-icon-192x192.jpg"
DODI_ICON = "https://dodi-repacks.site/wp-content/uploads/2019/02/cropped-ICON-192x192.png"
REDDIT_ICON = "https://www.redditstatic.com/desktop2x/img/favicon/android-icon-192x192.png"
STEAM_DEAL_ICON = "https://raw.githubusercontent.com/mirzaarsyad74-cmyk/discord/main/assets/icons/steam_deals_icon.png"
STEAM_FREE_GAMES_ICON = "https://raw.githubusercontent.com/mirzaarsyad74-cmyk/discord/main/assets/icons/steam_free_games_icon.png"
DENUVO_ICON = "https://raw.githubusercontent.com/mirzaarsyad74-cmyk/discord/main/assets/icons/denuvo_icon.png"
STEAM_PATCH_ICON = "https://raw.githubusercontent.com/mirzaarsyad74-cmyk/discord/main/assets/icons/steam_patch_icon.png"
STEAM_FREE_WEEKEND_ICON = "https://raw.githubusercontent.com/mirzaarsyad74-cmyk/discord/main/assets/icons/steam_free_weekend_icon.png"
STEAM_NEW_LAUNCH_ICON = "https://raw.githubusercontent.com/mirzaarsyad74-cmyk/discord/main/assets/icons/steam_launch_icon.png"
STEAM_NEW_DLC_ICON = "https://raw.githubusercontent.com/mirzaarsyad74-cmyk/discord/main/assets/icons/steam_dlc_icon.png"
ONLINEFIX_ICON = "https://online-fix.me/apple-touch-icon.png"
WEMOD_ICON = "https://www.wemod.com/static/images/device-icons/favicon-192-ce0bc030f3.png"
FLING_ICON = "https://flingtrainer.com/wp-content/uploads/2019/05/cropped-free-icon-bw_icon-template-psd-3-3-200x200.png"

SUO_GENRE_MAP = {
    0: "Unknown Genre",
    1: "Action",
    2: "Strategy",
    3: "RPG",
    4: "Casual",
    5: "Strategy",
    9: "Racing",
    10: "MMO",
    11: "FPS",
    12: "Puzzle",
    18: "Sports",
    23: "Indie",
    25: "Adventure",
    28: "Simulation",
    29: "Massively Multiplayer",
    33: "Indie",
    34: "Indie",
    37: "Free To Play",
    50: "Indie",
    51: "Animation & Modeling",
    52: "Music",
    53: "Software & Tools",
    54: "Education",
    55: "Software & Tools",
    70: "Early Access",
    71: "Sexual Content",
    72: "Sexual Content",
    73: "Adventure",
    74: "Gore"
}

REDDIT_HEADERS = {
    "User-Agent": "Discordbot/2.0; (+https://discordapp.com)",
    "Accept": "application/rss+xml, application/atom+xml, application/xml;q=0.9, */*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9"
}
STANDARD_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}


def get_configured_reddit_proxy() -> Optional[str]:
    """Gets user-configured proxy from environment or config.json."""
    custom_proxy, _ = proxy_manager._load_runtime_proxy_settings()
    return custom_proxy


def fetch_reddit_json(path_or_url: str = "/r/CrackWatch/new.json?limit=25", timeout: int = 6) -> Optional[Dict[str, Any]]:
    """
    Fetches Reddit JSON with unified curl_cffi + auto-proxy failover.
    Prevents HTTP 429 and cloud datacenter IP blocks on services like Koyeb.
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; Discordbot/2.0; +https://discordapp.com)",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
    }

    sub_path = path_or_url if path_or_url.startswith("/") else ("/" + path_or_url.split("reddit.com/")[-1].lstrip("/"))

    for domain in ("https://old.reddit.com", "https://www.reddit.com"):
        data = proxy_manager.fetch_json(f"{domain}{sub_path}", headers=headers, timeout=timeout, allow_proxy=True)
        if isinstance(data, dict) and "data" in data:
            return data

    return None


def fetch_reddit_feed(url: str) -> Optional[str]:
    """
    Fetches Reddit RSS/Atom feed with auto-proxy failover and TLS impersonation.
    """
    target_url = url.replace("https://www.reddit.com", "https://old.reddit.com")
    return proxy_manager.fetch_text(
        target_url,
        headers=REDDIT_HEADERS,
        timeout=8,
        require_valid=lambda t: "<entry>" in t or "<item>" in t,
        allow_proxy=True,
        silent_fail=True,
    )


def fetch_web_content(url: str, headers: dict = None, timeout: int = 8, silent_fail: bool = False) -> Optional[str]:
    """Fetches web content using curl_cffi, requests, and unified auto-proxy failover."""
    req_headers = headers or STANDARD_HEADERS
    return proxy_manager.fetch_text(
        url,
        headers=req_headers,
        timeout=timeout,
        allow_proxy=True,
        silent_fail=silent_fail,
    )



def parse_pubdate_to_kl(date_str: str) -> str:
    """Converts RSS pubDate or ISO date to Kuala Lumpur Time (GMT+8) with original time."""
    if not date_str:
        return f"`{datetime.now(KL_TZ).strftime('%a, %b %d, %Y %I:%M %p GMT+8')}`"
    
    # Try RFC 822 format (standard RSS: Sun, 18 Oct 2026 04:39:01 +0000)
    for fmt in (
        "%a, %d %b %Y %H:%M:%S %z",
        "%a, %d %b %Y %H:%M:%S GMT",
        "%a, %d %b %Y %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S"
    ):
        try:
            dt = datetime.strptime(date_str.strip(), fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            dt_kl = dt.astimezone(KL_TZ)
            kl_str = dt_kl.strftime("%a, %b %d, %Y %I:%M %p GMT+8")
            orig_time = dt.strftime("%I:%M %p").lstrip("0")
            orig_tz = dt.strftime("UTC%z")
            if len(orig_tz) == 8:
                orig_tz = f"{orig_tz[:6]}:{orig_tz[6:]}"
            return f"`{kl_str}`\n*(Original: {orig_time} {orig_tz})*"
        except Exception:
            continue

    # Try ISO
    try:
        dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        dt_kl = dt.astimezone(KL_TZ)
        kl_str = dt_kl.strftime("%a, %b %d, %Y %I:%M %p GMT+8")
        orig_time = dt.strftime("%I:%M %p").lstrip("0")
        orig_tz = dt.strftime("UTC%z")
        if len(orig_tz) == 8:
            orig_tz = f"{orig_tz[:6]}:{orig_tz[6:]}"
        return f"`{kl_str}`\n*(Original: {orig_time} {orig_tz})*"
    except Exception:
        pass

    return f"`{date_str} GMT+8`"


def update_seen_list(existing: List[Any], new_items: List[Any], max_len: int = 800) -> List[str]:
    """
    Maintains seen IDs in strictly chronological (FIFO) order.
    Preserves existing order, appends new items, and safely trims
    from the beginning so recently seen items are NEVER evicted.
    """
    seen_dict = {str(x): None for x in (existing or []) if x}
    for item in new_items:
        if item:
            seen_dict[str(item)] = None
    return list(seen_dict.keys())[-max_len:]


def check_fitgirl_feed(state: dict) -> List[Dict[str, Any]]:
    """Fetches new releases from FitGirl Repacks official feed."""
    fg_state = state.setdefault("fitgirl", {})
    seen_links = set(str(x) for x in fg_state.get("seen_links", []))

    try:
        content = fetch_web_content(FITGIRL_FEED_URL, timeout=6)
        if not content:
            return []

        soup = BeautifulSoup(content, "html.parser")
        items = soup.find_all("item")
        if not items:
            return []

        # First run initialization
        if not seen_links:
            logger.info("Initializing FitGirl tracker with current items...")
            init_links = []
            for it in items:
                link_tag = it.find("link")
                link = link_tag.next_sibling.strip() if (link_tag and link_tag.next_sibling) else ""
                if not link and link_tag:
                    link = link_tag.get_text(strip=True)
                if link:
                    init_links.append(link)
            fg_state["seen_links"] = update_seen_list([], init_links, max_len=500)
            return []

        new_releases = []
        newly_seen = []
        for it in items:
            title_tag = it.find("title")
            title = title_tag.get_text(strip=True) if title_tag else ""
            link_tag = it.find("link")
            link = link_tag.next_sibling.strip() if (link_tag and link_tag.next_sibling) else ""
            if not link and link_tag:
                link = link_tag.get_text(strip=True)

            if not link or link in seen_links:
                continue

            # Skip general administrative / upcoming summary posts
            if title.lower() in ("upcoming repacks", "donation instructions", "troubleshooting"):
                seen_links.add(link)
                newly_seen.append(link)
                continue

            pubdate_tag = it.find("pubdate")
            pubdate = pubdate_tag.get_text(strip=True) if pubdate_tag else ""
            kl_time = parse_pubdate_to_kl(pubdate)

            new_releases.append({
                "source": "FitGirl",
                "title": title,
                "link": link,
                "time_kl": kl_time
            })
            seen_links.add(link)
            newly_seen.append(link)

        if newly_seen:
            fg_state["seen_links"] = update_seen_list(fg_state.get("seen_links", []), newly_seen, max_len=500)
        return list(reversed(new_releases))
    except Exception as e:
        logger.error(f"Error checking FitGirl feed: {e}")
        return []


def check_dodi_feed(state: dict) -> List[Dict[str, Any]]:
    """Fetches new releases from DODI Repacks official feed."""
    dodi_state = state.setdefault("dodi", {})
    seen_links = set(str(x) for x in dodi_state.get("seen_links", []))

    try:
        content = fetch_web_content(DODI_FEED_URL, timeout=15)
        if not content:
            return []

        soup = BeautifulSoup(content, "html.parser")
        items = soup.find_all("item")
        if not items:
            return []

        # First run initialization
        if not seen_links:
            logger.info("Initializing DODI tracker with current items...")
            init_links = []
            for it in items:
                link_tag = it.find("link")
                link = link_tag.next_sibling.strip() if (link_tag and link_tag.next_sibling) else ""
                if not link and link_tag:
                    link = link_tag.get_text(strip=True)
                if link:
                    init_links.append(link)
            dodi_state["seen_links"] = update_seen_list([], init_links, max_len=500)
            return []

        new_releases = []
        newly_seen = []
        for it in items:
            title_tag = it.find("title")
            title = title_tag.get_text(strip=True) if title_tag else ""
            link_tag = it.find("link")
            link = link_tag.next_sibling.strip() if (link_tag and link_tag.next_sibling) else ""
            if not link and link_tag:
                link = link_tag.get_text(strip=True)

            if not link or link in seen_links:
                continue

            # Strip leading numbers like '2358- ' from title
            clean_title = re.sub(r'^\d+\s*[-–]\s*', '', title)

            pubdate_tag = it.find("pubdate")
            pubdate = pubdate_tag.get_text(strip=True) if pubdate_tag else ""
            kl_time = parse_pubdate_to_kl(pubdate)

            new_releases.append({
                "source": "DODI",
                "title": clean_title,
                "link": link,
                "time_kl": kl_time
            })
            seen_links.add(link)
            newly_seen.append(link)

        if newly_seen:
            dodi_state["seen_links"] = update_seen_list(dodi_state.get("seen_links", []), newly_seen, max_len=500)
        return list(reversed(new_releases))
    except Exception as e:
        logger.error(f"Error checking DODI feed: {e}")
        return []


def check_crackwatch_reddit(state: dict) -> List[Dict[str, Any]]:
    """Fetches new releases and scene crack announcements from r/CrackWatch with auto-proxy protection."""
    cw_state = state.setdefault("crackwatch", {})
    seen_ids = set(str(x) for x in cw_state.get("seen_ids", []))

    # Rate-limit shield: throttle requests on shared container IPs to at most once every 90s
    now_ts = int(time.time())
    last_check = int(cw_state.get("last_check_ts", 0))
    if seen_ids and (now_ts - last_check < 90):
        return []

    try:
        import html
        cw_state["last_check_ts"] = now_ts
        data = fetch_reddit_json("/r/CrackWatch/new.json?limit=25")

        GROUPS_PATTERN = (
            r'\b(?:rune|tenoke|flt|fairlight|skidrow|codex|razor1911|empress|caviator|plaza|cpy|'
            r'reloaded|voices38|v0ices38|artifact|kaos|xatab|chotya|tinyrepack|tinyiso|deviance|'
            r'steampunks|fitgirl|dodi|elamigos|goldberg)\b'
        )
        KEYWORDS_PATTERN = r'\b(?:repack|crack(?:ed|fix)?|bypass|hypervisor|denuvo|unprotected|proper)\b'
        SCENE_TAG_PATTERN = r'\b[A-Za-z0-9._]+-(?:[A-Za-z0-9_]{2,})\b'
        EXCLUDE_PATTERNS = [
            r'(?i)\bquestion\s+thread\b',
            r'(?i)\blooking\s+for\s+testers\b',
            r'(?i)\b(?:discussion|rumor|humor|meme|suggestion)\b'
        ]

        new_items = []
        newly_seen = []

        # PRIMARY PARSER: JSON
        if data and isinstance(data, dict) and "data" in data and "children" in data["data"]:
            entries = data["data"]["children"]
            if not seen_ids:
                logger.info("Initializing r/CrackWatch tracker with current entries...")
                init_ids = [c.get("data", {}).get("name", "").strip() for c in entries if c.get("data", {}).get("name")]
                cw_state["seen_ids"] = update_seen_list([], init_ids, max_len=500)
                return []

            for c in entries:
                p = c.get("data", {})
                entry_id = p.get("name", "").strip()
                if not entry_id or entry_id in seen_ids:
                    continue

                title = html.unescape(p.get("title", "").strip())
                permalink = p.get("permalink", "")
                link = f"https://www.reddit.com{permalink}" if permalink.startswith("/") else p.get("url", "")
                author = p.get("author", "CrackWatch")
                created_utc = p.get("created_utc", 0)
                selftext = p.get("selftext", "")

                nfo_m = re.search(r'https?://[^\s\)\'\"\[\]]+\.(?:png|jpg|jpeg|webp)|https?://(?:i\.)?ibb\.co/[^\s\)\'\"\[\]]+', selftext, re.I)
                nfo_url = nfo_m.group(0) if nfo_m else None

                steam_m = re.search(r'https?://store\.steampowered\.com/app/\d+[^/\s\)\'\"\[\]]*', selftext)
                steam_url = steam_m.group(0) if steam_m else None

                size_m = re.search(r'Release Size:\s*([0-9.]+\s*[MGT]B)', selftext, re.I)
                release_size = size_m.group(1) if size_m else None

                t_lower = title.lower()
                clean_author = re.sub(r'^/?u/', '', author.strip().lower())

                if clean_author == "automoderator" or any(re.search(pat, t_lower) for pat in EXCLUDE_PATTERNS):
                    seen_ids.add(entry_id)
                    newly_seen.append(entry_id)
                    continue

                is_voices38 = clean_author in ("voices38", "v0ices38") or any(v in t_lower for v in ["voices38", "v0ices38"])
                is_valid_release = any([
                    is_voices38,
                    bool(nfo_url),
                    re.search(GROUPS_PATTERN, t_lower),
                    re.search(KEYWORDS_PATTERN, t_lower),
                    re.search(SCENE_TAG_PATTERN, title),
                    "daily releases" in t_lower,
                    title.startswith(("[Release]", "[Repack]", "[Crack]", "[Bypass]", "[NFO]", "[Update]"))
                ])

                if not is_valid_release:
                    seen_ids.add(entry_id)
                    newly_seen.append(entry_id)
                    continue

                if created_utc:
                    try:
                        now_utc = datetime.now(timezone.utc).timestamp()
                        if (now_utc - created_utc) > 48 * 3600:
                            seen_ids.add(entry_id)
                            newly_seen.append(entry_id)
                            continue
                    except Exception:
                        pass

                kl_dt = datetime.fromtimestamp(created_utc, timezone.utc).astimezone(KL_TZ) if created_utc else datetime.now(KL_TZ)
                kl_time = f"`{kl_dt.strftime('%a, %b %d, %Y %I:%M %p GMT+8')}`"

                new_items.append({
                    "source": "Reddit r/CrackWatch",
                    "title": title,
                    "link": link,
                    "author": author,
                    "time_kl": kl_time,
                    "nfo_url": nfo_url,
                    "steam_url": steam_url,
                    "size": release_size
                })
                seen_ids.add(entry_id)
                newly_seen.append(entry_id)

        # SECONDARY FALLBACK PARSER: RSS XML
        else:
            feed_xml = fetch_reddit_feed("https://old.reddit.com/r/CrackWatch/new.rss")
            if not feed_xml:
                return []
            entries = re.findall(r'<entry>(.*?)</entry>', feed_xml, re.DOTALL)
            if not entries:
                return []

            if not seen_ids:
                logger.info("Initializing r/CrackWatch tracker with current entries...")
                init_ids = []
                for e in entries:
                    id_m = re.search(r'<id>(.*?)</id>', e)
                    if id_m:
                        init_ids.append(id_m.group(1).strip())
                cw_state["seen_ids"] = update_seen_list([], init_ids, max_len=500)
                return []

            for e in entries:
                id_m = re.search(r'<id>(.*?)</id>', e)
                entry_id = id_m.group(1).strip() if id_m else ""
                if not entry_id or entry_id in seen_ids:
                    continue

                title_m = re.search(r'<title>(.*?)</title>', e)
                title = html.unescape(title_m.group(1).strip()) if title_m else ""

                link_m = re.search(r'<link\s+href="([^"]+)"', e)
                link = link_m.group(1).strip() if link_m else ""

                upd_m = re.search(r'<updated>(.*?)</updated>', e)
                updated = upd_m.group(1).strip() if upd_m else ""

                author_m = re.search(r'<author>\s*<name>(.*?)</name>', e)
                author = author_m.group(1).strip() if author_m else "CrackWatch"

                content_m = re.search(r'<content[^>]*>(.*?)</content>', e, re.DOTALL)
                content_raw = html.unescape(content_m.group(1)) if content_m else ""

                nfo_m = re.search(r'href=[\'"](https?://[^\'"]+\.(?:png|jpg|jpeg|webp)|https?://(?:i\.)?ibb\.co/[^\'"]+)[\'"][^>]*>NFO', content_raw, re.I)
                nfo_url = nfo_m.group(1) if nfo_m else None

                steam_m = re.search(r'href=[\'"](https?://store\.steampowered\.com/app/\d+[^/\'"]*)', content_raw)
                steam_url = steam_m.group(1) if steam_m else None

                size_m = re.search(r'Release Size:\s*([0-9.]+\s*[MGT]B)', content_raw, re.I)
                release_size = size_m.group(1) if size_m else None

                t_lower = title.lower()
                clean_author = re.sub(r'^/?u/', '', author.strip().lower())

                if clean_author == "automoderator" or any(re.search(pat, t_lower) for pat in EXCLUDE_PATTERNS):
                    seen_ids.add(entry_id)
                    newly_seen.append(entry_id)
                    continue

                is_voices38 = clean_author in ("voices38", "v0ices38") or any(v in t_lower for v in ["voices38", "v0ices38"])
                is_valid_release = any([
                    is_voices38,
                    bool(nfo_url),
                    re.search(GROUPS_PATTERN, t_lower),
                    re.search(KEYWORDS_PATTERN, t_lower),
                    re.search(SCENE_TAG_PATTERN, title),
                    "daily releases" in t_lower,
                    title.startswith(("[Release]", "[Repack]", "[Crack]", "[Bypass]", "[NFO]", "[Update]"))
                ])

                if not is_valid_release:
                    seen_ids.add(entry_id)
                    newly_seen.append(entry_id)
                    continue

                if updated:
                    try:
                        dt = datetime.fromisoformat(updated.replace("Z", "+00:00"))
                        now = datetime.now(timezone.utc)
                        if (now - dt).total_seconds() > 48 * 3600:
                            seen_ids.add(entry_id)
                            newly_seen.append(entry_id)
                            continue
                    except Exception:
                        pass

                kl_time = parse_pubdate_to_kl(updated)
                new_items.append({
                    "source": "Reddit r/CrackWatch",
                    "title": title,
                    "link": link,
                    "author": author,
                    "time_kl": kl_time,
                    "nfo_url": nfo_url,
                    "steam_url": steam_url,
                    "size": release_size
                })
                seen_ids.add(entry_id)
                newly_seen.append(entry_id)

        if newly_seen:
            cw_state["seen_ids"] = update_seen_list(cw_state.get("seen_ids", []), newly_seen, max_len=500)
        return list(reversed(new_items))

        if newly_seen:
            cw_state["seen_ids"] = update_seen_list(cw_state.get("seen_ids", []), newly_seen, max_len=500)
        return list(reversed(new_items))
    except Exception as e:
        logger.error(f"Error checking r/CrackWatch: {e}")
        return []


def create_fitgirl_embed(item: Dict[str, Any]):
    """Builds a Discord Embed for a new FitGirl Repack with signature Magenta color."""
    import discord
    title = item["title"]
    clean_title = re.sub(r'(?i)\s*\[?fitgirl\s*repack\]?', '', title).strip()

    embed = discord.Embed(
        title=f"🎀 [FitGirl Repack] {clean_title}",
        url=item["link"],
        color=COLOR_FITGIRL
    )
    embed.set_thumbnail(url=FITGIRL_ICON)
    embed.add_field(name="📦 Full Repack Title", value=f"`{title}`", inline=False)
    embed.add_field(name="👑 Repacker", value="**FitGirl**", inline=True)
    embed.add_field(name="🏷️ Category", value="**Game Repack**", inline=True)
    embed.add_field(name="🕒 Release Time (GMT+8)", value=item["time_kl"], inline=True)
    embed.add_field(
        name="🌐 Official Download Page",
        value=f"👉 **[Open FitGirl-Repacks Post]({item['link']})**",
        inline=False
    )
    embed.set_footer(text="FitGirl Repacks Monitor • GMT+8")
    return embed


def create_dodi_embed(item: Dict[str, Any]):
    """Builds a Discord Embed for a new DODI Repack with signature Emerald Green color."""
    import discord
    title = item["title"]
    clean_title = re.sub(r'(?i)\s*\[?dodi\s*repack\]?', '', title).strip()

    embed = discord.Embed(
        title=f"⚡ [DODI Repack] {clean_title}",
        url=item["link"],
        color=COLOR_DODI
    )
    embed.set_thumbnail(url=DODI_ICON)
    embed.add_field(name="📦 Full Repack Title", value=f"`{title}`", inline=False)
    embed.add_field(name="👑 Repacker", value="**DODI**", inline=True)
    embed.add_field(name="🏷️ Category", value="**Game Repack**", inline=True)
    embed.add_field(name="🕒 Release Time (GMT+8)", value=item["time_kl"], inline=True)
    embed.add_field(
        name="🌐 Official Download Page",
        value=f"👉 **[Open DODI-Repacks Post]({item['link']})**",
        inline=False
    )
    embed.set_footer(text="DODI Repacks Monitor • GMT+8")
    return embed


def create_crackwatch_embed(item: Dict[str, Any]):
    """Builds a Discord Embed for a new r/CrackWatch alert with signature Reddit Orange color."""
    import discord
    title = item["title"]
    author = str(item.get("author", "Redditor"))
    is_voices38 = any(x in title.lower() or x in author.lower() for x in ["voices38", "v0ices38"])
    embed_color = 0xFFD700 if is_voices38 else COLOR_CRACKWATCH
    prefix = "⚡ [r/CrackWatch • Voices38 Alert]" if is_voices38 else "👀 [r/CrackWatch]"

    embed = discord.Embed(
        title=f"{prefix} {title}",
        url=item["link"],
        color=embed_color
    )
    embed.set_thumbnail(url=REDDIT_ICON)
    if is_voices38:
        embed.add_field(name="⚡ Special Release Alert", value="**Voices38 Denuvo Bypass / Crack Detected!**", inline=False)
    embed.add_field(name="📢 Release Title", value=f"**{title}**", inline=False)
    embed.add_field(name="👤 Posted By", value=f"`{author}`", inline=True)
    embed.add_field(name="🕒 Posted Time (GMT+8)", value=item.get("time_kl", ""), inline=True)

    if item.get("size"):
        embed.add_field(name="📦 Release Size", value=f"`{item['size']}`", inline=True)
    if item.get("steam_url"):
        embed.add_field(name="🎮 Steam Store", value=f"👉 **[Store Page]({item['steam_url']})**", inline=True)
    if item.get("nfo_url"):
        embed.add_field(name="📜 NFO Proof", value=f"👉 **[View NFO Image]({item['nfo_url']})**", inline=True)
        if any(item["nfo_url"].lower().endswith(ext) for ext in [".png", ".jpg", ".jpeg", ".webp"]) or "ibb.co" in item["nfo_url"]:
            embed.set_image(url=item["nfo_url"])

    embed.add_field(
        name="🌐 Reddit Thread",
        value=f"👉 **[View Thread on r/CrackWatch]({item['link']})**",
        inline=False
    )
    embed.set_footer(text="Reddit r/CrackWatch Monitor • GMT+8")
    return embed


def clean_and_translate_onlinefix(title: str, category: str, desc_html: str):
    """
    Cleans and translates Online-Fix.me Russian templates into crisp English.
    """
    # Strip CDATA tags if present
    title = re.sub(r'<!\[CDATA\[(.*?)\]\]>', r'\1', title or '', flags=re.DOTALL).strip()
    category = re.sub(r'<!\[CDATA\[(.*?)\]\]>', r'\1', category or '', flags=re.DOTALL).strip()
    desc_html = re.sub(r'<!\[CDATA\[(.*?)\]\]>', r'\1', desc_html or '', flags=re.DOTALL).strip()

    # 1. Title translation & cleaning
    clean_title = re.sub(r'(?i)\s*по\s+сети\b', ' [Online / Co-op Fix]', title).strip()
    clean_title = re.sub(r'(?i)обновлено\s+до\s+версии', 'Updated to v', clean_title)
    clean_title = re.sub(r'(?i)обновлен[оа]?\b', 'Updated', clean_title)
    clean_title = re.sub(r'(?i)фикс\s+обновлен', 'Fix Updated', clean_title)

    # 2. Category translation
    cat_map = {
        'Приключения': 'Adventure', 'Экшен': 'Action', 'Гонки': 'Racing',
        'Симуляторы': 'Simulator', 'Стратегии': 'Strategy', 'Ужасы': 'Horror',
        'Выживание': 'Survival', 'Шутеры': 'Shooter', 'Ролевые': 'RPG',
        'Руководства запуска': 'Multiplayer Launch Guide'
    }
    cats = [c.strip() for c in category.split(',') if c.strip()]
    en_cats = [cat_map.get(c, c) for c in cats]
    category_str = ', '.join(en_cats) if en_cats else 'Multiplayer Game Fix'

    # 3. Platform / Network
    desc_lower = desc_html.lower()
    if 'steam' in desc_lower:
        play_via = 'Steam (Spacewar / Steamworks)'
    elif 'epic' in desc_lower:
        play_via = 'Epic Games'
    elif 'lan' in desc_lower:
        play_via = 'LAN / Emulators'
    else:
        play_via = 'Steam / Online-Fix Network'

    # 4. Modes supported
    has_coop = 'fa-check' in desc_html and ('Кооператив' in desc_html or 'Cooperative' in desc_html or 'кооп' in desc_lower)
    has_multi = 'fa-check' in desc_html and ('Мультиплеер' in desc_html or 'Multiplayer' in desc_html)

    modes = []
    if has_coop:
        modes.append('✅ Co-op Supported')
    if has_multi:
        modes.append('✅ Multiplayer PvP')
    if not modes:
        modes = ['✅ Online Co-op / Multiplayer']
    modes_str = ' • '.join(modes)

    return clean_title, category_str, play_via, modes_str


def check_onlinefix_feed(state: dict) -> List[Dict[str, Any]]:
    """
    Checks for newly published multiplayer & co-op fixes on Online-Fix.me.
    Supports official RSS feed with automatic seamless fallback to official Telegram real-time broadcast mirror (https://t.me/s/onlinefix)
    to bypass Cloudflare 403 datacenter blocking on cloud hosts like Koyeb.
    Translates Russian descriptions and tags into English.
    Uses strict FIFO ordered tracking to prevent duplicate postings.
    """
    of_state = state.setdefault("onlinefix", {})
    seen_links = set(str(x) for x in of_state.get("seen_links", []))

    def parse_rss_items(xml_text: str) -> List[Dict[str, Any]]:
        import html
        raw_blocks = re.findall(r'<item>(.*?)</item>', xml_text, re.DOTALL)
        parsed_entries = []
        for it in raw_blocks:
            l_m = re.search(r'<link>(.*?)</link>', it)
            link = l_m.group(1).strip() if l_m else ""
            if not link:
                continue

            t_m = re.search(r'<title>(.*?)</title>', it)
            raw_title = html.unescape(t_m.group(1).strip()) if t_m else "Online-Fix Game"

            c_m = re.search(r'<category>(.*?)</category>', it)
            raw_category = html.unescape(c_m.group(1).strip()) if c_m else ""

            d_m = re.search(r'<description>(.*?)</description>', it, re.DOTALL)
            raw_desc = d_m.group(1) if d_m else ""

            p_m = re.search(r'<pubdate>(.*?)</pubdate>', it, re.IGNORECASE)
            pub_date = p_m.group(1).strip() if p_m else ""

            clean_title, category_en, play_via, modes_en = clean_and_translate_onlinefix(
                raw_title, raw_category, raw_desc
            )
            time_kl = parse_pubdate_to_kl(pub_date)

            parsed_entries.append({
                "source": "Online-Fix.me",
                "title": clean_title,
                "raw_title": raw_title,
                "link": link,
                "category": category_en,
                "network": play_via,
                "modes": modes_en,
                "time_kl": time_kl
            })
        return parsed_entries

    def parse_telegram_items(html_text: str) -> List[Dict[str, Any]]:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html_text, "html.parser")
        msg_divs = soup.select(".tgme_widget_message")
        parsed_entries = []
        for div in msg_divs:
            text_el = div.select_one(".tgme_widget_message_text")
            time_el = div.select_one("time")
            link_el = div.select_one("a[href*='online-fix.me']")
            if not text_el or not link_el:
                continue

            link = link_el.get("href", "").strip()
            dt = time_el.get("datetime", "").strip() if time_el else ""
            raw_text = text_el.get_text(separator="\n", strip=True)

            first_line = raw_text.split("\n")[0].strip()
            clean_raw = re.sub(r'^(Обновлено|Новое|Добавлено)\s+руководство\s+на\s+сайте\s*-\s*', '', first_line)

            cat_m = re.search(r'/games/([^/]+)/', link)
            cat_slug = cat_m.group(1).capitalize() if cat_m else "Multiplayer"

            clean_title, category_en, play_via, modes_en = clean_and_translate_onlinefix(
                clean_raw, cat_slug, raw_text
            )
            time_kl = parse_pubdate_to_kl(dt)

            parsed_entries.append({
                "source": "Online-Fix.me",
                "title": clean_title,
                "raw_title": first_line,
                "link": link,
                "category": category_en,
                "network": play_via,
                "modes": modes_en,
                "time_kl": time_kl
            })
        return parsed_entries

    try:
        entries = []
        now_ts = int(time.time())
        cf_blocked = of_state.get("cf_blocked", False)
        cf_blocked_at = int(of_state.get("cf_blocked_at", 0))

        # Retry direct/proxy RSS every 30 minutes instead of permanent lockdown
        if not cf_blocked or (now_ts - cf_blocked_at > 1800):
            xml_text = fetch_web_content(ONLINEFIX_RSS_URL, timeout=8, silent_fail=True)
            if xml_text and "<item>" in xml_text:
                entries = parse_rss_items(xml_text)
                of_state["cf_blocked"] = False
            else:
                of_state["cf_blocked"] = True
                of_state["cf_blocked_at"] = now_ts
                logger.info("Online-Fix.me RSS blocked; using real-time Telegram mirror (https://t.me/s/onlinefix)...")

        # Fallback to official Telegram real-time broadcast mirror (unblocked globally)
        if not entries:
            tg_html = fetch_web_content(ONLINEFIX_TG_URL, timeout=10)
            if tg_html:
                entries = parse_telegram_items(tg_html)

        if not entries:
            return []

        # First run initialization: record current entries so we don't spam history
        if not seen_links:
            logger.info(f"Initializing Online-Fix.me tracker with {len(entries)} current items...")
            init_links = [e["link"] for e in entries if e.get("link")]
            of_state["seen_links"] = update_seen_list([], init_links, max_len=500)
            return []

        new_items = []
        newly_seen_links = []
        for it in entries:
            link = it.get("link")
            if not link or link in seen_links:
                continue

            new_items.append(it)
            seen_links.add(link)
            newly_seen_links.append(link)

        if newly_seen_links:
            of_state["seen_links"] = update_seen_list(of_state.get("seen_links", []), newly_seen_links, max_len=500)

        return list(reversed(new_items))

    except Exception as e:
        logger.error(f"Error checking Online-Fix feed: {e}")
        return []


def create_onlinefix_embed(item: Dict[str, Any]):
    """Builds a Discord Embed for a new Online-Fix.me release with signature Teal/Cyan color."""
    import discord
    title = item["title"]

    embed = discord.Embed(
        title=f"🎮 [Online-Fix] {title}",
        url=item["link"],
        color=COLOR_ONLINEFIX
    )
    embed.set_thumbnail(url=ONLINEFIX_ICON)
    embed.add_field(name="📦 Game Release / Fix", value=f"**{title}**", inline=False)
    embed.add_field(name="🌐 Multiplayer Network", value=f"`{item.get('network', 'Steam (Spacewar)')}`", inline=True)
    embed.add_field(name="👥 Supported Modes", value=f"`{item.get('modes', 'Co-op')}`", inline=True)
    embed.add_field(name="📂 Category", value=f"**{item.get('category', 'Multiplayer Fix')}**", inline=True)
    embed.add_field(name="🕒 Release Time (GMT+8)", value=item["time_kl"], inline=True)
    embed.add_field(
        name="🔗 Fix & Installation Guide",
        value=f"👉 **[Open Online-Fix.me Page]({item['link']})**",
        inline=False
    )
    embed.set_footer(text="Online-Fix.me Monitor • Multiplayer & Co-op Fixes • GMT+8", icon_url=ONLINEFIX_ICON)
    return embed


def fetch_wemod_trainer_detail(slug_url: str) -> dict:
    """Fetches cheats list, creator, build ID, and store/community links from individual trainer page."""
    detail = {}
    try:
        import json
        html = fetch_web_content(slug_url, timeout=6, silent_fail=True)
        if not html:
            return detail

        scripts = re.findall(r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.DOTALL)
        for scr in scripts:
            try:
                d = json.loads(scr)
                if d.get("@type") == "VideoGame":
                    detail["cheats"] = d.get("cheatCode", [])
                    creator = d.get("creator")
                    if isinstance(creator, dict):
                        detail["creator"] = creator.get("name")
                    elif isinstance(creator, str):
                        detail["creator"] = creator
                    img_url = d.get("image", "")
                    detail["screenshot"] = img_url
                    bm = re.search(r'/screenshots/trainers/\d+/[^/]+/(\d+)/', img_url)
                    if bm:
                        detail["build_id"] = bm.group(1)

                    same_as = d.get("sameAs", [])
                    if isinstance(same_as, list) and same_as:
                        detail["steam_url"] = same_as[0]
                    elif isinstance(same_as, str):
                        detail["steam_url"] = same_as
                    break
            except Exception:
                continue

        m_comm = re.search(r'href=["\'](https://community\.wemod\.com/t/[^"\']+)["\']', html)
        if m_comm:
            detail["community_url"] = m_comm.group(1)
    except Exception as ex:
        logger.debug(f"Failed to fetch trainer detail for {slug_url}: {ex}")

    return detail


def check_wemod_feed(state: dict) -> List[Dict[str, Any]]:
    """
    Checks for newly released game trainers and trainer cheat updates from WeMod / Wand.
    Monitors live catalog feed: https://www.wemod.com/cheats?sort=latest
    Extracts game title, gaming platforms (Steam, Xbox, Epic, GOG, EA, Ubisoft),
    cheat count, detailed cheats list, trainer creator, and game thumbnail image.
    Uses strict FIFO ordered tracking to prevent duplicate postings.
    """
    wemod_state = state.setdefault("wemod", {})
    known_trainers = wemod_state.setdefault("known_trainers", {})
    seen_keys = set(str(x) for x in wemod_state.get("seen_keys", []))

    try:
        html = fetch_web_content(WEMOD_LATEST_URL, timeout=12)
        if not html:
            return []

        idx_start = html.find('class="results-list"')
        if idx_start == -1:
            return []

        chunk = html[idx_start:idx_start + 350000]
        soup = BeautifulSoup(chunk, "html.parser")
        items = soup.select("a.game-result")
        if not items:
            return []

        # First-run initialization: populate initial games without sending historical notifications
        if not known_trainers and not seen_keys:
            logger.info(f"Initializing WeMod/Wand trainer tracker with {len(items[:30])} current games...")
            init_keys = []
            for a in items[:30]:
                href = a.get("href", "").strip()
                if not href.startswith("/cheats/"):
                    continue
                cheats_el = a.select_one(".col.cheats .desktop") or a.select_one(".col.cheats")
                cheats_cnt_str = cheats_el.get_text(strip=True) if cheats_el else "0"
                cheats_cnt = int(re.sub(r'\D', '', cheats_cnt_str) or 0)
                upd_el = a.select_one(".col.updated")
                upd_str = upd_el.get_text(strip=True) if upd_el else ""

                known_trainers[href] = {
                    "cheats_count": cheats_cnt,
                    "updated_text": upd_str,
                    "init_seen": True
                }
                init_keys.append(f"{href}:{cheats_cnt}")
            wemod_state["seen_keys"] = update_seen_list([], init_keys, max_len=600)
            return []

        new_items = []
        newly_seen_keys = []

        for a in items[:25]:
            href = a.get("href", "").strip()
            if not href.startswith("/cheats/"):
                continue

            name_el = a.select_one(".col.name div")
            name = name_el.get_text(strip=True) if name_el else a.get("aria-label", "")

            img = a.select_one(".col.thumbnail img")
            thumb = img.get("src") if img else None

            cheats_el = a.select_one(".col.cheats .desktop") or a.select_one(".col.cheats")
            cheats_cnt_str = cheats_el.get_text(strip=True) if cheats_el else "0"
            cheats_cnt = int(re.sub(r'\D', '', cheats_cnt_str) or 0)

            platforms = [p.get_text(strip=True) for p in a.select(".col.platforms .platform span") if p.get_text(strip=True)]
            if not platforms:
                platforms = [p.get("alt") for p in a.select(".col.platforms .platform img") if p.get("alt")]
            platform_str = ", ".join(platforms) if platforms else "PC"

            upd_el = a.select_one(".col.updated")
            updated_str = upd_el.get_text(strip=True) if upd_el else ""

            full_url = f"https://www.wemod.com{href}"

            is_new_game = href not in known_trainers
            known_info = known_trainers.get(href, {})
            old_cheats_cnt = known_info.get("cheats_count", 0)
            old_build_id = known_info.get("build_id")

            # Determine if this game has a fresh update
            is_recent = any(w in updated_str.lower() for w in ["minute", "hour", "just now", "today"])
            cheats_changed = (cheats_cnt != old_cheats_cnt) and (old_cheats_cnt > 0)

            action_type = None
            detail = {}

            if is_new_game:
                action_type = "✨ New Trainer Release"
                detail = fetch_wemod_trainer_detail(full_url)
            elif cheats_changed or (is_recent and not known_info.get("init_seen")):
                detail = fetch_wemod_trainer_detail(full_url)
                curr_build = detail.get("build_id")
                event_key = f"{href}:{cheats_cnt}:{curr_build or updated_str}"
                if event_key not in seen_keys and curr_build != old_build_id:
                    action_type = "🔄 Trainer Updated"
                    newly_seen_keys.append(event_key)
                    seen_keys.add(event_key)

            if not action_type:
                continue

            # Update known trainer info in state
            known_trainers[href] = {
                "name": name,
                "cheats_count": cheats_cnt,
                "build_id": detail.get("build_id") or old_build_id,
                "updated_text": updated_str,
                "last_notified": datetime.now(timezone.utc).isoformat()
            }
            item_key = f"{href}:{cheats_cnt}:{detail.get('build_id') or ''}"
            seen_keys.add(item_key)
            newly_seen_keys.append(item_key)

            now_kl = datetime.now(timezone.utc).astimezone(KL_TZ)
            kl_str = now_kl.strftime("%a, %b %d, %Y %I:%M %p GMT+8")
            rel_note = f"*(Updated: {updated_str})*" if updated_str else ""
            time_kl_str = f"`{kl_str}`\n{rel_note}".strip()

            new_items.append({
                "source": "WeMod / Wand",
                "game_name": name,
                "platform": platform_str,
                "action_type": action_type,
                "wemod_url": full_url,
                "thumbnail": thumb,
                "cheats_count": cheats_cnt,
                "updated_text": updated_str,
                "creator": detail.get("creator"),
                "cheats": detail.get("cheats", []),
                "steam_url": detail.get("steam_url"),
                "community_url": detail.get("community_url"),
                "time_kl": time_kl_str
            })

        if newly_seen_keys:
            wemod_state["seen_keys"] = update_seen_list(wemod_state.get("seen_keys", []), newly_seen_keys, max_len=600)

        # Prune known_trainers if it exceeds 800 entries
        if len(known_trainers) > 800:
            keys_to_remove = list(known_trainers.keys())[:-500]
            for k in keys_to_remove:
                del known_trainers[k]

        return list(reversed(new_items))

    except Exception as e:
        logger.error(f"Error checking WeMod feed: {e}")
        return []


def create_wemod_embed(item: Dict[str, Any]):
    """Builds a Discord Embed for a new WeMod trainer release or update with signature Wand Indigo/Electric Iris color."""
    import discord
    game_name = item.get("game_name") or item.get("name", "Unknown Game")
    platform = item.get("platform") or item.get("platforms", "PC")
    action_type = item.get("action_type", "✨ New Trainer Release")
    is_release = "Release" in action_type

    plat_lower = platform.lower()
    badges = []
    if re.search(r'\bsteam\b', plat_lower):
        badges.append("🪟 Steam")
    if re.search(r'\b(?:xbox|uwp|microsoft)\b', plat_lower):
        badges.append("🎮 Xbox")
    if re.search(r'\bepic\b', plat_lower):
        badges.append("⚡ Epic Games")
    if re.search(r'\bgog\b', plat_lower):
        badges.append("🔮 GOG")
    if re.search(r'\b(?:ea|origin)\b', plat_lower):
        badges.append("🟠 EA app")
    if re.search(r'\bubisoft\b', plat_lower):
        badges.append("🌀 Ubisoft")
    if not badges:
        badges.append(f"💻 {platform}")
    plat_str = " • ".join(badges)

    title_prefix = "✨ [WeMod Trainer Release]" if is_release else "🔄 [WeMod Trainer Updated]"
    embed_title = f"{title_prefix} {game_name}"

    wemod_url = item.get("wemod_url") or item.get("url") or item.get("topic_url", "https://www.wemod.com")
    community_url = item.get("community_url") or item.get("topic_url")
    steam_url = item.get("steam_url")

    embed = discord.Embed(
        title=embed_title,
        url=wemod_url,
        color=COLOR_WEMOD
    )

    if item.get("thumbnail"):
        embed.set_thumbnail(url=item["thumbnail"])
    else:
        embed.set_thumbnail(url=WEMOD_ICON)

    embed.add_field(name="🎮 Game Title", value=f"**[{game_name}]({wemod_url})**", inline=False)
    embed.add_field(name="💻 Platform", value=plat_str, inline=True)
    embed.add_field(name="🏷️ Event Type", value=f"**{action_type}**", inline=True)

    time_val = item.get("time_kl")
    if not time_val:
        now_kl = datetime.now(timezone.utc).astimezone(KL_TZ)
        kl_str = now_kl.strftime("%a, %b %d, %Y %I:%M %p GMT+8")
        rel_note = f"*(Updated: {item.get('updated_text', 'recently')})*"
        time_val = f"`{kl_str}`\n{rel_note}"
    embed.add_field(name="🕒 Time (GMT+8)", value=time_val, inline=True)

    if item.get("creator"):
        embed.add_field(name="👤 Trainer Creator", value=f"`{item['creator']}`", inline=True)

    cheats_cnt = item.get("cheats_count", 0)
    opts_str = f"**{cheats_cnt} Cheats**" if cheats_cnt > 0 else "Available"
    embed.add_field(name="🔢 Total Cheats", value=opts_str, inline=True)

    links = [f"👉 **[Launch / Get Cheats on WeMod]({wemod_url})**"]
    if community_url:
        links.append(f"💬 **[Discussion & Community]({community_url})**")
    if steam_url:
        links.append(f"🛒 **[Steam Store]({steam_url})**")
    embed.add_field(
        name="🔗 Links",
        value=" • ".join(links),
        inline=False
    )

    embed.set_footer(text="WeMod / Wand Monitor • Game Trainers & Cheats • GMT+8", icon_url=WEMOD_ICON)
    return embed



def check_fling_feed(state: dict) -> List[Dict[str, Any]]:
    """
    Checks for newly released game trainers and trainer cheat updates from FLiNG Trainer.
    Monitors live homepage (https://flingtrainer.com/) with fallback to RSS feed.
    Extracts game title, trainer title, options count, game version, updated date,
    cheat options list, and high-resolution trainer screenshot image.
    Uses strict FIFO ordered tracking to prevent duplicate postings.
    """
    fling_state = state.setdefault("flingtrainer", {})
    known_trainers = fling_state.setdefault("known_trainers", {})
    seen_keys = set(str(x) for x in fling_state.get("seen_keys", []))

    items: List[Dict[str, Any]] = []

    # 1. Scrape FLiNG homepage (via curl_cffi + auto-proxy failover)
    try:
        html_text = fetch_web_content(FLING_BASE_URL, timeout=12, silent_fail=True)
        if html_text:
            soup = BeautifulSoup(html_text, "html.parser")
            articles = soup.find_all("article")
            for art in articles:
                title_el = art.find(["h1", "h2", "h3"], class_="post-title")
                a_tag = title_el.find("a") if title_el else None
                if not a_tag or not a_tag.get("href"):
                    continue
                url = a_tag["href"].split("?")[0].strip()
                title = a_tag.get_text(strip=True)

                thumb_el = art.find("div", class_="post-details-thumb")
                img_tag = thumb_el.find("img") if thumb_el else None
                img_url = img_tag.get("src") if img_tag else None

                day = art.find("div", class_="post-details-day")
                month = art.find("div", class_="post-details-month")
                year = art.find("div", class_="post-details-year")
                d_str = f"{day.get_text(strip=True)} {month.get_text(strip=True)} {year.get_text(strip=True)}" if (day and month and year) else ""

                entry_el = art.find("div", class_="entry")
                entry_text = entry_el.get_text(" ", strip=True) if entry_el else ""

                options_m = re.search(r'(\d+)\s+Options', entry_text, re.I)
                options_cnt = int(options_m.group(1)) if options_m else 0

                ver_m = re.search(r'Game Version:\s*([^·\n<]+)', entry_text, re.I)
                game_ver = ver_m.group(1).strip() if ver_m else "v1.0+"
                game_ver = re.sub(r'(?i)\s*continue reading.*$', '', game_ver).strip()

                upd_m = re.search(r'Last Updated:\s*([0-9\.\-]+)', entry_text, re.I)
                last_upd = upd_m.group(1).strip() if upd_m else ""

                game_name = re.sub(r'\s+Trainer.*$', '', title, flags=re.I).strip()
                if not game_name:
                    game_name = title or "Unknown Game"

                items.append({
                    "link": url,
                    "title": title,
                    "game_name": game_name,
                    "options_count": options_cnt,
                    "game_version": game_ver,
                    "last_updated": last_upd,
                    "date_str": d_str,
                    "thumbnail": img_url,
                    "image": img_url
                })
    except Exception as e:
        logger.debug(f"FLiNG homepage scrape failed: {e}")

    # 2. Fallback to RSS feed if homepage returned nothing
    if not items:
        try:
            content = fetch_web_content(FLING_FEED_URL, timeout=12)
            if content:
                soup = BeautifulSoup(content, "html.parser")
                for it in soup.find_all("item")[:20]:
                    link = ""
                    link_tag = it.find("link")
                    if link_tag is not None:
                        link = link_tag.text if hasattr(link_tag, "text") and link_tag.text else link_tag.get_text(strip=True)
                    clean_link = link.split("?")[0].strip() if link else ""
                    if not clean_link:
                        continue
                    title_tag = it.find("title")
                    title = title_tag.text if hasattr(title_tag, "text") and title_tag.text else title_tag.get_text(strip=True)
                    cats = [c.get_text(strip=True) for c in it.find_all("category")]
                    game_cats = [c for c in cats if c.lower() != "trainer"]
                    game_name = game_cats[0] if game_cats else re.sub(r'\s+Trainer.*$', '', title, flags=re.I).strip()

                    content_encoded = it.find("content:encoded").get_text() if it.find("content:encoded") else ""
                    desc_text = it.find("description").get_text() if it.find("description") else ""
                    meta_text = content_encoded or desc_text

                    options_m = re.search(r'(\d+)\s+Options', meta_text, re.I)
                    options_cnt = int(options_m.group(1)) if options_m else 0

                    version_m = re.search(r'Game Version:\s*([^·\n<]+)', meta_text, re.I)
                    game_ver = version_m.group(1).strip() if version_m else "v1.0+"

                    updated_m = re.search(r'Last Updated:\s*([0-9\.\-]+)', meta_text, re.I)
                    last_upd = updated_m.group(1).strip() if updated_m else ""

                    img_m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', content_encoded)
                    img_url = img_m.group(1) if img_m else None

                    items.append({
                        "link": clean_link,
                        "title": title,
                        "game_name": game_name,
                        "options_count": options_cnt,
                        "game_version": game_ver,
                        "last_updated": last_upd,
                        "date_str": "",
                        "thumbnail": img_url,
                        "image": img_url
                    })
        except Exception as e:
            logger.error(f"FLiNG feed fallback failed: {e}")

    if not items:
        return []

    # First-run initialization: populate initial games without sending historical notifications
    if not known_trainers and not seen_keys:
        logger.info(f"Initializing FLiNG Trainer tracker with {len(items[:30])} current games...")
        init_keys = []
        for it in items[:30]:
            clean_link = it["link"]
            options_cnt = it["options_count"]
            game_ver = it["game_version"]
            last_upd = it["last_updated"]
            event_key = f"{clean_link}:{options_cnt}:{game_ver}:{last_upd}"
            known_trainers[clean_link] = {
                "options_count": options_cnt,
                "game_version": game_ver,
                "last_updated": last_upd,
                "init_seen": True
            }
            init_keys.append(event_key)
        fling_state["seen_keys"] = update_seen_list([], init_keys, max_len=600)
        return []

    new_items = []
    newly_seen_keys = []

    for it in items[:25]:
        clean_link = it["link"]
        title = it["title"]
        game_name = it["game_name"]
        options_cnt = it["options_count"]
        game_ver = it["game_version"]
        last_upd = it["last_updated"]
        event_key = f"{clean_link}:{options_cnt}:{game_ver}:{last_upd}"

        is_new_game = clean_link not in known_trainers
        known_info = known_trainers.get(clean_link, {})
        old_options_cnt = known_info.get("options_count", 0)
        old_last_upd = known_info.get("last_updated", "")
        old_ver = known_info.get("game_version", "")

        action_type = None
        if is_new_game and event_key not in seen_keys:
            action_type = "✨ New Trainer Release"
        elif event_key not in seen_keys and (options_cnt != old_options_cnt or last_upd != old_last_upd or game_ver != old_ver):
            action_type = "🔄 Trainer Updated"

        if not action_type:
            continue

        known_trainers[clean_link] = {
            "game_name": game_name,
            "options_count": options_cnt,
            "game_version": game_ver,
            "last_updated": last_upd,
            "last_notified": datetime.now(timezone.utc).isoformat()
        }
        seen_keys.add(event_key)
        newly_seen_keys.append(event_key)

        now_kl = datetime.now(timezone.utc).astimezone(KL_TZ)
        kl_time = now_kl.strftime("%a, %b %d, %Y %I:%M %p GMT+8")
        if it.get("date_str"):
            kl_time = f"{it['date_str']}\n*(Detected: {kl_time})*"
        if last_upd:
            kl_time = f"{kl_time}\n*(Updated: {last_upd})*"

        new_items.append({
            "source": "FLiNG Trainer",
            "game_name": game_name,
            "title": title or f"{game_name} Trainer",
            "link": clean_link,
            "action_type": action_type,
            "options_count": options_cnt,
            "game_version": game_ver,
            "last_updated": last_upd,
            "thumbnail": it.get("thumbnail") or FLING_ICON,
            "image": it.get("image"),
            "time_kl": kl_time
        })

    if newly_seen_keys:
        fling_state["seen_keys"] = update_seen_list(fling_state.get("seen_keys", []), newly_seen_keys, max_len=600)

    # Prune known_trainers if it exceeds 800 entries
    if len(known_trainers) > 800:
        keys_to_remove = list(known_trainers.keys())[:-500]
        for k in keys_to_remove:
            del known_trainers[k]

    return list(reversed(new_items))


def create_fling_embed(item: Dict[str, Any]):
    """Builds a Discord Embed for a new FLiNG Trainer release or update with signature FLiNG Steel Cobalt Blue and official icon."""
    import discord
    game_name = item.get("game_name") or "Unknown Game"
    action_type = item.get("action_type", "✨ New Trainer Release")
    is_release = "Release" in action_type
    fling_url = item.get("link") or FLING_BASE_URL

    title_prefix = "✨ [FLiNG Trainer Release]" if is_release else "🔄 [FLiNG Trainer Updated]"
    embed_title = f"{title_prefix} {game_name}"
    if len(embed_title) > 250:
        embed_title = embed_title[:247] + "..."

    embed = discord.Embed(
        title=embed_title,
        url=fling_url,
        color=COLOR_FLING
    )

    # Official FLiNG icon for author and thumbnail
    embed.set_author(name="FLiNG Trainer Monitor", url=FLING_BASE_URL, icon_url=FLING_ICON)
    embed.set_thumbnail(url=FLING_ICON)

    # Trainer cheats screenshot / image
    if item.get("image"):
        embed.set_image(url=item["image"])

    embed.add_field(name="🎮 Game Title", value=f"**[{game_name}]({fling_url})**", inline=False)
    embed.add_field(name="🏷️ Event Type", value=f"**{action_type}**", inline=True)

    opts_cnt = item.get("options_count", 0)
    opts_str = f"**{opts_cnt} Options**" if opts_cnt > 0 else "Available"
    embed.add_field(name="🔢 Total Cheats", value=opts_str, inline=True)

    ver = item.get("game_version") or "v1.0+"
    embed.add_field(name="📦 Game Version", value=f"`{ver}`", inline=True)

    time_val = item.get("time_kl")
    if not time_val:
        now_kl = datetime.now(timezone.utc).astimezone(KL_TZ)
        kl_str = now_kl.strftime("%a, %b %d, %Y %I:%M %p GMT+8")
        last_upd = item.get("last_updated")
        rel_note = f"\n*(Updated: {last_upd})*" if last_upd else ""
        time_val = f"`{kl_str}`{rel_note}"
    embed.add_field(name="🕒 Time (GMT+8)", value=time_val, inline=True)
    embed.add_field(name="👤 Trainer Creator", value="`FLiNG`", inline=True)

    links = [
        f"👉 **[Download Trainer on FLiNG Trainer]({fling_url})**",
        f"🌐 **[FLiNG Homepage]({FLING_BASE_URL})**"
    ]
    embed.add_field(
        name="🔗 Links",
        value=" • ".join(links),
        inline=False
    )

    embed.set_footer(text="FLiNG Trainer Monitor • PC Game Cheats & Trainers • GMT+8", icon_url=FLING_ICON)
    return embed



def check_steamrip_updates(state: dict) -> List[Dict[str, Any]]:
    """
    Fetches newly added game releases and recently updated games from https://steamrip.com/.
    Bypasses Cloudflare protection using curl_cffi browser impersonation.
    Deduplicates across Home Page and Updated Games page so no release is double-posted.
    """
    sr_state = state.setdefault("steamrip", {})
    seen_ids = set(str(x) for x in sr_state.get("seen_ids", []))
    seen_slugs = set(str(x) for x in sr_state.get("seen_slugs", []))
    raw_items: List[Dict[str, Any]] = []

    get_html = fetch_web_content

    # 1. Fetch Updated Games Page first (has more specific patch/build information)
    upd_html = get_html(STEAMRIP_UPDATED_URL)
    if upd_html:
        try:
            soup2 = BeautifulSoup(upd_html, "html.parser")
            current_date = ""
            container = soup2.select_one(".entry-content > div") or soup2.select_one(".entry-content")
            if container:
                for child in container.children:
                    if not child.name:
                        continue
                    if "updated-list-date" in child.get("class", []):
                        current_date = child.get_text(strip=True)
                    elif "updated-list" in child.get("class", []):
                        for li in child.find_all("li"):
                            a = li.find("a")
                            if not a:
                                continue
                            href = a.get("href", "")
                            if not href:
                                continue
                            full_url = urljoin(STEAMRIP_BASE_URL, href)
                            slug = full_url.rstrip("/").split("/")[-1]
                            title_el = a.select_one(".updated-card-title")
                            raw_title = title_el.get_text(strip=True) if title_el else a.get_text(strip=True)
                            clean_title = re.sub(r'(?i)\s*free\s+download\b', '', raw_title).strip()
                            build_el = a.select_one(".updated-list-build")
                            build = build_el.get_text(strip=True) if build_el else ""

                            item_id = f"upd_{slug}_{build}" if build else f"upd_{slug}"
                            raw_items.append({
                                "id": item_id,
                                "slug": slug,
                                "title": clean_title,
                                "raw_title": raw_title,
                                "url": full_url,
                                "version": build,
                                "meta": f"Updated: {current_date}" if current_date else "Game Update",
                                "category": "Game Update",
                                "thumbnail": None,
                                "poster": None,
                                "type": "Game Update",
                                "time_kl": parse_pubdate_to_kl(current_date) if current_date else parse_pubdate_to_kl("")
                            })
        except Exception as e:
            logger.error(f"Error parsing SteamRIP updated games: {e}")

    # 2. Fetch Home Page (New Game Releases)
    home_html = get_html(STEAMRIP_BASE_URL)
    if home_html:
        try:
            soup = BeautifulSoup(home_html, "html.parser")
            cards = soup.select(".post-item")
            for c in cards:
                post_id = None
                for cls in c.get("class", []):
                    if cls.startswith("post-") and cls != "post-item":
                        post_id = cls.replace("post-", "")
                        break

                link_el = c.select_one("a.post-thumb") or c.select_one("h2.post-title a")
                href = link_el.get("href") if link_el else ""
                if not href:
                    continue
                full_url = urljoin(STEAMRIP_BASE_URL, href)
                slug = full_url.rstrip("/").split("/")[-1]

                title_el = c.select_one(".post-title a") or c.select_one(".the-post-title")
                raw_title = title_el.get_text(strip=True) if title_el else ""
                clean_title = re.sub(r'(?i)\s*free\s+download\b', '', raw_title).strip()

                cat_el = c.select_one(".post-cat")
                category = cat_el.get_text(strip=True) if cat_el else "Game"

                tag_el = c.select_one(".tagmetafield")
                version = tag_el.get_text(strip=True) if tag_el else ""

                meta_el = c.select_one(".game-meta-line")
                meta_text = meta_el.get_text(strip=True) if meta_el else ""

                img_el = c.select_one("img.thumbnail-image")
                img_src = ""
                if img_el:
                    img_src = img_el.get("data-src") or img_el.get("src")
                    if img_src and img_src.startswith("data:"):
                        noscript = c.select_one("noscript img")
                        if noscript and noscript.get("src"):
                            img_src = noscript.get("src")
                    if img_src and not img_src.startswith("data:"):
                        img_src = urljoin(STEAMRIP_BASE_URL, img_src)

                item_id = f"post_{post_id}" if post_id else f"url_{slug}"
                poster_src = (
                    img_src.replace("_thumbnail_", "_featured_").replace("_thumbnail.", "_featured.")
                    if img_src else None
                )
                raw_items.append({
                    "id": item_id,
                    "slug": slug,
                    "title": clean_title,
                    "raw_title": raw_title,
                    "url": full_url,
                    "version": version,
                    "meta": meta_text,
                    "category": category,
                    "thumbnail": img_src or None,
                    "poster": poster_src,
                    "type": "New Release",
                    "time_kl": parse_pubdate_to_kl("")
                })
        except Exception as e:
            logger.error(f"Error parsing SteamRIP home page: {e}")

    if not raw_items:
        return []

    # First run initialization: record current items to state so we don't spam history
    if not seen_ids and not seen_slugs:
        logger.info(f"Initializing SteamRIP tracker with {len(raw_items)} current items...")
        init_ids = [it["id"] for it in raw_items]
        init_slugs = [it["slug"] for it in raw_items if it.get("slug")]
        sr_state["seen_ids"] = update_seen_list([], init_ids, max_len=600)
        sr_state["seen_slugs"] = update_seen_list([], init_slugs, max_len=600)
        return []

    def fetch_steamrip_poster(game_url: str) -> Optional[str]:
        page_html = get_html(game_url)
        if page_html:
            try:
                page_soup = BeautifulSoup(page_html, "html.parser")
                og_img = page_soup.find("meta", property="og:image")
                if og_img and og_img.get("content"):
                    return og_img.get("content")
                feat = page_soup.select_one(".featured-image img, .single-post-thumb img, .entry-content img")
                if feat:
                    src = feat.get("src") or feat.get("data-src")
                    if src and not src.startswith("data:"):
                        return urljoin(STEAMRIP_BASE_URL, src)
            except Exception as ex:
                logger.debug(f"Could not extract poster from {game_url}: {ex}")
        return None

    # Deduplicate items in current batch (e.g. if a game is both in Updated and Home)
    deduped_items: List[Dict[str, Any]] = []
    seen_in_batch = set()
    for it in raw_items:
        slug = it.get("slug", "")
        ver = it.get("version", "").strip()
        sig = f"{slug}:{ver}" if ver else slug
        if sig in seen_in_batch or slug in seen_in_batch:
            continue
        seen_in_batch.add(sig)
        if it.get("type") == "Game Update":
            seen_in_batch.add(slug)
        deduped_items.append(it)

    new_releases: List[Dict[str, Any]] = []
    newly_seen_ids = []
    newly_seen_slugs = []

    for it in deduped_items:
        slug = it.get("slug", "")
        ver = it.get("version", "").strip()
        sig = f"{slug}:{ver}" if ver else slug
        item_id = it["id"]

        # Check if already seen by ID or slug signature
        if item_id in seen_ids or sig in seen_slugs:
            continue

        if not it.get("poster"):
            it["poster"] = fetch_steamrip_poster(it["url"])

        new_releases.append(it)
        seen_ids.add(item_id)
        seen_slugs.add(sig)
        newly_seen_ids.append(item_id)
        newly_seen_slugs.append(sig)

    if newly_seen_ids:
        sr_state["seen_ids"] = update_seen_list(sr_state.get("seen_ids", []), newly_seen_ids, max_len=600)
        sr_state["seen_slugs"] = update_seen_list(sr_state.get("seen_slugs", []), newly_seen_slugs, max_len=600)

    return list(reversed(new_releases))


def create_steamrip_embed(item: Dict[str, Any]):
    """Builds a Discord Embed for a new SteamRIP game release or update with signature Royal Indigo color and full game poster banner."""
    import discord
    title = item["title"]
    is_update = item.get("type") == "Game Update"
    prefix = "🔄 [SteamRIP Update]" if is_update else "👑 [SteamRIP Release]"

    embed = discord.Embed(
        title=f"{prefix} {title}",
        url=item["url"],
        color=COLOR_STEAMRIP
    )
    # SteamRIP brand icon in top-right thumbnail
    embed.set_thumbnail(url=STEAMRIP_ICON)

    # Full-width high-resolution game poster banner
    poster_url = item.get("poster") or item.get("thumbnail")
    if poster_url:
        embed.set_image(url=poster_url)

    embed.add_field(name="🎮 Game Title", value=f"**{title}**", inline=False)
    if item.get("version"):
        embed.add_field(name="🏷️ Version / Build", value=f"`{item['version']}`", inline=True)
    if item.get("meta"):
        embed.add_field(name="📊 Release Info", value=f"`{item['meta']}`", inline=True)
    embed.add_field(name="📂 Category", value=f"**{item.get('category', 'Pre-installed Game')}**", inline=True)
    embed.add_field(name="🕒 Release Time (GMT+8)", value=item.get("time_kl", parse_pubdate_to_kl("")), inline=False)
    embed.add_field(
        name="🌐 Official SteamRIP Download",
        value=f"👉 **[Open SteamRIP Game Page]({item['url']})**",
        inline=False
    )
    embed.set_footer(text="SteamRIP Monitor • Pre-installed Steam Games • GMT+8", icon_url=STEAMRIP_ICON)
    return embed


def fetch_suo_catalog(limit: int = 150, timeout: int = 4) -> List[Dict[str, Any]]:
    """
    Fetches the newest games from SUO Wannabe using streaming chunk reading
    via proxy_manager (negative-caches blocked direct routes and rotates auto-proxies).
    """
    endpoints = [
        (SUO_API_URL, {"User-Agent": STANDARD_HEADERS["User-Agent"], "Accept": "application/json"}, True),
        (SUO_DIRECT_IP_URL, {"Host": "steamunlockonennabe.duckdns.org", "User-Agent": STANDARD_HEADERS["User-Agent"], "Accept": "application/json"}, False),
    ]
    data = proxy_manager.fetch_stream_json_array(endpoints, limit=limit, timeout=timeout, allow_proxy=True)
    if not data:
        logger.debug("SUO Wannabe endpoints unreachable")
    return data


def check_suo_updates(state: dict) -> List[Dict[str, Any]]:
    """
    Checks for newly published games on SteamUnlock Wannabe (https://steamunlockonennabe.click/).
    Uses streaming chunk extraction to get the latest additions in fractions of a second.
    Uses strict FIFO ordered tracking to prevent duplicate postings.
    """
    suo_state = state.setdefault("suo", {})
    seen_appids = set(str(x) for x in suo_state.get("seen_appids", []))

    req_limit = 250 if not seen_appids else 80
    data = fetch_suo_catalog(limit=req_limit, timeout=4)
    if not data:
        return []

    # First run initialization: record top catalog items to prevent spam
    if not seen_appids:
        logger.info(f"Initializing SUO Wannabe tracker with {len(data)} current catalog items...")
        init_appids = []
        for g in data:
            appid = str(g.get("appid") or "").strip()
            if appid:
                init_appids.append(appid)
        suo_state["seen_appids"] = update_seen_list([], init_appids, max_len=1500)
        return []

    new_items: List[Dict[str, Any]] = []
    newly_seen_appids = []
    # Inspect top 60 items for new additions
    for g in data[:60]:
        appid = str(g.get("appid") or "").strip()
        if not appid or appid in seen_appids:
            continue

        name = g.get("name") or f"AppID {appid}"
        size_gb = g.get("size_gb") or "N/A"
        added_on = g.get("added_on") or ""
        genre_id = int(g.get("primary_genre") or 0)
        genre_name = SUO_GENRE_MAP.get(genre_id, "Game")
        online_supp = g.get("online_supported") or "No"
        bypass_supp = g.get("bypass_supported") or "No"
        steam_store_url = f"https://store.steampowered.com/app/{appid}/"

        # Fetch real header (horizontal 460x215) and release date from Steam API
        header_url = None
        game_release_kl = "Unknown"
        try:
            api_resp = requests.get(
                f"https://store.steampowered.com/api/appdetails?appids={appid}&filters=basic,release_date",
                timeout=6
            )
            if api_resp.status_code == 200:
                app_data = api_resp.json().get(appid, {}).get("data", {})
                header_url = app_data.get("header_image")
                raw_rel = (app_data.get("release_date") or {}).get("date", "").strip()
                if raw_rel:
                    parsed_rel = None
                    for fmt in ("%d %b, %Y", "%b %d, %Y", "%d %b %Y", "%b %Y"):
                        try:
                            dt = datetime.strptime(raw_rel, fmt).replace(tzinfo=timezone.utc).astimezone(KL_TZ)
                            parsed_rel = dt.strftime("%a, %b %d, %Y (GMT+8)") if "%d" in fmt else dt.strftime("%b %Y (GMT+8)")
                            break
                        except Exception:
                            continue
                    game_release_kl = parsed_rel or f"{raw_rel} (GMT+8)"
        except Exception:
            pass

        # Format added time to GMT+8 (single line, no Original UTC line)
        time_kl = parse_pubdate_to_kl(added_on).splitlines()[0]

        new_items.append({
            "source": "SUO Wannabe",
            "appid": appid,
            "title": name,
            "url": SUO_BASE_URL,
            "steam_url": steam_store_url,
            "poster": header_url,
            "header": header_url,
            "size_gb": size_gb,
            "genre": genre_name,
            "online_supported": online_supp,
            "bypass_supported": bypass_supp,
            "game_release_kl": game_release_kl,
            "time_kl": time_kl
        })
        seen_appids.add(appid)
        newly_seen_appids.append(appid)

    if newly_seen_appids:
        suo_state["seen_appids"] = update_seen_list(suo_state.get("seen_appids", []), newly_seen_appids, max_len=1500)

    return list(reversed(new_items))


def _suo_flag_bitmask(g: Dict[str, Any]) -> int:
    """Encodes SUO Online (1), Bypass (2), and HV/Hypervisor (4) flags into a compact bitmask."""
    def _is_yes(val: Any) -> bool:
        if isinstance(val, bool):
            return val
        return str(val or "").strip().lower() in ("yes", "true", "1")

    mask = 0
    if _is_yes(g.get("online_supported")):
        mask |= 1
    if _is_yes(g.get("bypass_supported")):
        mask |= 2
    if _is_yes(g.get("hv_supported") or g.get("hypervisor_supported") or g.get("hv")):
        mask |= 4
    return mask


def check_suo_status_upgrades(state: dict, newly_added_appids: Optional[set] = None) -> List[Dict[str, Any]]:
    """
    Detects existing SUO catalog games that newly upgrade to Online, Bypass, or HV support (No -> Yes).
    Stores a compact {appid: bitmask} map in state['suo_status_flags'] to keep MongoDB state lightweight.
    """
    flags_map = state.setdefault("suo_status_flags", {})
    data = fetch_suo_catalog(limit=35000, timeout=15)
    if not data:
        return []

    # First-run baseline seeding: record all current flags silently without spamming Discord
    if not flags_map:
        for g in data:
            appid = str(g.get("appid") or "").strip()
            if appid:
                flags_map[appid] = _suo_flag_bitmask(g)
        logger.info(f"Initialized SUO status upgrade tracker with {len(flags_map)} catalog games.")
        return []

    skip_ids = newly_added_appids or set()
    upgrades: List[Dict[str, Any]] = []

    for g in data:
        appid = str(g.get("appid") or "").strip()
        if not appid:
            continue
        new_mask = _suo_flag_bitmask(g)
        prev_mask = flags_map.get(appid)
        flags_map[appid] = new_mask

        if prev_mask is None or appid in skip_ids:
            continue

        gained = new_mask & ~int(prev_mask)
        if not gained:
            continue

        gained_labels = []
        if gained & 1:
            gained_labels.append("🌐 Online: No → Yes")
        if gained & 2:
            gained_labels.append("⚡ Bypass: No → Yes")
        if gained & 4:
            gained_labels.append("🛡️ HV / Hypervisor: No → Yes")

        name = g.get("name") or f"AppID {appid}"
        size_gb = g.get("size_gb") or "N/A"
        genre_id = int(g.get("primary_genre") or 0)
        genre_name = SUO_GENRE_MAP.get(genre_id, "Game")
        steam_store_url = f"https://store.steampowered.com/app/{appid}/"

        header_url = None
        game_release_kl = "Unknown"
        try:
            api_resp = requests.get(
                f"https://store.steampowered.com/api/appdetails?appids={appid}&filters=basic,release_date",
                timeout=6,
            )
            if api_resp.status_code == 200:
                app_data = api_resp.json().get(appid, {}).get("data", {})
                header_url = app_data.get("header_image")
                raw_rel = (app_data.get("release_date") or {}).get("date", "").strip()
                if raw_rel:
                    for fmt in ("%d %b, %Y", "%b %d, %Y", "%d %b %Y", "%b %Y"):
                        try:
                            dt = datetime.strptime(raw_rel, fmt).replace(tzinfo=timezone.utc).astimezone(KL_TZ)
                            game_release_kl = dt.strftime("%a, %b %d, %Y (GMT+8)") if "%d" in fmt else dt.strftime("%b %Y (GMT+8)")
                            break
                        except Exception:
                            continue
                    else:
                        game_release_kl = f"{raw_rel} (GMT+8)"
        except Exception:
            pass

        upgrades.append({
            "source": "SUO Wannabe",
            "appid": appid,
            "title": name,
            "url": SUO_BASE_URL,
            "steam_url": steam_store_url,
            "header": header_url,
            "size_gb": size_gb,
            "genre": genre_name,
            "online_supported": "Yes" if (new_mask & 1) else "No",
            "bypass_supported": "Yes" if (new_mask & 2) else "No",
            "hv_supported": "Yes" if (new_mask & 4) else "No",
            "gained_labels": gained_labels,
            "game_release_kl": game_release_kl,
            "time_kl": parse_pubdate_to_kl("").splitlines()[0],
        })

    return upgrades


def create_suo_upgrade_embed(item: Dict[str, Any]):
    """Builds a Discord Embed for an existing SUO game gaining Online, Bypass, or HV support."""
    import discord
    name = item["title"]
    appid = item["appid"]
    steam_url = item.get("steam_url") or f"https://store.steampowered.com/app/{appid}/"
    gained_text = "\n".join(item.get("gained_labels") or [])

    description = (
        f"**Upgraded:**\n{gained_text}\n\n"
        f"**Game Title:** [{name}]({steam_url})\n"
        f"**Appid:** `{appid}`\n"
        f"**Download size:** `{item.get('size_gb', 'N/A')}`\n"
        f"**Genre:** **{item.get('genre', 'Game')}**\n"
        f"**Online:** {item.get('online_supported', 'No')} | **Bypass:** {item.get('bypass_supported', 'No')} | **HV:** {item.get('hv_supported', 'No')}\n"
        f"**Game Release:** {item.get('game_release_kl', 'Unknown')}\n"
        f"**Time updated:** {item.get('time_kl', parse_pubdate_to_kl('').splitlines()[0])}"
    )

    embed = discord.Embed(
        title=f"⚡ [SUO Status Upgrade] {name}",
        url=steam_url,
        description=description,
        color=COLOR_SUO,
    )
    if item.get("header"):
        embed.set_image(url=item["header"])
    embed.add_field(
        name="🔗 Links",
        value=f"🛒 **[Steam Store Page]({steam_url})** • 👉 **[SUO Wannabe Catalog]({item['url']})**",
        inline=False,
    )
    embed.set_footer(text="SteamUnlock Wannabe Monitor • Status Upgrade • GMT+8", icon_url=SUO_ICON)
    return embed


def format_suo_caption(item: Dict[str, Any]) -> str:
    """Formats a plain-text Discord caption (no embed card) for SUO Wannabe releases."""
    name = item["title"]
    appid = item["appid"]
    steam_url = item.get("steam_url") or f"https://store.steampowered.com/app/{appid}/"
    suo_url = item.get("url") or SUO_BASE_URL
    online_val = item.get("online_supported", "No")
    bypass_val = item.get("bypass_supported", "No")
    game_rel = item.get("game_release_kl", "Unknown")
    time_added = item.get("time_kl", parse_pubdate_to_kl(""))

    return (
        f"🔓 **[SUO Wannabe] {name}**\n"
        f"**Game Title:** {name}\n"
        f"**Appid:** `{appid}`\n"
        f"**Download size:** `{item.get('size_gb', 'N/A')}`\n"
        f"**Genre:** {item.get('genre', 'Game')}\n"
        f"**Online:** {online_val} | **Bypass:** {bypass_val}\n"
        f"**Game Release:** {game_rel}\n"
        f"**Time added:** {time_added}\n"
        f"🔗 Steam: <{steam_url}> • SUO: <{suo_url}>"
    )


def fetch_suo_poster_file(item: Dict[str, Any]):
    """Downloads the SUO game poster image into a discord.File for image+caption posting."""
    import io
    import discord
    poster_url = item.get("poster") or item.get("header")
    if not poster_url:
        return None
    try:
        res = requests.get(poster_url, timeout=8)
        if res.status_code == 200 and res.content:
            return discord.File(io.BytesIO(res.content), filename=f"{item['appid']}_poster.jpg")
    except Exception:
        pass
    return None


def create_suo_embed(item: Dict[str, Any]):
    """Builds a Discord Embed for a new SteamUnlock Wannabe game release with vertical game poster."""
    import discord
    name = item["title"]
    appid = item["appid"]
    steam_url = item.get("steam_url") or f"https://store.steampowered.com/app/{appid}/"

    online_val = item.get("online_supported", "No")
    bypass_val = item.get("bypass_supported", "No")
    game_rel = item.get("game_release_kl", "Unknown")
    time_added = item.get("time_kl", parse_pubdate_to_kl(""))

    description = (
        f"**Game Title:** [{name}]({steam_url})\n"
        f"**Appid:** `{appid}`\n"
        f"**Download size:** `{item.get('size_gb', 'N/A')}`\n"
        f"**Genre:** **{item.get('genre', 'Game')}**\n"
        f"**Online:** {online_val} | **Bypass:** {bypass_val}\n"
        f"**Game Release:** {game_rel}\n"
        f"**Time added:** {time_added}"
    )

    embed = discord.Embed(
        title=f"🔓 [SUO Wannabe] {name}",
        url=steam_url,
        description=description,
        color=COLOR_SUO
    )

    poster_url = item.get("poster") or item.get("header")
    if poster_url:
        embed.set_image(url=poster_url)

    embed.add_field(
        name="🔗 Links",
        value=f"🛒 **[Steam Store Page]({steam_url})** • 👉 **[SUO Wannabe Catalog]({item['url']})**",
        inline=False
    )
    embed.set_footer(text="SteamUnlock Wannabe Monitor • Steam Akamai CDN • GMT+8", icon_url=SUO_ICON)
    return embed


def check_steam_deals(state: dict) -> List[Dict[str, Any]]:
    """
    Checks for newly featured Steam specials and discounts with pricing in MYR (RM).
    Monitors Steam's official featured categories endpoint (cc=my, l=en).
    Uses strictly ordered FIFO deduplication to prevent reposting active deals.
    """
    steam_deals_state = state.setdefault("steam_deals", {})
    seen_deal_keys = set(str(x) for x in steam_deals_state.get("seen_deal_keys", []))

    url = "https://store.steampowered.com/api/featuredcategories/?cc=my&l=en"
    headers = {
        "User-Agent": STANDARD_HEADERS["User-Agent"],
        "Accept": "application/json"
    }

    try:
        res = requests.get(url, headers=headers, timeout=12)
        if res.status_code != 200:
            logger.warning(f"Failed to fetch Steam promotions: HTTP {res.status_code}")
            return []

        data = res.json()
        specials = data.get("specials", {}).get("items", [])
        if not specials:
            return []

        # First run initialization: record current special keys so we don't spam on initial startup
        if not seen_deal_keys:
            logger.info(f"Initializing Steam Specials tracker with {len(specials)} current featured deals...")
            init_keys = []
            for item in specials:
                app_id = item.get("id")
                disc = item.get("discount_percent", 0)
                if app_id:
                    init_keys.append(f"{app_id}_{disc}")
            steam_deals_state["seen_deal_keys"] = update_seen_list([], init_keys, max_len=1000)
            return []

        new_deals = []
        newly_seen_keys = []
        for item in specials:
            app_id = item.get("id")
            name = item.get("name")
            discount_pct = item.get("discount_percent", 0)
            orig_price_raw = item.get("original_price")
            final_price_raw = item.get("final_price")
            currency = item.get("currency", "MYR")

            # Must have discount and valid id/prices
            if not app_id or not name or discount_pct <= 0:
                continue

            deal_key = f"{app_id}_{discount_pct}"
            if deal_key in seen_deal_keys:
                continue

            orig_rm = (orig_price_raw / 100.0) if orig_price_raw is not None else 0.0
            final_rm = (final_price_raw / 100.0) if final_price_raw is not None else 0.0
            savings_rm = max(0.0, orig_rm - final_rm)

            # Expiration
            exp_ts = item.get("discount_expiration")
            expiry_str = "Limited Time Deal"
            if exp_ts:
                try:
                    exp_dt = datetime.fromtimestamp(exp_ts, tz=timezone.utc).astimezone(KL_TZ)
                    expiry_str = exp_dt.strftime("%Y-%m-%d %I:%M %p GMT+8")
                except Exception:
                    pass

            now_kl = datetime.now(KL_TZ).strftime("%Y-%m-%d %I:%M %p GMT+8")

            deal_obj = {
                "id": app_id,
                "name": name,
                "discount_percent": discount_pct,
                "original_price": orig_rm,
                "final_price": final_rm,
                "savings": savings_rm,
                "currency": currency,
                "header_image": item.get("header_image") or item.get("large_capsule_image"),
                "store_url": f"https://store.steampowered.com/app/{app_id}/",
                "discount_expiration": expiry_str,
                "windows": item.get("windows_available", True),
                "mac": item.get("mac_available", False),
                "linux": item.get("linux_available", False),
                "time_kl": now_kl
            }

            new_deals.append(deal_obj)
            seen_deal_keys.add(deal_key)
            newly_seen_keys.append(deal_key)

        if newly_seen_keys:
            steam_deals_state["seen_deal_keys"] = update_seen_list(steam_deals_state.get("seen_deal_keys", []), newly_seen_keys, max_len=1000)

        return new_deals

    except Exception as e:
        logger.error(f"Error checking Steam promotions: {e}")
        return []


def create_steam_deal_embed(item: Dict[str, Any]):
    """Builds a Discord Embed for Steam game promotions formatted with Malaysian Ringgit (MYR/RM)."""
    import discord
    name = item["name"]
    app_id = item["id"]
    disc_pct = item["discount_percent"]
    orig_rm = item["original_price"]
    final_rm = item["final_price"]
    savings_rm = item["savings"]

    platforms = []
    if item.get("windows"):
        platforms.append("🪟 Windows")
    if item.get("mac"):
        platforms.append("🍎 macOS")
    if item.get("linux"):
        platforms.append("🐧 Linux / Steam Deck")
    platform_str = " • ".join(platforms) if platforms else "PC"

    # Color tiering based on discount depth: > 70% gets gold/legendary color, otherwise Steam blue
    embed_color = 0xF1C40F if disc_pct >= 70 else COLOR_STEAM_DEAL

    embed = discord.Embed(
        title=f"🔥 [Steam Deal • -{disc_pct}%] {name}",
        url=item["store_url"],
        color=embed_color
    )

    if item.get("header_image"):
        embed.set_image(url=item["header_image"])
    embed.set_thumbnail(url=STEAM_DEAL_ICON)

    embed.add_field(name="🎮 Game Title", value=f"**[{name}]({item['store_url']})**", inline=False)
    embed.add_field(name="🏷️ Discount", value=f"**🔥 -{disc_pct}% OFF**", inline=True)
    embed.add_field(name="💵 Normal Price", value=f"~~RM {orig_rm:.2f}~~", inline=True)
    embed.add_field(name="💰 Promo Price (MYR)", value=f"**`RM {final_rm:.2f}`**", inline=True)
    embed.add_field(name="💸 You Save", value=f"**RM {savings_rm:.2f}**", inline=True)
    embed.add_field(name="💻 Platforms", value=platform_str, inline=True)
    embed.add_field(name="⏳ Deal Ends", value=f"`{item['discount_expiration']}`", inline=True)

    embed.add_field(
        name="🛒 Steam Store Link",
        value=f"👉 **[Purchase {name} on Steam Store (RM {final_rm:.2f})]({item['store_url']})**",
        inline=False
    )

    embed.set_footer(text="Steam Promotion Monitor • Prices in Malaysian Ringgit (MYR/RM) • GMT+8", icon_url=STEAM_DEAL_ICON)
    return embed


def check_steam_free_games(state: dict) -> List[Dict[str, Any]]:
    """
    Monitors 100% Free Steam Games (Free to Keep Forever, Normally Paid):
    1. Direct Steam Store search specials with maxprice=free and specials=1 (100% discount promotions in MYR).
    2. Reddit r/FreeGamesOnSteam RSS feed for community-reported giveaways and free claims.
    Deduplicates strictly using seen keys stored in state['steam_free_games'].
    """
    free_state = state.setdefault("steam_free_games", {})
    seen_keys = set(str(x) for x in free_state.get("seen_keys", []))

    new_items: List[Dict[str, Any]] = []
    newly_seen_keys: List[str] = []

    # 1. Check Steam Store 100% Off Specials (Free to Keep Forever)
    steam_search_url = "https://store.steampowered.com/search/results/?query=&start=0&count=50&maxprice=free&specials=1&cc=my&l=en&infinite=1"
    headers = {
        "User-Agent": STANDARD_HEADERS["User-Agent"],
        "Accept": "application/json"
    }
    try:
        res = requests.get(steam_search_url, headers=headers, timeout=12)
        if res.status_code == 200:
            data = res.json()
            html_text = data.get("results_html", "")
            if html_text:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(html_text, "html.parser")
                rows = soup.select("a.search_result_row")

                for row in rows:
                    app_id = row.get("data-ds-appid")
                    if not app_id:
                        pkg_id = row.get("data-ds-packageid")
                        app_id = f"sub_{pkg_id}" if pkg_id else None

                    title_el = row.select_one(".title")
                    title = title_el.text.strip() if title_el else ""
                    orig_el = row.select_one(".discount_original_price")
                    orig = orig_el.text.strip() if orig_el else "Free Promotion"
                    raw_link = row.get("href", "")
                    clean_link = raw_link.split("?")[0] if raw_link else f"https://store.steampowered.com/app/{app_id}/"

                    if not app_id or not title:
                        continue

                    deal_key = f"steam_{app_id}"
                    if deal_key in seen_keys:
                        continue

                    header_img = f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg" if not str(app_id).startswith("sub_") else None
                    publisher_name = "Steam"

                    # Enrich with Steam Appdetails for publisher and high-res header
                    if not str(app_id).startswith("sub_") and str(app_id).isdigit():
                        try:
                            d_url = f"https://store.steampowered.com/api/appdetails?appids={app_id}&cc=my&l=en"
                            d_res = requests.get(d_url, headers=headers, timeout=8)
                            if d_res.status_code == 200:
                                d_json = d_res.json().get(str(app_id), {}).get("data", {})
                                if d_json.get("publishers"):
                                    publisher_name = d_json["publishers"][0]
                                if d_json.get("header_image"):
                                    header_img = d_json["header_image"]
                        except Exception:
                            pass

                    item_obj = {
                        "platform": "Steam",
                        "title": title,
                        "store_url": clean_link,
                        "original_price": orig,
                        "until_date": "Limited Time Claim",
                        "header_image": header_img,
                        "publisher": publisher_name,
                        "badge_icon": STEAM_FREE_GAMES_ICON,
                        "color": COLOR_STEAM_FREE,
                        "time_kl": datetime.now(KL_TZ).strftime("%a, %b %d, %Y %I:%M %p GMT+8")
                    }
                    new_items.append(item_obj)
                    seen_keys.add(deal_key)
                    newly_seen_keys.append(deal_key)
    except Exception as e:
        logger.error(f"Error checking Steam store 100% specials: {e}")

    # 2. Check Reddit r/FreeGamesOnSteam JSON Feed (with RSS fallback)
    try:
        import html
        r_json = fetch_reddit_json("/r/FreeGamesOnSteam/new.json?limit=25")
        if r_json and isinstance(r_json.get("data", {}).get("children"), list):
            for c in r_json["data"]["children"]:
                p = c.get("data", {})
                entry_id = p.get("name", "").strip()
                title = html.unescape(p.get("title", "").strip())
                if not entry_id or not title or "discussion thread" in title.lower():
                    continue
                content = f"{p.get('url', '')} {p.get('selftext', '')}"
                steam_links = re.findall(r'https?://store\.steampowered\.com/(?:app|sub)/(\d+)/?', content)
                app_id = steam_links[0] if steam_links else None
                dedup_key = f"steam_{app_id}" if app_id else f"reddit_{entry_id}"
                if dedup_key in seen_keys:
                    continue
                permalink = p.get("permalink", "")
                reddit_link = f"https://www.reddit.com{permalink}" if permalink.startswith("/") else p.get("url", "")
                store_url = f"https://store.steampowered.com/app/{app_id}/" if app_id else reddit_link
                header_img = f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg" if app_id else None
                new_items.append({
                    "platform": "Steam",
                    "title": title,
                    "store_url": store_url,
                    "original_price": "Free Giveaway",
                    "until_date": "Limited Time Claim",
                    "header_image": header_img,
                    "publisher": "Steam",
                    "badge_icon": STEAM_FREE_GAMES_ICON,
                    "color": COLOR_STEAM_FREE,
                    "time_kl": datetime.now(KL_TZ).strftime("%a, %b %d, %Y %I:%M %p GMT+8")
                })
                seen_keys.add(dedup_key)
                newly_seen_keys.append(dedup_key)
        else:
            feed_r = fetch_reddit_feed("https://www.reddit.com/r/FreeGamesOnSteam/new/.rss")
            if feed_r:
                entries = re.findall(r'<entry>(.*?)</entry>', feed_r, re.DOTALL)
                for e in entries:
                    id_m = re.search(r'<id>(.*?)</id>', e)
                    entry_id = id_m.group(1).strip() if id_m else ""
                    if not entry_id:
                        continue

                    title_m = re.search(r'<title>(.*?)</title>', e)
                    title = html.unescape(title_m.group(1).strip()) if title_m else ""
                    if not title or "discussion thread" in title.lower():
                        continue

                    content_m = re.search(r'<content[^>]*>(.*?)</content>', e, re.DOTALL)
                    content = html.unescape(content_m.group(1)) if content_m else ""

                    steam_links = re.findall(r'https?://store\.steampowered\.com/(?:app|sub)/(\d+)/?', content)
                    app_id = steam_links[0] if steam_links else None

                    dedup_key = f"steam_{app_id}" if app_id else f"reddit_{entry_id}"
                    if dedup_key in seen_keys:
                        continue

                    link_m = re.search(r'<link\s+href="([^"]+)"', e)
                    reddit_link = link_m.group(1).strip() if link_m else ""
                    store_url = f"https://store.steampowered.com/app/{app_id}/" if app_id else reddit_link
                    header_img = f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg" if app_id else None

                    item_obj = {
                        "platform": "Steam",
                        "title": title,
                        "store_url": store_url,
                        "original_price": "Free Giveaway",
                        "until_date": "Limited Time Claim",
                        "header_image": header_img,
                        "publisher": "Steam",
                        "badge_icon": STEAM_FREE_GAMES_ICON,
                        "color": COLOR_STEAM_FREE,
                        "time_kl": datetime.now(KL_TZ).strftime("%a, %b %d, %Y %I:%M %p GMT+8")
                    }
                    new_items.append(item_obj)
                    seen_keys.add(dedup_key)
                    newly_seen_keys.append(dedup_key)
    except Exception as e:
        logger.error(f"Error checking r/FreeGamesOnSteam: {e}")

    # First run initialization (seed seen keys so we don't spam everything on first boot)
    if "seen_keys" not in free_state and newly_seen_keys:
        logger.info(f"Initializing Steam 100% Free Games tracker with {len(newly_seen_keys)} promotions...")
        free_state["seen_keys"] = update_seen_list([], newly_seen_keys, max_len=1000)
        return []

    if newly_seen_keys:
        free_state["seen_keys"] = update_seen_list(free_state.get("seen_keys", []), newly_seen_keys, max_len=1000)

    return new_items


def create_steam_free_game_embed(item: Dict[str, Any]):
    """
    Builds a Discord Embed for 100% Free Steam Games formatted in the clean FreeStuff aesthetic:
    - Clickable game title
    - ~~Original Price (MYR)~~ Free (Free to keep forever)
    - 👉 Claim on Steam Store ↗ button link
    - 1:1 Steam Free Games badge in top right thumbnail
    - Wide banner image in main body
    - Footer with publisher copyright and GMT+8 timestamp
    """
    import discord
    title = item.get("title", "Free Steam Game")
    store_url = item.get("store_url", "https://store.steampowered.com/")
    orig = item.get("original_price", "")
    badge_icon = item.get("badge_icon", STEAM_FREE_GAMES_ICON)
    publisher = item.get("publisher", "Steam")

    if orig and orig.lower() not in ["free", "free giveaway", "free claim"]:
        price_line = f"~~{orig}~~ **Free to Keep** (100% Discount)"
    else:
        price_line = f"**100% Free to Keep Forever**"

    description = f"{price_line}\n\n👉 **[Claim on Steam Store ↗]({store_url})**"

    embed = discord.Embed(
        title=title,
        url=store_url,
        description=description,
        color=COLOR_STEAM_FREE
    )

    if item.get("header_image"):
        embed.set_image(url=item["header_image"])
    embed.set_thumbnail(url=badge_icon)
    embed.set_footer(text=f"Steam Free Games Monitor • © {publisher} • GMT+8", icon_url=badge_icon)
    return embed


# ==============================================================================
# 9. DENUVO REMOVAL & ADDITION TRACKER
# ==============================================================================

DEFAULT_DENUVO_WATCHLIST = [
    {"appid": "2358720", "name": "Black Myth: Wukong"},
    {"appid": "2161700", "name": "Persona 3 Reload"},
    {"appid": "1237320", "name": "Sonic Frontiers"},
    {"appid": "1693980", "name": "Dead Space"},
    {"appid": "2072450", "name": "Like a Dragon: Infinite Wealth"},
    {"appid": "2054970", "name": "Dragon's Dogma 2"},
    {"appid": "1774580", "name": "Star Wars Jedi: Survivor"},
    {"appid": "1888930", "name": "Suicide Squad: Kill the Justice League"},
    {"appid": "2246340", "name": "Shin Megami Tensei V: Vengeance"},
    {"appid": "2124490", "name": "Silent Hill 2 Remake"},
    {"appid": "1627720", "name": "Lies of P"}
]


def check_denuvo_status(state: dict, watchlist: Optional[List[Dict[str, str]]] = None) -> List[Dict[str, Any]]:
    """
    Tracks Denuvo Anti-Tamper removals and stealth additions across PC games:
    1. Real-time Reddit r/CrackWatch verified Denuvo removal announcements.
    2. Direct Steam Store API drm_notice monitoring against the curated Denuvo watchlist.
    """
    denuvo_state = state.setdefault("denuvo_status", {})
    known_drm = denuvo_state.setdefault("known_drm", {})
    seen_keys = set(str(k) for k in denuvo_state.get("seen_keys", []))

    new_items: List[Dict[str, Any]] = []
    newly_seen_keys: List[str] = []

    # 1. Check Reddit r/CrackWatch JSON feed for verified Denuvo Removal announcements
    try:
        import html as _html
        cw_json = fetch_reddit_json("/r/CrackWatch/new.json?limit=25")
        if cw_json and isinstance(cw_json.get("data", {}).get("children"), list):
            for c in cw_json["data"]["children"]:
                p = c.get("data", {})
                raw_title = _html.unescape(p.get("title", "").strip())
                m = re.search(r'(?i)(?:denuvo\s+(?:has\s+been\s+)?removed\s+(?:from|in)\s+|\[denuvo\s+removed\]\s*)(.+)', raw_title)
                if not m:
                    continue

                game_raw = m.group(1).strip()
                clean_name = re.sub(r'(?i)(?:steam\s+version\s+of\s+|gog\s+version\s+of\s+|pc\s+version\s+of\s+)', '', game_raw).strip()
                clean_name = re.sub(r'[\(\[].*?[\)\]]', '', clean_name).strip()

                dedup_key = f"cw_denuvo_{clean_name.lower()}"
                if dedup_key in seen_keys:
                    continue

                content_text = f"{p.get('url', '')} {p.get('selftext', '')}"
                app_m = re.search(r'store\.steampowered\.com/app/(\d+)', content_text)
                app_id = app_m.group(1) if app_m else None
                permalink = p.get("permalink", "")
                post_url = f"https://www.reddit.com{permalink}" if permalink.startswith("/") else p.get("url", "")

                header_img = f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg" if app_id else None
                store_url = f"https://store.steampowered.com/app/{app_id}/" if app_id else post_url

                new_items.append({
                    "event_type": "removed",
                    "title": clean_name,
                    "app_id": app_id,
                    "status_desc": "🔓 Denuvo Anti-Tamper Removed (Now DRM-Free)",
                    "source": "Reddit r/CrackWatch Verified Announcement",
                    "store_url": store_url,
                    "header_image": header_img,
                    "time_kl": datetime.now(KL_TZ).strftime("%a, %b %d, %Y %I:%M %p GMT+8")
                })
                seen_keys.add(dedup_key)
                newly_seen_keys.append(dedup_key)
    except Exception as e:
        logger.error(f"Error checking r/CrackWatch Denuvo removals: {e}")

    # 2. Check Steam Store API for watchlist games
    active_watchlist = watchlist if watchlist else DEFAULT_DENUVO_WATCHLIST
    is_first_init = not bool(known_drm)

    for game in active_watchlist:
        aid = str(game.get("appid", "")).strip()
        gname = game.get("name", f"App {aid}")
        if not aid:
            continue

        try:
            res = requests.get(f"https://store.steampowered.com/api/appdetails?appids={aid}&l=en", timeout=8)
            if res.status_code != 200:
                continue
            data = res.json().get(aid, {}).get("data", {})
            if not data:
                continue

            drm_notice = data.get("drm_notice", "") or ""
            has_denuvo = "denuvo" in drm_notice.lower()
            current_status = "Denuvo" if has_denuvo else "Clean"
            header_img = data.get("header_image")

            # First run: seed state
            if is_first_init or aid not in known_drm:
                known_drm[aid] = current_status
                continue

            last_status = known_drm.get(aid)
            if last_status == "Denuvo" and current_status == "Clean":
                dedup_key = f"steam_denuvo_removed_{aid}"
                if dedup_key not in seen_keys:
                    new_items.append({
                        "event_type": "removed",
                        "title": data.get("name", gname),
                        "app_id": aid,
                        "status_desc": "🔓 Denuvo Anti-Tamper Removed from Steam Executable!",
                        "source": "Steam Store Official API",
                        "store_url": f"https://store.steampowered.com/app/{aid}/",
                        "header_image": header_img,
                        "time_kl": datetime.now(KL_TZ).strftime("%a, %b %d, %Y %I:%M %p GMT+8")
                    })
                    seen_keys.add(dedup_key)
                    newly_seen_keys.append(dedup_key)
                known_drm[aid] = "Clean"

            elif last_status == "Clean" and current_status == "Denuvo":
                dedup_key = f"steam_denuvo_added_{aid}"
                if dedup_key not in seen_keys:
                    new_items.append({
                        "event_type": "added",
                        "title": data.get("name", gname),
                        "app_id": aid,
                        "status_desc": "🔒 Denuvo Anti-Tamper Added to Game Store Page!",
                        "source": "Steam Store Official API",
                        "store_url": f"https://store.steampowered.com/app/{aid}/",
                        "header_image": header_img,
                        "time_kl": datetime.now(KL_TZ).strftime("%a, %b %d, %Y %I:%M %p GMT+8")
                    })
                    seen_keys.add(dedup_key)
                    newly_seen_keys.append(dedup_key)
                known_drm[aid] = "Denuvo"

        except Exception as e:
            logger.debug(f"Error checking Steam DRM for app {aid}: {e}")

    # Seed on first boot to prevent spamming historical announcements
    if "seen_keys" not in denuvo_state and newly_seen_keys:
        logger.info(f"Initializing Denuvo Tracker with {len(newly_seen_keys)} historical items...")
        denuvo_state["seen_keys"] = update_seen_list([], newly_seen_keys, max_len=600)
        return []

    if newly_seen_keys:
        denuvo_state["seen_keys"] = update_seen_list(denuvo_state.get("seen_keys", []), newly_seen_keys, max_len=600)

    return new_items


def create_denuvo_embed(item: Dict[str, Any]):
    """Builds an alert embed when Denuvo is removed or added to a game."""
    import discord
    name = item["title"]
    store_url = item["store_url"]
    event_type = item.get("event_type", "removed")
    is_removed = event_type == "removed"

    embed = discord.Embed(
        title=f"{'🔓' if is_removed else '🔒'} [DENUVO {'REMOVED' if is_removed else 'ADDED'}] {name}",
        url=store_url,
        color=COLOR_DENUVO_REMOVED if is_removed else COLOR_DENUVO_ADDED
    )

    if item.get("header_image"):
        embed.set_image(url=item["header_image"])
    embed.set_thumbnail(url=DENUVO_ICON)

    embed.add_field(name="🎮 Game Title", value=f"**[{name}]({store_url})**", inline=False)
    embed.add_field(name="🛡️ DRM Status", value=f"**{item.get('status_desc')}**", inline=False)
    embed.add_field(name="📡 Verified Source", value=f"`{item.get('source')}`", inline=True)
    if item.get("app_id"):
        embed.add_field(name="🆔 Steam AppID", value=f"`{item['app_id']}`", inline=True)
    embed.add_field(name="⏰ Discovered", value=f"`{item.get('time_kl', 'Now')}`", inline=True)

    embed.set_footer(text="Denuvo Watch • Game DRM & Crack Status • GMT+8", icon_url=DENUVO_ICON)
    return embed


# ==============================================================================
# 10. STEAM APP DEPOTS & PATCH WATCHER
# ==============================================================================

DEFAULT_STEAM_PATCH_APPS = [
    {"appid": "2358720", "name": "Black Myth: Wukong"},
    {"appid": "1627720", "name": "Lies of P"},
    {"appid": "2161700", "name": "Persona 3 Reload"},
    {"appid": "1237320", "name": "Sonic Frontiers"},
    {"appid": "2054970", "name": "Dragon's Dogma 2"}
]


def check_steam_app_patches(state: dict, monitored_apps: Optional[List[Dict[str, str]]] = None) -> List[Dict[str, Any]]:
    """
    Monitors high-profile Steam apps for major patch notes, version updates, and depot changes
    using the official Steam Community Announcements API.
    """
    patch_state = state.setdefault("steam_app_patches", {})
    last_dates = patch_state.setdefault("last_dates", {})
    apps_to_check = monitored_apps if monitored_apps else DEFAULT_STEAM_PATCH_APPS

    new_patches: List[Dict[str, Any]] = []

    for app in apps_to_check:
        aid = str(app.get("appid", "")).strip()
        gname = app.get("name", f"App {aid}")
        if not aid:
            continue

        last_date = int(last_dates.get(aid, 0))
        url = f"https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid={aid}&count=4&feeds=steam_community_announcements"

        try:
            res = requests.get(url, timeout=8)
            if res.status_code != 200:
                continue
            data = res.json()
            items = data.get("appnews", {}).get("newsitems", [])

            if last_date == 0 and items:
                last_dates[aid] = max(int(it.get("date", 0)) for it in items)
                continue

            max_date = last_date
            for it in items:
                p_date = int(it.get("date", 0))
                if p_date > max_date:
                    max_date = p_date
                if p_date <= last_date:
                    continue

                title = it.get("title", "Game Update")
                if not re.search(r'(?i)\b(?:patch|update|hotfix|version|v\d|build|notes|maintenance|changelog)\b', title):
                    continue

                raw_contents = it.get("contents", "")
                clean_contents = re.sub(r'\[/?(?:h1|h2|h3|b|i|u|list|\*|p|img|url)[^\]]*\]', '', raw_contents)
                clean_contents = re.sub(r'\{STEAM_CLAN_IMAGE\}/[^\s)]+', '', clean_contents)
                clean_contents = re.sub(r'\s+', ' ', clean_contents).strip()
                snippet = clean_contents[:250] + "..." if len(clean_contents) > 250 else clean_contents

                dt_kl = datetime.fromtimestamp(p_date, tz=timezone.utc).astimezone(KL_TZ)
                time_kl = dt_kl.strftime("%a, %b %d, %Y %I:%M %p GMT+8")

                new_patches.append({
                    "appid": aid,
                    "game_name": gname,
                    "patch_title": title,
                    "title": f"{gname} - {title}",
                    "snippet": snippet,
                    "url": it.get("url", f"https://store.steampowered.com/news/app/{aid}"),
                    "header_image": f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{aid}/header.jpg",
                    "time_kl": time_kl
                })

            last_dates[aid] = max_date

        except Exception as e:
            logger.debug(f"Error checking Steam patches for app {aid}: {e}")

    return new_patches


def create_steam_patch_embed(item: Dict[str, Any]):
    """Builds a rich Discord Embed for Steam App Patch & Depot updates."""
    import discord
    gname = item.get("game_name", "Game")
    title = item.get("patch_title") or item.get("title", "Game Update")
    patch_url = item.get("url", "")
    aid = item.get("appid")

    embed = discord.Embed(
        title=f"⚙️ [{gname}] {title}",
        url=patch_url,
        color=COLOR_STEAM_PATCH
    )

    if item.get("header_image"):
        embed.set_image(url=item["header_image"])
    embed.set_thumbnail(url=STEAM_PATCH_ICON)

    embed.add_field(name="🎮 Game", value=f"**[{gname}](https://store.steampowered.com/app/{aid}/)**", inline=True)
    embed.add_field(name="🆔 AppID", value=f"`{aid}`", inline=True)
    embed.add_field(name="⏰ Released", value=f"`{item.get('time_kl')}`", inline=True)

    if item.get("snippet"):
        embed.add_field(name="📋 Update Summary / Notes", value=item["snippet"], inline=False)

    embed.add_field(
        name="🔗 Read Full Patch Notes",
        value=f"👉 **[Open Patch Notes on Steam]({patch_url})**",
        inline=False
    )

    embed.set_footer(text="Steam App Patch & Depot Watcher • GMT+8", icon_url=STEAM_PATCH_ICON)
    return embed


# ==============================================================================
# 11. STEAM FREE WEEKEND ALERTS
# ==============================================================================

def check_steam_free_weekends(state: dict) -> List[Dict[str, Any]]:
    """
    Monitors Steam Free Weekend promotions:
    1. Reddit r/GameDeals & r/FreeGamesOnSteam for verified Steam Free Weekend announcements.
    """
    fw_state = state.setdefault("steam_free_weekends", {})
    seen_keys = set(str(k) for k in fw_state.get("seen_keys", []))

    new_items: List[Dict[str, Any]] = []
    newly_seen_keys: List[str] = []

    try:
        import html as _html
        # r/GameDeals new.json indexes Steam Free Weekend events reliably without 403/404 search traps
        gd_json = fetch_reddit_json("/r/GameDeals/new.json?limit=25")
        if gd_json and isinstance(gd_json.get("data", {}).get("children"), list):
            for c in gd_json["data"]["children"]:
                p = c.get("data", {})
                entry_id = p.get("name", "").strip()
                raw_title = _html.unescape(p.get("title", "").strip())
                if not entry_id or "free weekend" not in raw_title.lower() or "steam" not in raw_title.lower():
                    continue

                dedup_key = f"fw_{entry_id}"
                if dedup_key in seen_keys:
                    continue

                clean_name = re.sub(r'\[.*?\]|\(.*?\)', '', raw_title)
                clean_name = re.sub(r'(?i)\bfree\s+weekend\b', '', clean_name).strip()

                content_text = f"{p.get('url', '')} {p.get('selftext', '')}"
                app_m = re.search(r'store\.steampowered\.com/app/(\d+)', content_text)
                app_id = app_m.group(1) if app_m else None

                permalink = p.get("permalink", "")
                post_url = f"https://www.reddit.com{permalink}" if permalink.startswith("/") else p.get("url", "")
                store_url = f"https://store.steampowered.com/app/{app_id}/" if app_id else post_url
                header_img = f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{app_id}/header.jpg" if app_id else None

                new_items.append({
                    "title": clean_name or raw_title,
                    "app_id": app_id,
                    "store_url": store_url,
                    "header_image": header_img,
                    "time_kl": datetime.now(KL_TZ).strftime("%a, %b %d, %Y %I:%M %p GMT+8")
                })
                seen_keys.add(dedup_key)
                newly_seen_keys.append(dedup_key)
    except Exception as e:
        logger.error(f"Error checking Steam Free Weekends: {e}")

    # Seed on first boot
    if "seen_keys" not in fw_state and newly_seen_keys:
        logger.info(f"Initializing Steam Free Weekends with {len(newly_seen_keys)} existing promotions...")
        fw_state["seen_keys"] = update_seen_list([], newly_seen_keys, max_len=600)
        return []

    if newly_seen_keys:
        fw_state["seen_keys"] = update_seen_list(fw_state.get("seen_keys", []), newly_seen_keys, max_len=600)

    return new_items


def create_steam_free_weekend_embed(item: Dict[str, Any]):
    """Builds a rich Discord Embed for Steam Free Weekend events formatted in the clean FreeStuff aesthetic."""
    import discord
    name = item["title"]
    store_url = item["store_url"]

    description = f"🆓 **Free to Play This Weekend**\n\n👉 **[Download & Play on Steam Store ↗]({store_url})**"

    embed = discord.Embed(
        title=f"🎉 [STEAM FREE WEEKEND] {name}",
        url=store_url,
        description=description,
        color=COLOR_FREE_WEEKEND
    )

    if item.get("header_image"):
        embed.set_image(url=item["header_image"])
    embed.set_thumbnail(url=STEAM_FREE_WEEKEND_ICON)

    embed.add_field(name="🎮 Game Title", value=f"**[{name}]({store_url})**", inline=False)
    embed.add_field(name="🏷️ Event", value="**🆓 Free to Play This Weekend**", inline=True)
    embed.add_field(name="💻 Platform", value="**`Steam (PC)`**", inline=True)
    embed.add_field(name="⏰ Discovered", value=f"`{item.get('time_kl', 'Now')}`", inline=True)

    embed.set_footer(text="Steam Free Weekend Monitor • Temporary Full Game Trial • GMT+8", icon_url=STEAM_FREE_WEEKEND_ICON)
    return embed


# ==============================================================================
# 12. STEAM NEW GAME & DLC LAUNCHES MONITOR
# ==============================================================================

def fetch_steam_search_releases(category_id: int = 998) -> List[Dict[str, Any]]:
    """
    Fetches and parses newly released items from the official Steam Store search.
    category_id=998: Base Games
    category_id=21:  Downloadable Content (DLC / Expansions)
    """
    url = f"https://store.steampowered.com/search/?sort_by=Released_DESC&category1={category_id}&cc=my&l=en"
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        }
        r = requests.get(url, headers=headers, timeout=12)
        if r.status_code != 200:
            return []

        soup = BeautifulSoup(r.text, "html.parser")
        rows = soup.find_all("a", class_=lambda c: c and "search_result_row" in c)
        results = []

        for row in rows[:35]:
            appid = row.get("data-ds-appid")
            if not appid or not appid.isdigit():
                continue

            title_el = row.find(class_="title")
            title = title_el.get_text(strip=True) if title_el else f"App {appid}"

            rel_el = row.find(class_="search_released")
            rel_date = rel_el.get_text(strip=True) if rel_el else "Just Launched"

            disc_el = row.find(class_="discount_pct")
            discount_pct = disc_el.get_text(strip=True) if disc_el else ""

            price_orig_el = row.find(class_="discount_original_price")
            price_orig = price_orig_el.get_text(strip=True) if price_orig_el else ""

            price_final_el = row.find(class_="discount_final_price")
            price_final = price_final_el.get_text(strip=True) if price_final_el else ""
            if not price_final:
                p_div = row.find(class_="search_price")
                price_final = p_div.get_text(strip=True) if p_div else "Free to Play"

            platforms = []
            if row.find(class_="win"):
                platforms.append("Windows")
            if row.find(class_="mac"):
                platforms.append("macOS")
            if row.find(class_="linux"):
                platforms.append("Steam Deck / Linux")

            img_el = row.select_one(".search_capsule img")
            capsule_img = img_el.get("src") if img_el else None
            header_img = capsule_img or f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}/header.jpg"
            raw_href = row.get("href", "")
            store_url = raw_href.split("?")[0] if raw_href else f"https://store.steampowered.com/app/{appid}/"

            item_type = "dlc" if category_id == 21 else "game"

            results.append({
                "item_type": item_type,
                "appid": appid,
                "title": title,
                "release_date": rel_date,
                "price": price_final,
                "original_price": price_orig,
                "discount": discount_pct,
                "platforms": platforms,
                "store_url": store_url,
                "header_image": header_img,
                "time_kl": datetime.now(KL_TZ).strftime("%a, %b %d, %Y %I:%M %p GMT+8")
            })
        return results
    except Exception as e:
        logger.error(f"Error fetching Steam search releases (category={category_id}): {e}")
        return []


def check_steam_new_launches(state: dict, include_games: bool = True, include_dlc: bool = True) -> List[Dict[str, Any]]:
    """
    Monitors newly launched full games and DLC releases on the official Steam Store.
    1. category1=998 -> Full Game Releases
    2. category1=21  -> Downloadable Content (DLC & Expansions)
    Uses strict FIFO seen_keys tracking with first-run initial seeding.
    """
    launch_state = state.setdefault("steam_new_launches", {})
    seen_keys = set(str(x) for x in launch_state.get("seen_keys", []))

    all_fetched: List[Dict[str, Any]] = []

    if include_games:
        all_fetched.extend(fetch_steam_search_releases(category_id=998))
    if include_dlc:
        all_fetched.extend(fetch_steam_search_releases(category_id=21))

    if not all_fetched:
        return []

    # First-run initialization: populate currently live releases without notification burst
    if "seen_keys" not in launch_state:
        init_keys = [f"{it['item_type']}_{it['appid']}" for it in all_fetched]
        logger.info(f"Initializing Steam New Launches Tracker with {len(init_keys)} current store releases...")
        launch_state["seen_keys"] = update_seen_list([], init_keys, max_len=800)
        return []

    new_items = []
    newly_seen_keys = []

    for it in all_fetched:
        dedup_key = f"{it['item_type']}_{it['appid']}"
        if dedup_key in seen_keys:
            continue

        seen_keys.add(dedup_key)
        newly_seen_keys.append(dedup_key)
        new_items.append(it)

    if newly_seen_keys:
        launch_state["seen_keys"] = update_seen_list(launch_state.get("seen_keys", []), newly_seen_keys, max_len=800)

    return list(reversed(new_items))


def create_steam_new_launch_embed(item: Dict[str, Any]):
    """Builds a rich Discord Embed for a new Steam game or DLC launch."""
    import discord
    is_dlc = item.get("item_type") == "dlc"
    title = item.get("title", "New Release")
    store_url = item.get("store_url", "https://store.steampowered.com/")
    appid = item.get("appid", "")

    if is_dlc:
        embed_title = f"🧩 [STEAM DLC LAUNCH] {title}"
        embed_color = COLOR_STEAM_NEW_DLC
        type_desc = "**🧩 Downloadable Content (DLC / Expansion)**"
        icon_url = STEAM_NEW_DLC_ICON
    else:
        embed_title = f"🚀 [STEAM GAME LAUNCH] {title}"
        embed_color = COLOR_STEAM_NEW_LAUNCH
        type_desc = "**🎮 Full Game Release**"
        icon_url = STEAM_NEW_LAUNCH_ICON

    if len(embed_title) > 250:
        embed_title = embed_title[:247] + "..."

    embed = discord.Embed(
        title=embed_title,
        url=store_url,
        color=embed_color
    )

    if item.get("header_image"):
        embed.set_image(url=item["header_image"])
    embed.set_thumbnail(url=icon_url)

    embed.add_field(name="🎮 Title", value=f"**[{title}]({store_url})**", inline=False)
    embed.add_field(name="🏷️ Release Type", value=type_desc, inline=True)

    # Price display with launch promo discount if applicable
    price_val = item.get("price", "Free to Play")
    orig_val = item.get("original_price")
    disc_val = item.get("discount")
    if orig_val and disc_val:
        price_str = f"**`{price_val}`** *(~~{orig_val}~~ {disc_val})*"
    else:
        price_str = f"**`{price_val}`**"
    embed.add_field(name="💰 Launch Price (MYR)", value=price_str, inline=True)

    platforms = item.get("platforms") or ["PC (Windows)"]
    embed.add_field(name="💻 Platforms", value=f"`{', '.join(platforms)}`", inline=True)

    embed.add_field(name="🆔 AppID", value=f"`{appid}`", inline=True)
    embed.add_field(name="📅 Release Date", value=f"`{item.get('release_date', 'Today')}`", inline=True)
    embed.add_field(name="🕒 Discovered", value=f"`{item.get('time_kl', 'Now')}`", inline=True)

    embed.add_field(
        name="🔗 Quick Access Links",
        value=(
            f"🌐 **[Open Web Store (Web View)]({store_url})**\n"
            f"📊 **[View on SteamDB Info](https://steamdb.info/app/{appid}/)**\n"
            f"💬 **[Steam Community Hub](https://steamcommunity.com/app/{appid})**"
        ),
        inline=False
    )

    footer_text = "Steam DLC Launches Monitor • Official Steam Store • GMT+8" if is_dlc else "Steam Game Launches Monitor • Official Steam Store • GMT+8"
    embed.set_footer(text=footer_text, icon_url=icon_url)
    return embed



