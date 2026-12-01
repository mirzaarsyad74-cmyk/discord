"""
Unified Auto-Proxy & Resilient HTTP Client (Deep Module).

Centralizes all direct, TLS-impersonated (curl_cffi), configured-proxy, and
free rotating auto-proxy failover logic behind a tiny interface so no monitor
module has to duplicate retry loops or keep hitting dead proxy lists.
"""
import os
import re
import json
import time
import logging
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse
import requests
import urllib3

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logger = logging.getLogger("proxy_manager")

STANDARD_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
STANDARD_HEADERS = {
    "User-Agent": STANDARD_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

_IP_PORT_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}:\d{1,5}$")
_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")

_lock = threading.RLock()
_proxy_pool: List[str] = []
_pool_fetched_at: float = 0.0
_working_proxy_by_host: Dict[str, str] = {}
_direct_blocked_hosts: Dict[str, float] = {}

_POOL_TTL_SECONDS = 300
_DIRECT_BLOCK_COOLDOWN_SECONDS = 1800  # Skip dead/blocked direct routes for 30 min


def _load_runtime_proxy_settings() -> Tuple[Optional[str], bool]:
    """Reads custom proxy URL and auto_proxy_enabled from env or config.json."""
    custom_proxy = (
        os.getenv("CUSTOM_PROXY", "").strip()
        or os.getenv("REDDIT_PROXY", "").strip()
        or os.getenv("HTTP_PROXY", "").strip()
    )
    auto_enabled = True

    if os.path.exists(_CONFIG_PATH):
        try:
            with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if not custom_proxy:
                custom_proxy = (
                    cfg.get("custom_proxy", "").strip()
                    or cfg.get("reddit_proxy", "").strip()
                )
            if "auto_proxy_enabled" in cfg:
                auto_enabled = bool(cfg.get("auto_proxy_enabled", True))
        except Exception:
            pass

    return (custom_proxy or None), auto_enabled


def _normalize_proxy_url(proxy_str: str) -> str:
    p = str(proxy_str or "").strip()
    if not p:
        return ""
    if "://" in p:
        return p
    return f"http://{p}"


def _host_key(url: str) -> str:
    try:
        return (urlparse(url).netloc or "").lower()
    except Exception:
        return ""


def _is_direct_blocked(host: str) -> bool:
    if not host:
        return False
    with _lock:
        ts = _direct_blocked_hosts.get(host)
        if ts is None:
            return False
        if time.time() - ts > _DIRECT_BLOCK_COOLDOWN_SECONDS:
            _direct_blocked_hosts.pop(host, None)
            return False
        return True


def _mark_direct_blocked(host: str):
    if not host:
        return
    with _lock:
        _direct_blocked_hosts[host] = time.time()


def _clear_direct_blocked(host: str):
    if not host:
        return
    with _lock:
        _direct_blocked_hosts.pop(host, None)


def _refresh_proxy_pool(force: bool = False) -> List[str]:
    """Fetches validated ip:port candidates from ProxyScrape + GeoNode."""
    global _proxy_pool, _pool_fetched_at
    now = time.time()
    with _lock:
        if not force and len(_proxy_pool) >= 3 and (now - _pool_fetched_at < _POOL_TTL_SECONDS):
            return list(_proxy_pool)

    candidates: List[str] = []
    seen = set()

    # Source 1: ProxyScrape (SSL-capable + general HTTP)
    for ps_url in (
        "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=2500&country=all&ssl=yes&anonymity=elite",
        "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=3000&country=all&ssl=all",
    ):
        try:
            res = requests.get(ps_url, timeout=4)
            if res.status_code == 200:
                for line in res.text.splitlines():
                    p = line.strip()
                    if _IP_PORT_RE.match(p) and p not in seen:
                        seen.add(p)
                        candidates.append(p)
        except Exception:
            pass

    # Source 2: GeoNode HTTP/HTTPS list
    try:
        gn_url = (
            "https://proxylist.geonode.com/api/proxy-list"
            "?limit=30&page=1&sort_by=lastChecked&sort_type=desc&protocols=http%2Chttps"
        )
        res = requests.get(gn_url, timeout=4)
        if res.status_code == 200:
            for row in res.json().get("data", []):
                ip = str(row.get("ip", "")).strip()
                port = str(row.get("port", "")).strip()
                hp = f"{ip}:{port}"
                if _IP_PORT_RE.match(hp) and hp not in seen:
                    seen.add(hp)
                    candidates.append(hp)
    except Exception:
        pass

    with _lock:
        if candidates:
            _proxy_pool = candidates[:80]
            _pool_fetched_at = now
        return list(_proxy_pool)


