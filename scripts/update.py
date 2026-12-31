"""Refreshes site/data/deals.json with today's Steam prices (Canada) and banner links.

Runs once a day on GitHub Actions. Uses only the Python standard library.
"""
import collections
import datetime as dt
import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "site/data/deals.json"
EXTRA = ROOT / "watch.txt"
COUNTRY = "CA"
TOP = 200          # how many of Steam's most popular deals to follow
KEEP = 600         # most games to remember in total, so price history survives
IMAGES = "https://shared.fastly.steamstatic.com/store_item_assets/"


def fetch(url):
    """Get JSON, retrying a few times if Steam is busy."""
    for wait in (5, 20, 60, None):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (steam-sale-tracker)"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.load(r)
        except (OSError, ValueError) as e:
            if wait is None:
                raise
            print(f"retrying in {wait}s: {e}")
            time.sleep(wait)


def top_sellers():
    """App numbers of the most popular games on sale, and how many are on sale in total."""
    ids, total = [], 0
    for start in range(0, TOP, 100):
        page = fetch("https://store.steampowered.com/search/results/?" + urllib.parse.urlencode(dict(
            query="", start=start, count=100, specials=1, filter="topsellers", category1=998,
            cc=COUNTRY.lower(), l="english", infinite=1)))
        ids += re.findall(r'data-ds-appid="(\d+)"', page["results_html"])
        total = page.get("total_count") or total
        time.sleep(1)
    return list(dict.fromkeys(ids)), total


def details(ids):
    """Name, price, discount and image links for each game."""
    items = {}
    for i in range(0, len(ids), 50):
        query = dict(ids=[{"appid": int(x)} for x in ids[i:i + 50]],
                     context=dict(language="english", country_code=COUNTRY),
                     data_request=dict(include_assets=True, include_release=True))
        res = fetch("https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?"
                    + urllib.parse.urlencode({"input_json": json.dumps(query)}))
        items.update({str(x["id"]): x for x in res["response"].get("store_items", [])})
        time.sleep(1)
    return items


def game(item, old, today):
    """One tracked game, or None when it is free, hidden or only sold in a bundle."""
    buy = item.get("best_purchase_option") or {}
    if item.get("success") != 1 or not buy.get("final_price_in_cents") or buy.get("included_game_count", 1) > 1:
        return None
    if not buy.get("formatted_final_price", "").startswith(("C$", "CDN$")):
        sys.exit("Steam didn't answer in Canadian dollars, so nothing was changed.")
    now = int(buy["final_price_in_cents"])
    was = int(buy.get("original_price_in_cents") or now)
    pct = int(buy.get("discount_pct") or 0)
    if not pct:
        was = now
    g = dict(id=str(item["id"]), name=re.sub("[™®©]", "", item["name"]).strip(), pct=pct, was=was, now=now)

    ends = [d["discount_end_date"] for d in buy.get("active_discounts", []) if d.get("discount_end_date")]
    if pct and ends:
        g["ends"] = min(ends)
    released = (item.get("release") or {}).get("steam_release_date")
    if released:
        g["year"] = dt.datetime.fromtimestamp(released, dt.timezone.utc).year

    assets = item.get("assets") or {}
    if assets.get("asset_url_format"):
        link = lambda name: IMAGES + assets["asset_url_format"].replace("${FILENAME}", name)
        if assets.get("header"):
            g["art"] = link(assets["header"])
        wide = assets.get("library_hero") or assets.get("main_capsule")
        if wide:
            g["wide"] = link(wide)

    # Price history: a new entry only on the days the price changes.
    history = [h for h in old.get("h", []) if h[0] != today]
    if not history or history[-1][1] != now:
        history.append([today, now])
    g["h"] = history
    return g


def main():
    clock = dt.datetime.now(dt.timezone.utc)
    today = (clock - dt.timedelta(hours=5)).date().isoformat()  # the Toronto day at the time this runs
    before = json.loads(DATA.read_text("utf-8")) if DATA.exists() else {"games": []}
    known = {g["id"]: g for g in before["games"]}
    extra = re.findall(r"^\s*(?:https?://store\.steampowered\.com/app/)?(\d+)", EXTRA.read_text("utf-8"), re.M)

    popular, total = top_sellers()
    if len(popular) < 50:
        sys.exit(f"Steam listed only {len(popular)} deals, so nothing was changed.")
    ids = list(dict.fromkeys(popular + extra + list(known)))[:KEEP]
    items = details(ids)
    games = [g for i in ids if i in items and (g := game(items[i], known.get(i, {}), today))]
    if len(games) < 50:
        sys.exit(f"Only {len(games)} prices could be read, so nothing was changed.")

    # When a large share of deals end at the same moment, that is the end of a store-wide sale.
    ends = collections.Counter(g["ends"] for g in games if g.get("ends"))
    common, count = ends.most_common(1)[0] if ends else (0, 0)
    out = dict(date=today, checkedAt=clock.isoformat(timespec="seconds"), totalOnSale=total,
               saleEnds=common if count > len(games) * 0.3 else 0, games=games)
    DATA.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), "utf-8")
    print(f"Saved {len(games)} games, {sum(g['pct'] > 0 for g in games)} on sale, "
          f"{sum('art' in g for g in games)} with banners.")


if __name__ == "__main__":
    main()
