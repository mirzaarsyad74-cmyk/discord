import os
import io
import json
import logging
import urllib.request
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any, Tuple
import requests
from PIL import Image, ImageDraw, ImageFont

import external_monitors

logger = logging.getLogger("steam_top10_radar")

KL_TZ = timezone(timedelta(hours=8))

# Global MongoDB Client cache
_mongo_snapshots_client = None
_HEADER_URL_CACHE: Dict[str, str] = {}


def get_mongo_snapshots_collection(collection_name: str = "suo_top10_snapshots"):
    """
    Connects to MongoDB Atlas and returns the requested collection.
    """
    global _mongo_snapshots_client
    uri = os.getenv("MONGODB_URI", "").strip() or os.getenv("MONGO_URL", "").strip()
    if not uri:
        cfg_path = os.path.join(os.path.dirname(__file__), "config.json")
        if os.path.exists(cfg_path):
            try:
                with open(cfg_path, "r", encoding="utf-8") as f:
                    uri = json.load(f).get("mongodb_uri", "").strip()
            except Exception:
                pass
    if not uri:
        return None
    try:
        from pymongo import MongoClient
        if _mongo_snapshots_client is None:
            _mongo_snapshots_client = MongoClient(uri, serverSelectionTimeoutMS=4000)
        db = _mongo_snapshots_client["game_release_monitor"]
        return db[collection_name]
    except Exception as e:
        logger.debug(f"MongoDB connection error in steam_top10_radar: {e}")
        return None


def save_suo_download_baseline(cadence: str, period_key: str, suo_items: List[Dict[str, Any]]) -> bool:
    """
    Persists full-catalog SUO download counts (all items with downloads > 0)
    to MongoDB ('suo_dl_baselines') so the next period calculates exact SUO download deltas.
    """
    col = get_mongo_snapshots_collection("suo_dl_baselines")
    if col is None or not suo_items:
        return False
    try:
        dl_map = {
            str(g["appid"]): int(g.get("downloads", 0) or 0)
            for g in suo_items
            if g.get("appid") and int(g.get("downloads", 0) or 0) > 0
        }
        col.update_one(
            {"cadence": cadence},
            {
                "$set": {
                    "cadence": cadence,
                    "period_key": period_key,
                    "updated_at": datetime.now(timezone.utc),
                    "downloads": dl_map,
                }
            },
            upsert=True,
        )
        return True
    except Exception as e:
        logger.debug(f"Could not save full SUO download baseline for '{cadence}': {e}")
        return False


def load_suo_download_baseline(cadence: str, current_period_key: str) -> Dict[str, int]:
    """
    Loads the prior period's full-catalog SUO download baseline map {appid: downloads}.
    Returns {} if no earlier baseline exists or if the baseline already matches current_period_key.
    """
    col = get_mongo_snapshots_collection("suo_dl_baselines")
    if col is None:
        return {}
    try:
        doc = col.find_one({"cadence": cadence, "period_key": {"$ne": current_period_key}})
        if doc and isinstance(doc.get("downloads"), dict):
            return {str(k): int(v) for k, v in doc["downloads"].items()}
    except Exception as e:
        logger.debug(f"Could not load SUO download baseline for '{cadence}': {e}")
    return {}


def save_suo_snapshot(cadence: str, period_key: str, games: List[Dict[str, Any]], suo_stats: Dict[str, Any]) -> bool:
    """
    Persists the rendered Top 10 SUO snapshot to MongoDB Atlas ('suo_top10_snapshots').
    """
    col = get_mongo_snapshots_collection("suo_top10_snapshots")
    if col is None:
        return False
    try:
        snapshot_doc = {
            "cadence": cadence,
            "period_key": period_key,
            "updated_at": datetime.now(timezone.utc),
            "kl_time_str": datetime.now(KL_TZ).strftime("%Y-%m-%d %I:%M %p GMT+8"),
            "games": [
                {
                    "appid": g["appid"],
                    "name": g["name"],
                    "rank": idx + 1,
                    "downloads": g.get("downloads", 0),
                    "delta_dl": g.get("delta_dl", 0),
                    "size_gb": g.get("size_gb", "N/A"),
                    "added_on": g.get("added_on", ""),
                }
                for idx, g in enumerate(games[:10])
            ],
            "suo_stats": suo_stats,
        }
        col.update_one(
            {"cadence": cadence, "period_key": period_key},
            {"$set": snapshot_doc},
            upsert=True,
        )
        # TTL Retention Cleanup: keep hourly snapshots for 7 days, daily for 90 days
        now_utc = datetime.now(timezone.utc)
        col.delete_many({"cadence": "hourly", "updated_at": {"$lt": now_utc - timedelta(days=7)}})
        col.delete_many({"cadence": "daily", "updated_at": {"$lt": now_utc - timedelta(days=90)}})
        logger.info(f"🍃 Saved SUO Top 10 snapshot for cadence '{cadence}' ({period_key}) into MongoDB Atlas!")
        return True
    except Exception as e:
        logger.warning(f"Could not persist snapshot to MongoDB Atlas: {e}")
        return False


def cleanup_old_posters(directory: str, max_age_hours: int = 24):
    """Deletes generated PNG posters older than max_age_hours so container disk stays clean."""
    if not directory or not os.path.isdir(directory):
        return
    cutoff = datetime.now(timezone.utc).timestamp() - (max_age_hours * 3600)
    try:
        for fname in os.listdir(directory):
            if fname.lower().endswith(".png"):
                fpath = os.path.join(directory, fname)
                if os.path.isfile(fpath) and os.path.getmtime(fpath) < cutoff:
                    os.remove(fpath)
    except Exception as e:
        logger.debug(f"Poster cleanup skipped for {directory}: {e}")