def _evict_proxy(proxy_addr: str):
    """Immediately removes a dead proxy so it isn't retried for 5 minutes."""
    if not proxy_addr:
        return
    with _lock:
        if proxy_addr in _proxy_pool:
            _proxy_pool.remove(proxy_addr)
        for h, p in list(_working_proxy_by_host.items()):
            if p == proxy_addr:
                _working_proxy_by_host.pop(h, None)


def _single_get_text(
    url: str,
    headers: Dict[str, str],
    timeout: int,
    proxy_url: Optional[str] = None,
    verify_ssl: bool = True,
    use_cffi: bool = True,
    require_valid: Optional[Callable[[str], bool]] = None,
) -> Tuple[Optional[str], int]:
    """Performs one HTTP GET (preferring curl_cffi TLS impersonation if enabled)."""
    proxies_dict = {"http": proxy_url, "https": proxy_url} if proxy_url else None
    last_status = 0

    if use_cffi and cffi_requests is not None:
        try:
            kwargs: Dict[str, Any] = {
                "headers": headers,
                "impersonate": "chrome120",
                "timeout": timeout,
                "verify": verify_ssl,
            }
            if proxies_dict:
                kwargs["proxies"] = proxies_dict
            res = cffi_requests.get(url, **kwargs)
            last_status = res.status_code
            if res.status_code == 200:
                text = res.text
                if require_valid is None or require_valid(text):
                    return text, 200
        except Exception:
            pass

    try:
        res = requests.get(
            url,
            headers=headers,
            proxies=proxies_dict,
            timeout=timeout,
            verify=verify_ssl,
        )
        last_status = res.status_code
        if res.status_code == 200:
            text = res.text
            if require_valid is None or require_valid(text):
                return text, 200
    except Exception:
        pass

    return None, last_status


