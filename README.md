# Steam sale tracker

A deals page for every game on sale on Steam, plus Steam's other best sellers and free games you can search for, in Canadian dollars. It has official banners, a watchlist and price history. GitHub updates the prices once a day.

## Set it up

1. Create a **public** repository named `steam-sale-tracker` with a `main` branch, and add these files to it.
2. Open **Settings › Pages** and set **Source** to **GitHub Actions**.
3. Open **Actions › Update prices and publish** and choose **Run workflow**.

The site is then at `https://YOUR-NAME.github.io/steam-sale-tracker/`.

## Good to know

- **Track another game:** most games are already there. For one that isn't, add its Steam link to `watch.txt` and it appears on the update that follows.
- **Watchlist:** it is saved in your browser, so it is private but doesn't sync between devices.
- **Banners:** they load from Steam's servers and belong to their publishers. No artwork is stored here.
- **Game pages:** the most popular games also get player counts, news and prices in other countries. System requirements are added for about 180 more games each day, because Steam limits how fast they can be read.
- **Past player numbers:** averages from before this site existed come from [Steam Charts](https://steamcharts.com), asked for once per game. About 400 games are added per update until the 1,500 most popular have them.
- **If an update fails:** the site keeps the last good prices and GitHub marks the run as failed.
- **Another country:** change `COUNTRY` and the currency check in `scripts/update.py`.

## Files

- `site/index.html`: the page
- `site/data/deals.json`: prices, banner links and price history
- `scripts/update.py`: the daily price check
- `scripts/details.py`: the facts shown on each game's page
- `data/`: daily player counts, and system requirements collected so far
- `.github/workflows/update.yml`: the schedule

This is a personal project and isn't affiliated with Valve.
