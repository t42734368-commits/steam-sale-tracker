"""Writes one small file per game with everything the game page shows."""
import collections
import concurrent.futures
import datetime as dt
import html
import json
import pathlib
import re
import time
import urllib.request
import urllib.robotparser

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "site/data/info"        # rebuilt on every price update, so not kept in the repository
PLAYERS = ROOT / "data/players.json"  # one player count a day, kept so the chart can grow
PAST = ROOT / "data/past-players.json"  # player numbers from before this site existed, by Steam Charts
EXTRAS = ROOT / "data/extras.json"    # system requirements and so on, which rarely change

COUNT_PLAYERS = 1500  # most popular games that get a daily player count
GET_NEWS = 600        # and recent news
GET_REGIONS = 800     # and prices in other countries
NEW_EXTRAS = 180      # games per run that get system requirements (Steam limits how fast we may ask)
NEW_PAST = 400        # games per run that get past player numbers, once each
KEEP_DAYS = 365

REGIONS = {"US": "United States", "GB": "United Kingdom", "DE": "Germany", "AU": "Australia",
           "JP": "Japan", "BR": "Brazil", "IN": "India", "PL": "Poland"}
CURRENCY = {"US": "USD", "GB": "GBP", "DE": "EUR", "AU": "AUD", "JP": "JPY", "BR": "BRL", "IN": "INR", "PL": "PLN"}
LANGUAGES = ("English,German,French,Italian,Korean,Spanish (Spain),Chinese (Simplified),Chinese (Traditional),Russian,"
             "Thai,Japanese,Portuguese (Portugal),Polish,Danish,Dutch,Finnish,Norwegian,Swedish,Hungarian,Czech,Romanian,"
             "Turkish,Portuguese (Brazil),Bulgarian,Greek,Arabic,Ukrainian,Spanish (Latin America),Vietnamese").split(",")
API = "https://api.steampowered.com/"

WANTED = dict(include_assets=True, include_release=True, include_platforms=True, include_basic_info=True,
              include_reviews=True, include_tag_count=15, include_screenshots=True, include_supported_languages=True,
              include_all_purchase_options=True)


def quick(url):
    """Get a page once. Returns None when it fails, because these details are optional."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (steam-sale-tracker)"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read().decode("utf-8")
    except (OSError, ValueError):
        return None


def quick_json(url):
    try:
        return json.loads(quick(url) or "null")
    except ValueError:
        return None


def many(fn, ids):
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        return {i: x for i, x in zip(ids, pool.map(fn, ids)) if x is not None}


def load(path):
    return json.loads(path.read_text("utf-8")) if path.exists() else {}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = (json.dumps(k) + ":" + json.dumps(v, ensure_ascii=False, separators=(",", ":")) for k, v in data.items())
    path.write_text("{\n" + ",\n".join(rows) + "\n}\n", "utf-8")


def player_count(i):
    r = ((quick_json(API + f"ISteamUserStats/GetNumberOfCurrentPlayers/v1/?appid={i}") or {}).get("response") or {})
    return r.get("player_count") if r.get("result") == 1 else None


def past_players(ids, known, today):
    """Past average player numbers from steamcharts.com, asked for once per game and slowly."""
    site = "https://steamcharts.com"
    robots = urllib.robotparser.RobotFileParser(site + "/robots.txt")
    try:
        robots.read()
    except OSError:
        return 0
    recent = (dt.date.fromisoformat(today) - dt.timedelta(days=60)).isoformat()
    added = failures = 0
    for i in [i for i in ids if i not in known][:NEW_PAST]:
        page = f"{site}/app/{i}/chart-data.json"
        if not robots.can_fetch("steam-sale-tracker", page):
            print("Steam Charts doesn't allow this, so past player numbers were skipped.")
            break
        points = quick_json(page)
        time.sleep(1.2)
        if not isinstance(points, list):
            failures += 1
            if failures == 5 and not added:
                print("Steam Charts didn't answer, so past player numbers were skipped.")
                break
            continue
        # Old points are monthly averages. Recent ones come several a day, so they become daily averages.
        days = collections.defaultdict(list)
        for when, n in points:
            if n is not None:
                days[dt.datetime.fromtimestamp(when / 1000, dt.timezone.utc).date().isoformat()].append(n)
        daily = [[d, round(sum(v) / len(v))] for d, v in sorted(days.items()) if d < today]
        old = [p for p in daily if p[0] < recent]
        step = max(1, len(old) // 200)
        known[i] = old[::step] + [p for p in daily if p[0] >= recent]
        added += 1
    return added


def news(i):
    r = quick_json(API + f"ISteamNews/GetNewsForApp/v2/?appid={i}&count=6&maxlength=1&feeds=steam_community_announcements")
    found = ((r or {}).get("appnews") or {}).get("newsitems") or []
    return [[n["date"], n["title"], n["url"].replace(" ", "%20")] for n in found if n.get("url", "").startswith("https://")] or None


def text(value):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def requirements(block):
    """Turns Steam's HTML list into [label, value] pairs."""
    if not isinstance(block, dict):
        return {}
    out = {}
    for key in ("minimum", "recommended"):
        rows = []
        for li in re.findall(r"<li>(.*?)(?=<li>|</ul>|$)", block.get(key, ""), re.S):
            m = re.match(r"\s*<strong>(.*?)</strong>(.*)", li, re.S)
            label, value = (text(m[1]).rstrip(": *"), text(m[2])) if m else ("", text(li))
            if value:
                rows.append([label, value[:400]])
        if rows:
            out[key[:3]] = rows
    return out