def fetch_text(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 8,
    require_valid: Optional[Callable[[str], bool]] = None,
    allow_proxy: bool = True,
    verify_ssl: bool = True,
    silent_fail: bool = False,
) -> Optional[str]:
    """
    Fetches text content with resilient multi-layer failover:
    1. Custom user proxy (if configured)
    2. Direct request (curl_cffi Chrome TLS + requests), skipped for 30 min if negative-cached
    3. Sticky working proxy for the target host
    4. Auto-rotating free proxy pool with instant dead-proxy eviction
    """
    req_headers = dict(STANDARD_HEADERS)
    if headers:
        req_headers.update(headers)

    host = _host_key(url)
    custom_proxy, auto_enabled = _load_runtime_proxy_settings()

    # 1. Custom configured proxy (always prioritized if provided)
    if custom_proxy and allow_proxy:
        p_norm = _normalize_proxy_url(custom_proxy)
        text, _ = _single_get_text(
            url, req_headers, timeout, proxy_url=p_norm, verify_ssl=verify_ssl, require_valid=require_valid
        )
        if text is not None:
            return text

    # 2. Direct connection (unless recently flagged datacenter-blocked)
    if not _is_direct_blocked(host):
        text, status = _single_get_text(
            url, req_headers, timeout, proxy_url=None, verify_ssl=verify_ssl, require_valid=require_valid
        )
        if text is not None:
            _clear_direct_blocked(host)
            return text
        if allow_proxy and status in (0, 403, 429, 503):
            _mark_direct_blocked(host)
            logger.debug(f"Direct fetch blocked/unreachable for {host} (HTTP {status}); failing over to proxy.")

    if not allow_proxy or not auto_enabled:
        if not silent_fail:
            logger.warning(f"Could not fetch {url} (direct failed and auto-proxy disabled).")
        return None

    # 3. Sticky working proxy for this host
    with _lock:
        sticky = _working_proxy_by_host.get(host)
    if sticky:
        p_norm = _normalize_proxy_url(sticky)
        text, _ = _single_get_text(
            url, req_headers, min(timeout, 6), proxy_url=p_norm, verify_ssl=False, require_valid=require_valid
        )
        if text is not None:
            return text
        _evict_proxy(sticky)

    # 4. Auto-rotating proxy pool with dead-proxy eviction
    pool = _refresh_proxy_pool()
    for candidate in pool[:10]:
        p_norm = _normalize_proxy_url(candidate)
        text, _ = _single_get_text(
            url, req_headers, 5, proxy_url=p_norm, verify_ssl=False, require_valid=require_valid
        )
        if text is not None:
            with _lock:
                _working_proxy_by_host[host] = candidate
            logger.info(f"Bypassed block on {host} via auto-proxy ({candidate})")
            return text
        _evict_proxy(candidate)

    # Last-chance direct retry if negative cache was active
    if _is_direct_blocked(host):
        text, _ = _single_get_text(
            url, req_headers, timeout, proxy_url=None, verify_ssl=verify_ssl, require_valid=require_valid
        )
        if text is not None:
            _clear_direct_blocked(host)
            return text

    if not silent_fail:
        logger.warning(f"Could not reach {url} after direct and auto-proxy failover.")
    return None