def load_previous_suo_snapshot(cadence: str, current_period_key: str, state: dict) -> Dict[str, Dict[str, Any]]:
    """
    Retrieves the previous period's Top 10 snapshot (from MongoDB Atlas or state fallback)
    to calculate ranking shifts (UP/DOWN/STILL/NEW).
    Returns mapping: {appid: {"rank": int, "downloads": int}}.
    """
    col = get_mongo_snapshots_collection("suo_top10_snapshots")
    if col is not None:
        try:
            doc = col.find_one(
                {"cadence": cadence, "period_key": {"$ne": current_period_key}},
                sort=[("updated_at", -1)],
            )
            if doc and "games" in doc and isinstance(doc["games"], list):
                res = {
                    str(g["appid"]): {"rank": g.get("rank", idx + 1), "downloads": int(g.get("downloads", 0))}
                    for idx, g in enumerate(doc["games"])
                }
                logger.info(f"🍃 Loaded previous '{cadence}' baseline snapshot from MongoDB Atlas ({doc.get('period_key')}).")
                return res
        except Exception as e:
            logger.debug(f"Could not load previous snapshot from MongoDB Atlas: {e}")

    cadence_state = state.setdefault("suo_top10_cadences", {}).setdefault(cadence, {})
    prev_ranks = cadence_state.get("previous_ranks") or {}
    prev_downloads = cadence_state.get("previous_downloads") or {}
    return {
        str(aid): {"rank": r, "downloads": prev_downloads.get(str(aid), 0)}
        for aid, r in prev_ranks.items()
    }


# Cadence configuration and visual theming metadata (100% SUO-driven)
CADENCES = {
    "hourly": {
        "name": "Hourly Radar",
        "title": "TOP 10 SUO DOWNLOADS (HOURLY LEADERBOARD)",
        "badge_suo": "STEAMUNLOCK WANNABE • SUO CATALOG CHARTS",
        "badge_cadence": "REAL-TIME SUO DOWNLOAD VELOCITY • HOURLY",
        "period_label": "this hour",
        "accent_color": (56, 189, 248),      # Electric Cyan
        "glow_color": (0, 180, 216, 25),
        "embed_color": 0x38BDF8,
        "filename_prefix": "steam_top10_hourly",
        "discord_title": "🏆 SUO Top 10 Downloads — Hourly Leaderboard",
    },
    "daily": {
        "name": "Daily Recap",
        "title": "TOP 10 SUO DOWNLOADS (DAILY 24-HOUR RECAP)",
        "badge_suo": "STEAMUNLOCK WANNABE • DAILY SUO CHARTS",
        "badge_cadence": "24-HOUR SUO DOWNLOADS • DAILY 12:00 AM GMT+8",
        "period_label": "today",
        "accent_color": (16, 185, 129),      # Emerald Green
        "glow_color": (16, 185, 129, 25),
        "embed_color": 0x10B981,
        "filename_prefix": "steam_top10_daily",
        "discord_title": "🌅 SUO Top 10 Downloads — Daily 24-Hour Recap",
    },
    "weekly": {
        "name": "Weekly Chart",
        "title": "TOP 10 SUO DOWNLOADS (OFFICIAL WEEKLY CHART)",
        "badge_suo": "STEAMUNLOCK WANNABE • WEEKLY SUO CHARTS",
        "badge_cadence": "7-DAY SUO DOWNLOADS • WEEKLY MONDAY 12:00 AM",
        "period_label": "this week",
        "accent_color": (139, 92, 246),     # Royal Violet
        "glow_color": (139, 92, 246, 25),
        "embed_color": 0x8B5CF6,
        "filename_prefix": "steam_top10_weekly",
        "discord_title": "📅 SUO Top 10 Downloads — Weekly Monday Chart",
    },
    "monthly": {
        "name": "Monthly Hall of Fame",
        "title": "TOP 10 SUO DOWNLOADS (MONTHLY HALL OF FAME)",
        "badge_suo": "STEAMUNLOCK WANNABE • HALL OF FAME",
        "badge_cadence": "MOST DOWNLOADED ON SUO • MONTHLY 12:00 AM",
        "period_label": "this month",
        "accent_color": (245, 158, 11),      # Cyber Gold
        "glow_color": (245, 158, 11, 25),
        "embed_color": 0xF59E0B,
        "filename_prefix": "steam_top10_monthly",
        "discord_title": "👑 SUO Top 10 Downloads — Monthly Hall of Fame",
    },
}