def extras(ids, known, today):
    """System requirements, Metacritic score, achievements and add-ons for games that don't have them yet."""
    todo = [i for i in ids if i not in known][:NEW_EXTRAS]
    failures = 0
    for i in todo:
        r = quick_json(f"https://store.steampowered.com/api/appdetails?appids={i}&cc=ca&l=english")
        time.sleep(1.6)
        if r is None:
            failures += 1
            if failures == 3:
                break  # Steam is asking us to slow down: the rest wait for the next run
            continue
        d = (r.get(i) or {}).get("data") or {}
        e = requirements(d.get("pc_requirements"))
        if (d.get("metacritic") or {}).get("score"):
            e["meta"] = d["metacritic"]["score"]
        if (d.get("achievements") or {}).get("total"):
            e["ach"] = d["achievements"]["total"]
        if d.get("dlc"):
            e["dlc"] = len(d["dlc"])
        if str(d.get("website") or "").startswith(("https://", "http://")):
            e["site"] = d["website"]
        e["day"] = today
        known[i] = e


def exchange_rates():
    """How many Canadian dollars one unit of each currency buys, from the European Central Bank."""
    page = quick("https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml") or ""
    euro = {c: float(v) for c, v in re.findall(r"currency='([A-Z]{3})' rate='([\d.]+)'", page)}
    if "CAD" not in euro:
        return {}
    euro["EUR"] = 1.0
    return {c: euro["CAD"] / v for c, v in euro.items()}


def regions(ids, ask, choose):
    rates, out = exchange_rates(), collections.defaultdict(list)
    for cc, country in REGIONS.items():
        for i, x in ask(ids, country=cc, include_all_purchase_options=True).items():
            buy = choose(x)
            if not buy or not int(buy["final_price_in_cents"]):
                continue
            rate = rates.get(CURRENCY[cc])
            cents = int(buy["final_price_in_cents"])
            out[i].append([country, buy.get("formatted_final_price", ""), int(buy.get("discount_pct") or 0),
                           round(cents * rate) if rate else 0])
    return out


def similar(games, tags):
    """The popular games that share the most telling tags with each game."""
    counts = collections.Counter(t for ts in tags.values() for t in ts)
    weight = {t: 1 / n ** 0.5 for t, n in counts.items()}
    pool = [(g["id"], frozenset(tags.get(g["id"], ()))) for g in games[:1200]]
    out = {}
    for g in games:
        mine = frozenset(tags.get(g["id"], ()))
        if len(mine) < 3:
            continue
        scored = [(sum(weight[t] for t in mine & other), -n, i) for n, (i, other) in enumerate(pool)
                  if i != g["id"] and len(mine & other) > 2]
        out[g["id"]] = [i for _, _, i in sorted(scored, reverse=True)[:10]]
    return out