def fetch_json(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 8,
    allow_proxy: bool = True,
    silent_fail: bool = True,
) -> Optional[Any]:
    """Fetches and parses JSON with full auto-proxy failover."""
    req_headers = {"Accept": "application/json, text/plain, */*"}
    if headers:
        req_headers.update(headers)

    def _is_valid_json(text: str) -> bool:
        stripped = (text or "").lstrip()
        if not (stripped.startswith("{") or stripped.startswith("[")):
            return False
        try:
            json.loads(stripped)
            return True
        except Exception:
            return False

    raw = fetch_text(
        url,
        headers=req_headers,
        timeout=timeout,
        require_valid=_is_valid_json,
        allow_proxy=allow_proxy,
        silent_fail=silent_fail,
    )
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def fetch_stream_json_array(
    endpoints: List[Tuple[str, Dict[str, str], bool]],
    limit: int = 150,
    timeout: int = 4,
    allow_proxy: bool = True,
) -> List[Dict[str, Any]]:
    """
    Streaming chunk reader for huge JSON array feeds (such as SUO's 10.6 MB catalog).
    Negative-caches blocked direct hosts so subsequent 60s polls skip straight to proxy.
    """
    target_bytes = (limit * 450) if (limit and limit > 0) else 0

    def parse_stream_response(response) -> Optional[List[Dict[str, Any]]]:
        try:
            chunks = []
            total_read = 0
            for chunk in response.iter_content(chunk_size=8192, decode_unicode=True):
                if chunk:
                    chunks.append(chunk)
                    total_read += len(chunk)
                    if target_bytes > 0 and total_read >= target_bytes:
                        break
            raw_text = "".join(chunks).strip()
            if not raw_text.startswith("["):
                return None
            if raw_text.endswith("]"):
                parsed = json.loads(raw_text)
                if isinstance(parsed, list) and len(parsed) > 0:
                    return parsed
            last_brace = raw_text.rfind("}")
            if last_brace == -1:
                return None
            parsed = json.loads(raw_text[: last_brace + 1] + "]")
            if isinstance(parsed, list) and len(parsed) > 0:
                return parsed
        except Exception:
            return None
        return None

    primary_url = endpoints[0][0]
    primary_headers = endpoints[0][1]
    primary_host = _host_key(primary_url)
    custom_proxy, auto_enabled = _load_runtime_proxy_settings()

    # 1. Custom proxy (if configured)
    if custom_proxy and allow_proxy:
        p_norm = _normalize_proxy_url(custom_proxy)
        try:
            with requests.get(
                primary_url,
                headers=primary_headers,
                proxies={"http": p_norm, "https": p_norm},
                stream=True,
                timeout=max(timeout, 5),
            ) as r:
                if r.status_code == 200:
                    data = parse_stream_response(r)
                    if data:
                        return data
        except Exception:
            pass

    # 2. Direct endpoints (skipped while negative-cached as datacenter-blocked)
    if not _is_direct_blocked(primary_host):
        all_direct_failed = True
        for url, hdrs, verify_ssl in endpoints:
            try:
                with requests.get(url, headers=hdrs, stream=True, verify=verify_ssl, timeout=timeout) as r:
                    if r.status_code == 200:
                        data = parse_stream_response(r)
                        if data:
                            _clear_direct_blocked(primary_host)
                            return data
            except Exception:
                continue
        if all_direct_failed and allow_proxy:
            _mark_direct_blocked(primary_host)
            logger.debug(f"Direct SUO stream blocked on {primary_host}; caching failover route.")

    if not allow_proxy or not auto_enabled:
        return []

    # 3. Sticky working proxy for SUO
    with _lock:
        sticky = _working_proxy_by_host.get(primary_host)
    if sticky:
        p_norm = _normalize_proxy_url(sticky)
        try:
            with requests.get(
                primary_url,
                headers=primary_headers,
                proxies={"http": p_norm, "https": p_norm},
                stream=True,
                timeout=5,
            ) as r:
                if r.status_code == 200:
                    data = parse_stream_response(r)
                    if data:
                        return data
        except Exception:
            _evict_proxy(sticky)

    # 4. Rotating proxy pool
    pool = _refresh_proxy_pool()
    for candidate in pool[:10]:
        p_norm = _normalize_proxy_url(candidate)
        try:
            with requests.get(
                primary_url,
                headers=primary_headers,
                proxies={"http": p_norm, "https": p_norm},
                stream=True,
                timeout=5,
            ) as r:
                if r.status_code == 200:
                    data = parse_stream_response(r)
                    if data:
                        with _lock:
                            _working_proxy_by_host[primary_host] = candidate
                        logger.info(f"Bypassed {primary_host} firewall block via auto-proxy ({candidate})")
                        return data
        except Exception:
            _evict_proxy(candidate)

    # Final direct retry fallback if proxies all failed
    if _is_direct_blocked(primary_host):
        for url, hdrs, verify_ssl in endpoints:
            try:
                with requests.get(url, headers=hdrs, stream=True, verify=verify_ssl, timeout=timeout) as r:
                    if r.status_code == 200:
                        data = parse_stream_response(r)
                        if data:
                            _clear_direct_blocked(primary_host)
                            return data
            except Exception:
                continue

    return []


def get_proxy_diagnostics() -> Dict[str, Any]:
    """Returns a redacted snapshot of proxy pool & block-bypass health."""
    custom_proxy, auto_enabled = _load_runtime_proxy_settings()
    with _lock:
        pool_count = len(_proxy_pool)
        blocked = [h for h in _direct_blocked_hosts.keys()]
        sticky = dict(_working_proxy_by_host)
    return {
        "auto_proxy_enabled": auto_enabled,
        "custom_proxy_configured": bool(custom_proxy),
        "cached_pool_size": pool_count,
        "direct_blocked_hosts": blocked,
        "active_proxy_routes": {h: p for h, p in sticky.items()},
    }