def get_system_font(size: int, bold: bool = False):
    """Safely retrieves a TrueType font on Windows or Linux (Docker/Koyeb)."""
    if bold:
        candidates = [
            os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts", "segoeuib.ttf"),
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "DejaVuSans-Bold.ttf",
            "arialbd.ttf",
        ]
    else:
        candidates = [
            os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts", "segoeui.ttf"),
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "DejaVuSans.ttf",
            "arial.ttf",
        ]

    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def draw_vector_icon(draw: ImageDraw.Draw, icon_type: str, x: float, y: float, color: tuple, size: float = 12):
    """
    Renders pixel-perfect crisp vector icons directly on the canvas without
    relying on system emoji fonts (which cause missing-glyph boxes).
    """
    s = size / 12.0
    if icon_type == "catalog":
        draw.rounded_rectangle([x, y + 8 * s, x + 12 * s, y + 11 * s], radius=1, fill=color)
        draw.rounded_rectangle([x + 1 * s, y + 4 * s, x + 13 * s, y + 7 * s], radius=1, fill=color)
        draw.rounded_rectangle([x + 2 * s, y, x + 12 * s, y + 3 * s], radius=1, fill=color)
    elif icon_type == "storage":
        draw.rounded_rectangle([x, y + 1 * s, x + 13 * s, y + 11 * s], radius=2, outline=color, width=1)
        draw.line([(x + 2 * s, y + 4 * s), (x + 8 * s, y + 4 * s)], fill=color, width=1)
        draw.ellipse([x + 9 * s, y + 7 * s, x + 11 * s, y + 9 * s], fill=color)
    elif icon_type == "network":
        draw.ellipse([x, y, x + 12 * s, y + 12 * s], outline=color, width=1)
        draw.ellipse([x + 3 * s, y, x + 9 * s, y + 12 * s], outline=color, width=1)
        draw.line([(x, y + 6 * s), (x + 12 * s, y + 6 * s)], fill=color, width=1)
    elif icon_type == "lightning":
        pts = [
            (x + 6 * s, y),
            (x + 2 * s, y + 7 * s),
            (x + 5.5 * s, y + 7 * s),
            (x + 3.5 * s, y + 12 * s),
            (x + 10.5 * s, y + 5 * s),
            (x + 6.5 * s, y + 5 * s),
            (x + 8.5 * s, y),
        ]
        draw.polygon(pts, fill=color)
    elif icon_type == "players":
        draw.ellipse([x + 2 * s, y + 1 * s, x + 6.5 * s, y + 5.5 * s], fill=color)
        draw.pieslice([x, y + 6 * s, x + 8.5 * s, y + 14 * s], 180, 360, fill=color)
        draw.ellipse([x + 7 * s, y, x + 11 * s, y + 4 * s], fill=color)
        draw.pieslice([x + 5 * s, y + 5 * s, x + 13 * s, y + 13 * s], 180, 360, fill=color)
    elif icon_type == "box":
        draw.rounded_rectangle([x, y + 1 * s, x + 11 * s, y + 11 * s], radius=1, outline=color, width=1)
        draw.line([(x, y + 4 * s), (x + 11 * s, y + 4 * s)], fill=color, width=1)
        draw.line([(x + 5.5 * s, y + 4 * s), (x + 5.5 * s, y + 11 * s)], fill=color, width=1)
    elif icon_type == "download":
        draw.line([(x + 5.5 * s, y), (x + 5.5 * s, y + 7 * s)], fill=color, width=2)
        draw.polygon([(x + 2.5 * s, y + 6 * s), (x + 8.5 * s, y + 6 * s), (x + 5.5 * s, y + 9.5 * s)], fill=color)
        draw.line(
            [(x + 1 * s, y + 8 * s), (x + 1 * s, y + 11 * s), (x + 10 * s, y + 11 * s), (x + 10 * s, y + 8 * s)],
            fill=color,
            width=1,
        )
    elif icon_type == "star":
        import math
        pts = []
        for i in range(10):
            r = (5.5 * s) if i % 2 == 0 else (2.4 * s)
            angle = i * math.pi / 5 - math.pi / 2
            pts.append((x + 6 * s + r * math.cos(angle), y + 6 * s + r * math.sin(angle)))
        draw.polygon(pts, fill=color)


