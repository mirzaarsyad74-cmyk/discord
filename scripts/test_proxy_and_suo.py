import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import proxy_manager as pm
import external_monitors as em
import steam_top10_radar as top10


def main():
    print("=== 1. ProxyManager Pool & Fetch Tests ===")
    pool = pm._refresh_proxy_pool(force=True)
    print(f"Proxy pool size: {len(pool)}")
    assert len(pool) > 0, "Proxy pool should fetch candidates from ProxyScrape/GeoNode"

    # Negative cache & clear test
    pm._mark_direct_blocked("example.invalid")
    assert pm._is_direct_blocked("example.invalid") is True
    pm._clear_direct_blocked("example.invalid")
    assert pm._is_direct_blocked("example.invalid") is False
    print(f"Proxy diagnostics: {pm.get_proxy_diagnostics()}")

    # Test Reddit JSON & Denuvo & FreeWeekends & FLiNG
    cw_json = em.fetch_reddit_json("/r/CrackWatch/new.json?limit=5")
    assert cw_json and "data" in cw_json
    print("[PASS] fetch_reddit_json r/CrackWatch working!")

    gd_json = em.fetch_reddit_json("/r/GameDeals/new.json?limit=5")
    assert gd_json and "data" in gd_json
    print("[PASS] fetch_reddit_json r/GameDeals working!")

    fg_json = em.fetch_reddit_json("/r/FreeGamesOnSteam/new.json?limit=5")
    assert fg_json and "data" in fg_json
    print("[PASS] fetch_reddit_json r/FreeGamesOnSteam working!")

    tmp_state = {}
    _ = em.check_denuvo_status(tmp_state)
    _ = em.check_steam_free_weekends(tmp_state)
    _ = em.check_fling_feed(tmp_state)
    print(f"[PASS] Denuvo, Free Weekends, FLiNG ran cleanly! FLiNG initialized: {len(tmp_state.get('flingtrainer', {}).get('known_trainers', {}))}")

    print("\n=== 2. Pure SUO Delta Ranking Verification ===")
    sample_items = em.fetch_suo_catalog(limit=0)
    assert len(sample_items) > 30000
    print(f"Fetched SUO catalog: {len(sample_items):,} items")

    # Simulate a prior baseline where two specific SUO games gained +50 and +25 downloads
    g1, g2 = sample_items[10], sample_items[20]
    g1_id, g2_id = str(g1["appid"]), str(g2["appid"])
    fake_baseline = {
        str(it["appid"]): int(it.get("downloads", 0) or 0)
        for it in sample_items
        if it.get("appid")
    }
    fake_baseline[g1_id] = max(0, int(g1.get("downloads", 0) or 0) - 50)
    fake_baseline[g2_id] = max(0, int(g2.get("downloads", 0) or 0) - 25)
    # Give g1/g2 synthetic higher curr downloads in a copy to test regardless of zero-download items
    test_items = [dict(it) for it in sample_items[:200]]
    test_items[10]["downloads"] = fake_baseline.get(g1_id, 0) + 50
    test_items[20]["downloads"] = fake_baseline.get(g2_id, 0) + 25
    ranked, _, _ = top10.fetch_top10_suo_games(cadence="hourly", dl_baseline=fake_baseline, suo_items=test_items)
    assert ranked[0]["appid"] == g1_id and ranked[0]["delta_dl"] == 50
    assert ranked[1]["appid"] == g2_id and ranked[1]["delta_dl"] == 25
    assert "concurrent" not in ranked[0], "Steam concurrent player counts must NOT be in SUO Top 10!"
    print(f"[PASS] Pure SUO delta ranking verified: #1={ranked[0]['name']} (+{ranked[0]['delta_dl']}), #2={ranked[1]['name']} (+{ranked[1]['delta_dl']})")

    print("\n=== 3. Render Live SUO Posters & Verify MongoDB Baselines ===")
    test_state = {}
    for cad in ["hourly", "daily", "weekly", "monthly"]:
        res = top10.check_steam_top10_cadence(test_state, cadence=cad, force=True, suo_items=sample_items)
        assert res is not None
        assert os.path.exists(res["poster_path"])
        top_names = [(g["name"], g["downloads"], g["delta_dl"]) for g in res["games"][:3]]
        print(f"  [{cad.upper()}] Top 3 (SUO): {top_names}")
        embed = top10.create_steam_top10_radar_embed(res)
        assert "SteamUnlock Wannabe" in embed.description

    bl_col = top10.get_mongo_snapshots_collection("suo_dl_baselines")
    assert bl_col is not None
    for cad in ["hourly", "daily", "weekly", "monthly"]:
        bdoc = bl_col.find_one({"cadence": cad})
        assert bdoc and len(bdoc.get("downloads", {})) > 1000
        print(f"  [PASS] MongoDB suo_dl_baselines[{cad}]: {len(bdoc['downloads']):,} active games saved (period={bdoc['period_key']})")

    print("\nALL VERIFICATION TESTS PASSED!")


if __name__ == "__main__":
    main()
