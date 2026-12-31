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

import details as game_pages

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "site/data/deals.json"
EXTRA = ROOT / "watch.txt"
COUNTRY = "CA"
POPULAR = 12000    # how many best-selling games to include even when they aren't on sale
FEATURED = 400     # most popular deals: these also get wide artwork and tall covers
KEEP = 20000       # most games to remember in total, so price history survives
FIELDS = ("id", "name", "pct", "was", "now", "ends", "year", "art", "wide", "h", "cover")  # the order of each saved row


def fetch(url):
    """Get JSON, retrying a few times if Steam is busy."""
    for wait in (5, 30, 90, 180, None):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (steam-sale-tracker)"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.load(r)
        except (OSError, ValueError) as e:
            if wait is None:
                raise
            print(f"retrying in {wait}s: {e}")
            time.sleep(wait)


def best_sellers(limit, on_sale):
    """App numbers of the best-selling games, most popular first, and how many there are."""
    ids, total, start = [], limit, 0
    while start < min(limit, total):
        query = dict(query="", start=start, count=100, filter="topsellers", category1=998,
                     cc=COUNTRY.lower(), l="english", infinite=1)
        if on_sale:
            query["specials"] = 1
        try:
            page = fetch("https://store.steampowered.com/search/results/?" + urllib.parse.urlencode(query))
        except (OSError, ValueError) as e:
            print(f"stopped the list at {start}: {e}")  # games already known are still updated
            break
        found = re.findall(r'data-ds-appid="(\d+)"', page["results_html"])
        if not found:
            break
        ids += found
        total = page.get("total_count") or total
        start += 100
        time.sleep(1.2)
    return list(dict.fromkeys(ids)), total


def details(ids, country=COUNTRY, **wanted):
    """What Steam knows about each game."""
    items = {}
    for i in range(0, len(ids), 50):
        query = dict(ids=[{"appid": int(x)} for x in ids[i:i + 50]],
                     context=dict(language="english", country_code=country),
                     data_request=wanted)
        try:
            res = fetch("https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?"
                        + urllib.parse.urlencode({"input_json": json.dumps(query)}))
        except (OSError, ValueError) as e:
            print(f"skipped 50 games: {e}")
            continue
        items.update({str(x["id"]): x for x in res["response"].get("store_items", [])})
        time.sleep(0.6)
    return items


def alone(option):
    """True when this way to buy the game contains only the game."""
    return bool(option.get("packageid") and option.get("final_price_in_cents")) and option.get("included_game_count", 1) <= 1


def choose(item):
    """The price of the game by itself, or None. Steam's own pick can be a bundle."""
    best = item.get("best_purchase_option") or {}
    if alone(best):
        return best
    single = [o for o in item.get("purchase_options", []) if alone(o)]
    named = [o for o in single if o.get("purchase_option_name") == item.get("name")]
    return min(named or single, key=lambda o: int(o["final_price_in_cents"]), default=None)


def game(item, old, today):
    """One tracked game, or None when Steam doesn't sell it on its own."""
    if item.get("success") != 1 or not item.get("name"):
        return None
    if item.get("is_free"):
        buy = {"final_price_in_cents": 0}
    elif buy := choose(item):
        if not buy.get("formatted_final_price", "").startswith(("C$", "CDN$")):
            sys.exit("Steam didn't answer in Canadian dollars, so nothing was changed.")
    else:
        return None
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

    # Image names only: the page adds the address of Steam's image server.
    assets = item.get("assets") or {}
    if assets.get("asset_url_format", "").startswith(f"steam/apps/{item['id']}/"):
        g["art"] = assets.get("header", "")
        g["wide"] = assets.get("library_hero") or assets.get("main_capsule") or ""
        g["cover"] = assets.get("library_capsule_2x") or assets.get("library_capsule") or ""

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
    known = {}
    for g in before["games"]:
        g = g if isinstance(g, dict) else dict(zip(FIELDS, g))
        known[g["id"]] = g
    extra = re.findall(r"^\s*(?:https?://store\.steampowered\.com/app/)?(\d+)", EXTRA.read_text("utf-8"), re.M)

    deals, total = best_sellers(100_000, on_sale=True)
    if len(deals) < 50:
        sys.exit(f"Steam listed only {len(deals)} deals, so nothing was changed.")
    popular, _ = best_sellers(POPULAR, on_sale=False)
    print(f"Found {len(deals)} deals and {len(popular)} best sellers.")
    ids = list(dict.fromkeys(deals + extra + popular + list(known)))[:KEEP]

    items = details(ids, **game_pages.WANTED)

    games = []
    for i in ids:
        g = game(items[i], known.get(i, {}), today) if i in items else None
        if g:
            games.append(g)
    if len(games) < max(50, len(known) * 0.7):
        sys.exit(f"Only {len(games)} prices could be read, so nothing was changed.")

    try:
        game_pages.write(games, items, today, popular, details, choose)
    except Exception as e:  # prices matter most: publish them even if the extra details fail
        print(f"::warning::Game pages could not be refreshed: {e!r}")

    # When a large share of deals end at the same moment, that is the end of a store-wide sale.
    ends = collections.Counter(g["ends"] for g in games if g.get("ends"))
    common, count = ends.most_common(1)[0] if ends else (0, 0)
    out = dict(date=today, checkedAt=clock.isoformat(timespec="seconds"), totalOnSale=total,
               saleEnds=common if count > sum(g["pct"] > 0 for g in games) * 0.3 else 0)
    rows = []
    for n, g in enumerate(games):
        if n >= FEATURED:
            g.pop("wide", None)
            g.pop("cover", None)
        rows.append(json.dumps([g.get(f, 0) for f in FIELDS], ensure_ascii=False, separators=(",", ":")))
    # One game per line keeps each day's change small in the repository.
    DATA.write_text(json.dumps(out)[:-1] + ',"games":[\n' + ",\n".join(rows) + "\n]}\n", "utf-8")
    print(f"Saved {len(games)} games, {sum(g['pct'] > 0 for g in games)} on sale, "
          f"{sum(bool(g.get('art')) for g in games)} with banners, {DATA.stat().st_size // 1024} KB.")


if __name__ == "__main__":
    main()