def load_suo_icon(target_size: tuple = (72, 72)) -> Optional[Image.Image]:
    """Loads the official Steam Unlock ONENNABE / Discord App icon from disk."""
    candidates = [
        r"C:\Program Files\Steam Unlock ONENNABE\static\img\steamunlock_wannabe.ico",
        os.path.join(os.path.dirname(__file__), "assets", "icons", "discord_app_icon.png"),
        os.path.join(os.path.dirname(__file__), "assets", "suo_icon.png"),
        os.path.join("assets", "suo_icon.png"),
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                if path.lower().endswith((".ico", ".png", ".jpg")):
                    ico = Image.open(path).convert("RGBA")
                    return ico.resize(target_size, Image.Resampling.LANCZOS)
            except Exception:
                pass
    return None


def _compute_suo_stats(suo_items: List[Dict[str, Any]]) -> Dict[str, Any]:
    total_suo_count = len(suo_items)
    online_count = sum(1 for g in suo_items if str(g.get("online_supported")).lower() == "yes")
    bypass_count = sum(
        1 for g in suo_items
        if str(g.get("bypass_supported")).lower() == "yes"
        or str(g.get("hypervisor_bypass")).lower() in ("yes", "1", "true")
    )
    total_gb = 0.0
    for g in suo_items:
        s = g.get("size_gb", "0")
        try:
            total_gb += float(str(s).replace("GB", "").strip())
        except Exception:
            pass
    return {
        "total_games": total_suo_count,
        "total_tb": round(total_gb / 1024.0, 2),
        "total_gb": round(total_gb, 1),
        "online_count": online_count,
        "bypass_count": bypass_count,
    }


def _resolve_header_image(appid: str) -> str:
    """Resolves game header artwork from cache, fast CDN, or Steam appdetails fallback."""
    if appid in _HEADER_URL_CACHE:
        return _HEADER_URL_CACHE[appid]

    fastly_url = f"https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/{appid}/header.jpg"
    try:
        r = requests.head(fastly_url, timeout=3)
        if r.status_code == 200:
            _HEADER_URL_CACHE[appid] = fastly_url
            return fastly_url
    except Exception:
        pass

    try:
        r_api = requests.get(f"https://store.steampowered.com/api/appdetails?appids={appid}&filters=basic", timeout=3)
        if r_api.status_code == 200:
            h_img = r_api.json().get(appid, {}).get("data", {}).get("header_image")
            if h_img:
                _HEADER_URL_CACHE[appid] = h_img
                return h_img
    except Exception:
        pass

    fallback = f"https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg"
    _HEADER_URL_CACHE[appid] = fallback
    return fallback


def fetch_top10_suo_games(
    cadence: str = "hourly",
    dl_baseline: Optional[Dict[str, int]] = None,
    suo_items: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[Dict[str, Any]]]:
    """
    Ranks Top 10 games STRICTLY using SteamUnlock Wannabe (SUO) catalog data and
    MongoDB SUO download baselines (NOT Steam player counts):
    - hourly:  Top 10 by new SUO downloads gained in the last hour (fallback: most active/downloaded recent SUO games)
    - daily:   Top 10 by new SUO downloads gained in the last 24 hours (fallback: trending recent SUO releases)
    - weekly:  Top 10 by new SUO downloads gained in the last 7 days (fallback: top SUO online-ready/popular hits)
    - monthly: Top 10 most downloaded games in SUO catalog history (All-Time Hall of Fame) + monthly delta

    Returns (top_10_games, suo_stats, raw_suo_items).
    """
    if suo_items is None:
        suo_items = external_monitors.fetch_suo_catalog(limit=0)
    if not suo_items:
        return [], {}, []

    suo_stats = _compute_suo_stats(suo_items)
    dl_baseline = dl_baseline or {}

    # Compute period delta downloads purely from SUO downloads
    enriched: List[Tuple[int, int, str, Dict[str, Any]]] = []
    for item in suo_items:
        aid = str(item.get("appid") or "").strip()
        if not aid:
            continue
        curr_dl = int(item.get("downloads", 0) or 0)
        prev_dl = int(dl_baseline.get(aid, curr_dl)) if dl_baseline else 0
        delta_dl = max(0, curr_dl - prev_dl) if dl_baseline else 0
        added_on = str(item.get("added_on") or "")
        enriched.append((delta_dl, curr_dl, added_on, item))

    has_positive_deltas = any(d > 0 for d, _, _, _ in enriched)

    if cadence == "monthly":
        # Monthly Hall of Fame: Lifetime SUO Download Leaders (showing monthly delta alongside)
        enriched.sort(key=lambda x: (x[1], x[0], x[2]), reverse=True)
        chosen = enriched[:10]
    elif has_positive_deltas:
        # Hourly / Daily / Weekly with real SUO period baseline: sort strictly by period SUO downloads gained!
        enriched.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        chosen = enriched[:10]
    elif cadence == "daily":
        # Cold-start daily fallback (before first 24h baseline): newest SUO additions with downloads
        recent = [x for x in enriched if x[1] > 0 and x[2]]
        recent.sort(key=lambda x: (x[2][:10], x[1]), reverse=True)
        chosen = recent[:10] if recent else sorted(enriched, key=lambda x: x[1], reverse=True)[:10]
    elif cadence == "weekly":
        # Cold-start weekly fallback: top SUO online-supported titles by SUO downloads
        online_pool = [x for x in enriched if str(x[3].get("online_supported", "")).lower() == "yes"]
        online_pool.sort(key=lambda x: (x[1], x[2]), reverse=True)
        chosen = online_pool[:10] if online_pool else sorted(enriched, key=lambda x: x[1], reverse=True)[:10]
    else:
        # Cold-start hourly fallback: newest SUO titles added with active downloads (pure SUO data)
        active = [x for x in enriched if x[1] > 0]
        active.sort(key=lambda x: (x[2][:13], x[1]), reverse=True)
        chosen = active[:10] if active else sorted(enriched, key=lambda x: x[1], reverse=True)[:10]

    logger.info(
        f"[{cadence.upper()}] Ranked Top 10 purely from {suo_stats['total_games']:,} SUO titles "
        f"(has_period_deltas={has_positive_deltas})..."
    )

    top_matches = []
    for idx, (delta_dl, curr_dl, added_on, item) in enumerate(chosen):
        aid = str(item.get("appid"))
        bypass_yes = (
            str(item.get("bypass_supported", "")).lower() == "yes"
            or str(item.get("hypervisor_bypass", "")).lower() in ("yes", "1", "true")
        )
        top_matches.append({
            "appid": aid,
            "name": item.get("name") or f"App {aid}",
            "suo_rank": idx + 1,
            "downloads": curr_dl,
            "delta_dl": delta_dl,
            "added_on": added_on,
            "size_gb": item.get("size_gb", "N/A"),
            "online_supported": item.get("online_supported", "No"),
            "bypass_supported": "Yes" if bypass_yes else "No",
            "img_url": _resolve_header_image(aid),
            "store_url": f"https://store.steampowered.com/app/{aid}/",
            "suo_url": "https://steamunlockonennabe.click/",
        })

    return top_matches, suo_stats, suo_items


def render_steam_top10_poster(
    games: List[Dict[str, Any]],
    output_path: str,
    suo_stats: Optional[Any] = None,
    cadence: str = "hourly",
) -> str:
    """
    Renders a 1600x1160 high-resolution cyber infographic poster
    for SUO Top 10 Downloads tailored by cadence (Hourly, Daily, Weekly, Monthly).
    """
    cadence_info = CADENCES.get(cadence, CADENCES["hourly"])

    if isinstance(suo_stats, dict):
        total_suo_count = suo_stats.get("total_games", 33000)
        total_tb = suo_stats.get("total_tb", 187.65)
        total_gb = suo_stats.get("total_gb", 192153.0)
        online_count = suo_stats.get("online_count", 407)
        bypass_count = suo_stats.get("bypass_count", 208)
    else:
        total_suo_count = int(suo_stats) if isinstance(suo_stats, int) else 33000
        total_tb, total_gb, online_count, bypass_count = 187.65, 192153.0, 407, 208

    W, H = 1600, 1160
    img = Image.new("RGBA", (W, H), (13, 17, 23, 255))
    draw = ImageDraw.Draw(img)

    for y in range(H):
        ratio = y / H
        r = int(10 + (16 - 10) * ratio)
        g = int(14 + (22 - 14) * ratio)
        b = int(22 + (34 - 22) * ratio)
        draw.line([(0, y), (W, y)], fill=(r, g, b, 255))

    accent_rgb = cadence_info["accent_color"]
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow)
    g_draw.ellipse([W // 2 - 500, -180, W // 2 + 500, 160], fill=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 25))
    g_draw.ellipse([W // 2 - 250, -80, W // 2 + 250, 140], fill=(245, 158, 11, 20))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img)

    font_badge = get_system_font(12, bold=True)
    font_title = get_system_font(34, bold=True)
    font_sub = get_system_font(13, bold=False)
    font_stat_val = get_system_font(16, bold=True)
    font_stat_lbl = get_system_font(10, bold=True)
    font_rank = get_system_font(26, bold=True)
    font_card_title = get_system_font(17, bold=True)
    font_card_sub = get_system_font(12, bold=False)
    font_pill = get_system_font(11, bold=True)
    font_footer = get_system_font(11, bold=False)

    now_kl = datetime.now(KL_TZ)
    date_str = now_kl.strftime("%d %b %Y, %I:%M %p GMT+8").upper()
    badge_suo = cadence_info["badge_suo"]
    badge_catalog = cadence_info["badge_cadence"]

    suo_ico_70 = load_suo_icon((70, 70))
    if suo_ico_70:
        draw.rounded_rectangle([58, 30, 58 + 74, 104], radius=12, fill=(18, 23, 32, 255), outline=(48, 54, 61, 230), width=1)
        img.paste(suo_ico_70, (60, 32), suo_ico_70)
        rx = W - 58 - 74
        draw.rounded_rectangle([rx, 30, rx + 74, 104], radius=12, fill=(18, 23, 32, 255), outline=(48, 54, 61, 230), width=1)
        img.paste(suo_ico_70, (rx + 2, 32), suo_ico_70)

    bbox_b1 = draw.textbbox((0, 0), badge_suo, font=font_badge)
    b1_w = bbox_b1[2] - bbox_b1[0] + 28
    bbox_b2 = draw.textbbox((0, 0), badge_catalog, font=font_badge)
    b2_w = bbox_b2[2] - bbox_b2[0] + 46
    gap_badges = 16
    start_bx = (W - (b1_w + gap_badges + b2_w)) // 2

    draw.rounded_rectangle([start_bx, 20, start_bx + b1_w, 48], radius=14, fill=(30, 41, 59, 255), outline=(245, 158, 11, 220), width=1)
    draw.text((start_bx + 14, 26), badge_suo, font=font_badge, fill=(245, 158, 11, 255))

    bx2 = start_bx + b1_w + gap_badges
    draw.rounded_rectangle([bx2, 20, bx2 + b2_w, 48], radius=14, fill=(15, 23, 42, 255), outline=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 230), width=1)
    draw_vector_icon(draw, "lightning", bx2 + 14, 28, accent_rgb, size=12)
    draw.text((bx2 + 32, 26), badge_catalog, font=font_badge, fill=accent_rgb)

    title_text = cadence_info["title"]
    t_bbox = draw.textbbox((0, 0), title_text, font=font_title)
    draw.text(((W - (t_bbox[2] - t_bbox[0])) // 2, 56), title_text, font=font_title, fill=(255, 255, 255, 255))

    sub_text = f"100% SUO CATALOG DOWNLOAD TELEMETRY • UPDATED: {date_str} • HTTPS://STEAMUNLOCKONENNABE.CLICK"
    s_bbox = draw.textbbox((0, 0), sub_text, font=font_sub)
    draw.text(((W - (s_bbox[2] - s_bbox[0])) // 2, 98), sub_text, font=font_sub, fill=(148, 163, 184, 255))

    table_x, table_y, table_w, gap = 60, 126, 1480, 16
    col_w = (table_w - (3 * gap)) // 4
    col_h = 66

    stat_cards = [
        ("catalog", "TOTAL GAMES IN CATALOG", f"{total_suo_count:,} GAMES", (52, 211, 153), (16, 185, 129, 220)),
        ("storage", "TOTAL STORAGE SIZE", f"{total_tb:,.2f} TB (~{int(total_gb):,} GB)", (251, 191, 36), (245, 158, 11, 220)),
        ("network", "ONLINE MULTIPLAYER READY", f"{online_count:,} GAMES READY", (56, 189, 248), (14, 165, 233, 220)),
        ("lightning", "BYPASS / HYPERVISOR", f"{bypass_count:,} TITLES SUPPORTED", (192, 132, 252), (168, 85, 247, 220)),
    ]

    for idx_c, (icon_type, lbl, val, val_col, border_col) in enumerate(stat_cards):
        cx = table_x + idx_c * (col_w + gap)
        draw.rounded_rectangle([cx, table_y, cx + col_w, table_y + col_h], radius=10, fill=(18, 23, 32, 255), outline=border_col, width=1)
        draw.rounded_rectangle([cx + 3, table_y + 10, cx + 7, table_y + col_h - 10], radius=2, fill=val_col)
        draw_vector_icon(draw, icon_type, cx + 16, table_y + 13, val_col, size=13)
        draw.text((cx + 35, table_y + 12), lbl, font=font_stat_lbl, fill=(148, 163, 184, 255))
        draw.text((cx + 16, table_y + 34), val, font=font_stat_val, fill=val_col)

    draw.line([(40, 208), (W - 40, 208)], fill=(30, 41, 59, 220), width=1)

    rows, card_w, card_h, start_x, start_y, gap_x, gap_y = 5, 720, 160, 60, 222, 40, 16

    for idx, g in enumerate(games[:10]):
        c = idx // rows
        r = idx % rows
        cx = start_x + c * (card_w + gap_x)
        cy = start_y + r * (card_h + gap_y)

        draw.rounded_rectangle([cx, cy, cx + card_w, cy + card_h], radius=12, fill=(22, 27, 34, 255), outline=(48, 54, 61, 230), width=1)

        rank_num = idx + 1
        if rank_num == 1:
            rank_bg, rank_fg = (245, 158, 11), (255, 255, 255)
        elif rank_num == 2:
            rank_bg, rank_fg = (148, 163, 184), (255, 255, 255)
        elif rank_num == 3:
            rank_bg, rank_fg = (180, 83, 9), (255, 255, 255)
        else:
            rank_bg, rank_fg = (30, 41, 59), accent_rgb

        draw.rounded_rectangle([cx + 12, cy + 12, cx + 58, cy + card_h - 12], radius=8, fill=rank_bg)
        r_str = f"#{rank_num}"
        r_bbox = draw.textbbox((0, 0), r_str, font=font_rank)
        rx = cx + 12 + (46 - (r_bbox[2] - r_bbox[0])) // 2
        ry = cy + (card_h - (r_bbox[3] - r_bbox[1])) // 2
        draw.text((rx, ry), r_str, font=font_rank, fill=rank_fg)

        img_w, img_h, img_x, img_y = 240, 136, cx + 70, cy + 12
        img_loaded = False
        if g.get("img_url"):
            try:
                req = urllib.request.Request(g["img_url"], headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    raw_data = resp.read()
                cap_img = Image.open(io.BytesIO(raw_data)).convert("RGBA").resize((img_w, img_h), Image.Resampling.LANCZOS)
                mask = Image.new("L", (img_w, img_h), 0)
                ImageDraw.Draw(mask).rounded_rectangle([0, 0, img_w, img_h], radius=8, fill=255)
                img.paste(cap_img, (img_x, img_y), mask)
                img_loaded = True
            except Exception:
                pass
        if not img_loaded:
            draw.rounded_rectangle([img_x, img_y, img_x + img_w, img_y + img_h], radius=8, fill=(33, 38, 45, 255))

        info_x = img_x + img_w + 16
        g_name = g.get("name", "Unknown Game")
        if len(g_name) > 25:
            g_name = g_name[:24] + "…"
        draw.text((info_x, cy + 16), g_name, font=font_card_title, fill=(240, 246, 252, 255))

        rank_str = g.get("rank_str", "▬ STILL")
        trend = g.get("rank_trend", "STILL")
        if trend == "NEW":
            p_fill, p_outline, p_fg = (245, 158, 11, 40), (245, 158, 11, 230), (251, 191, 36, 255)
            txt_bbox = draw.textbbox((0, 0), "NEW", font=font_pill)
            p_w = 20 + (txt_bbox[2] - txt_bbox[0]) + 10
            px, py = cx + card_w - p_w - 14, cy + 14
            draw.rounded_rectangle([px, py, px + p_w, py + 22], radius=6, fill=p_fill, outline=p_outline, width=1)
            draw_vector_icon(draw, "star", px + 8, py + 5, p_fg, size=11)
            draw.text((px + 22, py + 4), "NEW", font=font_pill, fill=p_fg)
        else:
            if trend == "UP":
                p_fill, p_outline, p_fg = (16, 185, 129, 40), (16, 185, 129, 230), (52, 211, 153, 255)
            elif trend == "DOWN":
                p_fill, p_outline, p_fg = (239, 68, 68, 40), (239, 68, 68, 230), (248, 113, 113, 255)
            else:
                p_fill, p_outline, p_fg = (30, 41, 59, 180), (71, 85, 105, 200), (148, 163, 184, 255)
            p_bbox = draw.textbbox((0, 0), rank_str, font=font_pill)
            p_w = p_bbox[2] - p_bbox[0] + 16
            px, py = cx + card_w - p_w - 14, cy + 14
            draw.rounded_rectangle([px, py, px + p_w, py + 22], radius=6, fill=p_fill, outline=p_outline, width=1)
            draw.text((px + 8, py + 4), rank_str, font=font_pill, fill=p_fg)

        # Pure SUO Telemetry Subtitle (no Steam player counts)
        delta_dl = int(g.get("delta_dl", 0) or 0)
        added_date = str(g.get("added_on") or "")[:10]
        if delta_dl > 0:
            sub_line = f"+{delta_dl:,} Downloads {cadence_info['period_label']}" + (f" • Added {added_date}" if added_date else "")
            draw_vector_icon(draw, "lightning", info_x, cy + 47, accent_rgb, size=11)
            draw.text((info_x + 16, cy + 44), sub_line, font=font_card_sub, fill=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 255))
        else:
            sub_line = f"Added on SUO: {added_date}" if added_date else f"SUO Rank #{rank_num} Catalog Hit"
            draw_vector_icon(draw, "catalog", info_x, cy + 47, (139, 148, 158), size=11)
            draw.text((info_x + 16, cy + 44), sub_line, font=font_card_sub, fill=(139, 148, 158, 255))

        # Badges row: Size + Online + Bypass (if supported)
        badge_y = cy + 76
        size_val = str(g.get("size_gb", "N/A"))
        s_bbox = draw.textbbox((0, 0), size_val, font=font_pill)
        sb_w = 24 + (s_bbox[2] - s_bbox[0]) + 10
        draw.rounded_rectangle([info_x, badge_y, info_x + sb_w, badge_y + 22], radius=6, fill=(30, 41, 59, 255))
        draw_vector_icon(draw, "box", info_x + 8, badge_y + 5, (226, 232, 240), size=11)
        draw.text((info_x + 24, badge_y + 4), size_val, font=font_pill, fill=(226, 232, 240, 255))

        is_online = str(g.get("online_supported", "")).lower() == "yes"
        ob_x = info_x + sb_w + 8
        if is_online:
            on_txt, on_col = "ONLINE READY", (16, 185, 129)
            ob_bbox = draw.textbbox((0, 0), on_txt, font=font_pill)
            ob_w = 24 + (ob_bbox[2] - ob_bbox[0]) + 10
            draw.rounded_rectangle([ob_x, badge_y, ob_x + ob_w, badge_y + 22], radius=6, fill=(15, 23, 42, 255), outline=on_col, width=1)
            draw_vector_icon(draw, "network", ob_x + 8, badge_y + 5, on_col, size=11)
            draw.text((ob_x + 24, badge_y + 4), on_txt, font=font_pill, fill=on_col)
        else:
            on_txt, on_col = "OFFLINE ONLY", (100, 116, 139)
            ob_bbox = draw.textbbox((0, 0), on_txt, font=font_pill)
            ob_w = 12 + (ob_bbox[2] - ob_bbox[0]) + 12
            draw.rounded_rectangle([ob_x, badge_y, ob_x + ob_w, badge_y + 22], radius=6, fill=(15, 23, 42, 255), outline=on_col, width=1)
            draw.text((ob_x + 10, badge_y + 4), on_txt, font=font_pill, fill=on_col)

        if str(g.get("bypass_supported", "")).lower() == "yes":
            bp_x = ob_x + ob_w + 8
            bp_txt, bp_col = "BYPASS", (192, 132, 252)
            bp_bbox = draw.textbbox((0, 0), bp_txt, font=font_pill)
            bp_w = 10 + (bp_bbox[2] - bp_bbox[0]) + 10
            if bp_x + bp_w < cx + card_w - 10:
                draw.rounded_rectangle([bp_x, badge_y, bp_x + bp_w, badge_y + 22], radius=6, fill=(30, 20, 50, 255), outline=bp_col, width=1)
                draw.text((bp_x + 10, badge_y + 4), bp_txt, font=font_pill, fill=bp_col)

        # Downloads total + period gain
        draw_vector_icon(draw, "download", info_x, cy + 120, accent_rgb, size=12)
        dl_count = g.get("downloads", 0)
        if delta_dl > 0:
            dl_text = f"{dl_count:,} SUO DLs (+{delta_dl:,} {cadence_info['period_label']})"
        else:
            dl_text = f"{dl_count:,} SUO Downloads"
        draw.text((info_x + 18, cy + 118), dl_text, font=font_pill, fill=(accent_rgb[0], accent_rgb[1], accent_rgb[2], 255))

        draw.text((cx + card_w - 110, cy + 118), "AVAILABLE >", font=font_pill, fill=(16, 185, 129, 255))

    draw.line([(40, H - 36), (W - 40, H - 36)], fill=(30, 41, 59, 220), width=1)
    suo_ico_sm = load_suo_icon((20, 20))
    footer_left = f"STEAM UNLOCK ONENNABE • TOTAL CATALOG: {total_suo_count:,} GAMES ({total_tb} TB) • {cadence_info['name'].upper()}"
    if suo_ico_sm:
        img.paste(suo_ico_sm, (40, H - 28), suo_ico_sm)
        draw.text((68, H - 24), footer_left, font=font_footer, fill=(100, 116, 139, 255))
    else:
        draw.text((40, H - 24), footer_left, font=font_footer, fill=(100, 116, 139, 255))
    draw.text((W - 380, H - 24), "GMT+8 KUALA LUMPUR TIME • MONGODB PERSISTED", font=font_footer, fill=(100, 116, 139, 255))

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    img.save(output_path, "PNG")
    cleanup_old_posters(os.path.dirname(output_path), max_age_hours=24)
    logger.info(f"SUO Top 10 poster ({cadence}) saved to: {output_path}")
    return output_path


def is_cadence_due(cadence: str, state: dict, now_kl: datetime, force: bool = False) -> Tuple[bool, str]:
    """
    Evaluates whether a specific cadence is due to be published:
    - hourly:  top of every hour (:00)
    - daily:   every day at 12:00 AM (00:00 GMT+8)
    - weekly:  every Monday at 12:00 AM (00:00 GMT+8)
    - monthly: last day of month at 12:00 AM (00:00 GMT+8)
    """
    cadence_state = state.setdefault("suo_top10_cadences", {}).setdefault(cadence, {})
    last_posted_key = cadence_state.get("last_posted_key")

    if cadence == "hourly":
        period_key = now_kl.strftime("%Y-%m-%d-%H")
        if force:
            return True, period_key
        if last_posted_key is None:
            cadence_state["last_posted_key"] = period_key
            next_h = (now_kl + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
            logger.info(f"Hourly Top 10 SUO Radar armed! Next trigger at: {next_h.strftime('%I:00 %p')} GMT+8.")
            return False, period_key
        return (last_posted_key != period_key), period_key

    elif cadence == "daily":
        period_key = now_kl.strftime("%Y-%m-%d")
        if force:
            return True, period_key
        return (now_kl.hour == 0 and last_posted_key != period_key), period_key

    elif cadence == "weekly":
        period_key = now_kl.strftime("%Y-W%W")
        if force:
            return True, period_key
        return (now_kl.weekday() == 0 and now_kl.hour == 0 and last_posted_key != period_key), period_key

    elif cadence == "monthly":
        period_key = now_kl.strftime("%Y-%m")
        if force:
            return True, period_key
        tomorrow = now_kl + timedelta(days=1)
        is_last_day_of_month = tomorrow.month != now_kl.month
        return (is_last_day_of_month and now_kl.hour == 0 and last_posted_key != period_key), period_key

    return False, ""


def check_steam_top10_cadence(
    state: dict,
    cadence: str = "hourly",
    force: bool = False,
    suo_items: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Checks, calculates deltas against MongoDB SUO baseline, and renders Top 10 SUO Downloads for a cadence.
    """
    now_kl = datetime.now(KL_TZ)
    is_due, period_key = is_cadence_due(cadence, state, now_kl, force=force)
    if not is_due:
        return None

    cadence_info = CADENCES.get(cadence, CADENCES["hourly"])
    logger.info(f"⏰ Triggering {cadence_info['name']} for period {period_key} (KL Time: {now_kl.strftime('%I:%M %p')})...")

    previous_snapshot = load_previous_suo_snapshot(cadence, period_key, state)
    dl_baseline = load_suo_download_baseline(cadence, period_key)

    games, suo_stats, raw_suo_items = fetch_top10_suo_games(
        cadence=cadence,
        dl_baseline=dl_baseline,
        suo_items=suo_items,
    )
    if not games:
        logger.warning(f"No SUO Top 10 games available for cadence '{cadence}'.")
        return None

    # Calculate ranking movement vs prior period Top 10
    for idx, g in enumerate(games[:10]):
        aid = str(g["appid"])
        curr_rank = idx + 1
        prev_info = previous_snapshot.get(aid)
        if not previous_snapshot or prev_info is None:
            g["rank_trend"], g["rank_delta"], g["rank_str"] = "NEW", 0, "NEW"
        else:
            prev_rank = prev_info.get("rank")
            if prev_rank is None:
                g["rank_trend"], g["rank_delta"], g["rank_str"] = "NEW", 0, "NEW"
            elif prev_rank > curr_rank:
                diff = prev_rank - curr_rank
                g["rank_trend"], g["rank_delta"], g["rank_str"] = "UP", diff, f"▲ +{diff}"
            elif prev_rank < curr_rank:
                diff = curr_rank - prev_rank
                g["rank_trend"], g["rank_delta"], g["rank_str"] = "DOWN", diff, f"▼ -{diff}"
            else:
                g["rank_trend"], g["rank_delta"], g["rank_str"] = "STILL", 0, "▬ STILL"

    poster_filename = f"{cadence_info['filename_prefix']}_{period_key}.png"
    assets_dir = os.path.join(os.path.dirname(__file__), "assets", "steam_top10")
    poster_path = os.path.join(assets_dir, poster_filename)

    render_steam_top10_poster(games, poster_path, suo_stats=suo_stats, cadence=cadence)

    save_suo_snapshot(cadence, period_key, games, suo_stats)
    save_suo_download_baseline(cadence, period_key, raw_suo_items)

    cadence_state = state.setdefault("suo_top10_cadences", {}).setdefault(cadence, {})
    prev_posted_key = cadence_state.get("last_posted_key")
    cadence_state["previous_ranks"] = {str(g["appid"]): idx + 1 for idx, g in enumerate(games[:10])}
    cadence_state["previous_downloads"] = {str(g["appid"]): int(g.get("downloads", 0)) for g in games[:10]}
    cadence_state["last_posted_key"] = period_key
    cadence_state["last_posted_date"] = now_kl.strftime("%Y-%m-%d")

    if cadence == "hourly":
        state.setdefault("steam_top10_radar", {})["last_posted_hour"] = period_key
        state["steam_top10_radar"]["previous_ranks"] = cadence_state["previous_ranks"]

    return {
        "cadence": cadence,
        "cadence_name": cadence_info["name"],
        "date_key": period_key,
        "prev_posted_key": prev_posted_key,
        "date_display": now_kl.strftime("%A, %b %d, %Y — %I:00 %p GMT+8"),
        "games": games,
        "total_suo_count": suo_stats.get("total_games", 33000),
        "suo_stats": suo_stats,
        "poster_path": poster_path,
    }


def check_all_due_steam_top10_radars(state: dict, force_cadence: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Evaluates all 4 cadences (hourly, daily @ 12am, weekly @ Mon 12am, monthly @ month-end 12am)
    using a SINGLE shared SUO catalog fetch per cycle.
    """
    now_kl = datetime.now(KL_TZ)
    cadences_to_run = [force_cadence] if force_cadence else [
        cad for cad in ("hourly", "daily", "weekly", "monthly")
        if is_cadence_due(cad, state, now_kl, force=False)[0]
    ]
    if not cadences_to_run:
        return []

    # Fetch the full SUO catalog ONCE and share across all due cadences
    shared_suo_items = external_monitors.fetch_suo_catalog(limit=0)
    if not shared_suo_items:
        logger.warning("Could not fetch SUO catalog for due Top 10 radars.")
        return []

    due_radars = []
    for cad in cadences_to_run:
        res = check_steam_top10_cadence(
            state,
            cadence=cad,
            force=bool(force_cadence),
            suo_items=shared_suo_items,
        )
        if res:
            due_radars.append(res)
    return due_radars


def check_steam_top10_radar(state: dict, force: bool = False, cadence: str = "hourly", **kwargs) -> Optional[Dict[str, Any]]:
    """Backwards-compatible entrypoint for a specific cadence."""
    return check_steam_top10_cadence(state, cadence=cadence, force=force)


def create_steam_top10_radar_embed(data: Dict[str, Any]):
    """Builds a Discord Embed for the SUO Top 10 Downloads post tailored by cadence."""
    import discord
    cadence = data.get("cadence", "hourly")
    cadence_info = CADENCES.get(cadence, CADENCES["hourly"])

    date_display = data.get("date_display", "")
    suo_stats = data.get("suo_stats") or {}
    total_count = suo_stats.get("total_games", data.get("total_suo_count", 33000))
    total_tb = suo_stats.get("total_tb", 187.65)
    total_gb = suo_stats.get("total_gb", 192153.0)
    online_count = suo_stats.get("online_count", 407)
    bypass_count = suo_stats.get("bypass_count", 208)

    embed = discord.Embed(
        title=cadence_info["discord_title"],
        description=(
            f"Top 10 most downloaded pre-installed games ranked strictly from "
            f"**[SteamUnlock Wannabe](https://steamunlockonennabe.click/)** download telemetry!\n"
            f"📅 *{cadence_info['name']} Update: {date_display} (GMT+8)*"
        ),
        color=cadence_info["embed_color"],
    )

    hud_table = (
        "```yaml\n"
        f"📚 Total Games in Catalog : {total_count:,} Games\n"
        f"💾 Total Storage Size     : {total_tb:,.2f} Terabytes (~{int(total_gb):,} GB)\n"
        f"🌐 Online Ready Titles    : {online_count:,} Games Supported\n"
        f"⚡ Bypass / Hypervisor    : {bypass_count:,} Games Supported\n"
        f"🍃 MongoDB Persistence    : Live SUO Download Baselines\n"
        "```"
    )
    embed.add_field(name="📊 Platform Archive Statistics", value=hud_table, inline=False)

    # Compact Deep-Links field for Top 10 games (safely <= 980 chars)
    games = data.get("games") or []
    if games:
        link_lines = []
        total_len = 0
        for idx, g in enumerate(games[:10], 1):
            g_name = str(g.get("name", "Game"))[:30]
            g_url = g.get("store_url") or "https://steamunlockonennabe.click/"
            dls = int(g.get("downloads", 0) or 0)
            delta = int(g.get("delta_dl", 0) or 0)
            stat = f"+{delta:,} ({dls:,})" if delta > 0 else f"{dls:,} DLs"
            line = f"**#{idx}** [{g_name}]({g_url}) — `{stat}`"
            if total_len + len(line) + 1 > 920:
                break
            link_lines.append(line)
            total_len += len(line) + 1
        link_lines.append("🌐 **[Browse Full SUO Catalog](https://steamunlockonennabe.click/)**")
        embed.add_field(
            name="🔗 Top 10 Quick Links",
            value="\n".join(link_lines),
            inline=False,
        )

    embed.set_footer(
        text=f"{cadence_info['badge_suo']} • {total_count:,}+ Games in Catalog • GMT+8",
        icon_url="https://raw.githubusercontent.com/mirzaarsyad74-cmyk/discord/main/assets/icons/suo_icon.png",
    )

    return embed