def names(people):
    return [p["name"] for p in people or [] if p.get("name")]


def write(games, items, today, popular, ask, choose):
    ids = [g["id"] for g in games]
    priced = {g["id"] for g in games if g["now"]}
    # Best sellers overall come first, on sale or not, for the details that only some games can have.
    have = set(ids)
    first = list(dict.fromkeys([i for i in popular if i in have] + ids))
    tag_names = {t["tagid"]: t["name"] for t in quick_json("https://store.steampowered.com/tagdata/populartags/english") or []}
    found = quick_json(API + "IStoreBrowseService/GetStoreCategories/v1/?language=english") or {}
    cat_names = {c["categoryid"]: c["internal_name"] if c["display_name"].startswith("#") else c["display_name"]
                 for c in (found.get("response") or {}).get("categories", [])}

    history = load(PLAYERS)
    counts = many(player_count, first[:COUNT_PLAYERS])
    for i, n in counts.items():
        history[i] = [h for h in history.get(i, []) if h[0] != today][-KEEP_DAYS:] + [[today, n]]
    save(PLAYERS, history)
    past = load(PAST)
    added = past_players(first[:COUNT_PLAYERS], past, today)
    save(PAST, past)
    headlines = many(news, first[:GET_NEWS])
    more = load(EXTRAS)
    extras(first, more, today)
    save(EXTRAS, more)
    abroad = regions([i for i in first if i in priced][:GET_REGIONS], ask, choose)

    tags = {i: [t["tagid"] for t in items[i].get("tags", [])] for i in ids}
    alike = similar(games, tags)

    OUT.mkdir(parents=True, exist_ok=True)
    for g in games:
        i = g["id"]
        x = items[i]
        about, platforms = x.get("basic_info") or {}, x.get("platforms") or {}
        review = (x.get("reviews") or {}).get("summary_filtered") or {}
        cats = x.get("categories") or {}
        label = lambda key: list(dict.fromkeys(cat_names[c] for c in cats.get(key, []) if c in cat_names))
        info = dict(
            desc=text(about.get("short_description")), dev=names(about.get("developers")), pub=names(about.get("publishers")),
            series=names(about.get("franchises")), tags=[tag_names[t] for t in tags[i] if t in tag_names],
            modes=label("supported_player_categoryids"), features=label("feature_categoryids"),
            pads=label("controller_categoryids"),
            review=[review.get("percent_positive", 0), review.get("review_count", 0), review.get("review_score_label", "")]
            if review.get("review_count") else None,
            on=[n for k, n in (("windows", "Windows"), ("mac", "macOS"), ("steamos_linux", "Linux")) if platforms.get(k)],
            deck=platforms.get("steam_deck_compat_category", 0),
            released=(x.get("release") or {}).get("steam_release_date", 0),
            langs=[[LANGUAGES[v["elanguage"]], v.get("full_audio", False), v.get("subtitles", False)]
                   for v in x.get("supported_languages", []) if v.get("supported") and 0 <= v.get("elanguage", -1) < len(LANGUAGES)],
            shots=[m[1] for s in (x.get("screenshots") or {}).get("all_ages_screenshots", [])[:14]
                   if (m := re.search(r"/((?:[0-9a-f]+/)?ss_[0-9a-f]+)\.jpg", s.get("filename", "")))],
            buys=[[o["purchase_option_name"], int(o["final_price_in_cents"]), int(o.get("discount_pct") or 0),
                   o.get("included_game_count", 1)]
                  for o in x.get("purchase_options", [])[:12] if o.get("final_price_in_cents") and o.get("purchase_option_name")],
            wide=g.get("wide"), cover=g.get("cover"), players=history.get(i), past=past.get(i), news=headlines.get(i), abroad=abroad.get(i), alike=alike.get(i), **more.get(i, {}))
        info = {k: v for k, v in info.items() if v}
        (OUT / f"{i}.json").write_text(json.dumps(info, ensure_ascii=False, separators=(",", ":")), "utf-8")
    print(f"Wrote {len(ids)} game pages: {len(counts)} with player counts, {len(headlines)} with news, "
          f"{len(abroad)} with prices abroad, {len(past)} with past players ({added} new), {len(more)} with requirements.")
