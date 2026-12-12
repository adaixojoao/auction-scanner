# AGENTS.md — Auction Scanner

Rules for anyone changing this repo: human, Claude Code, Cursor or anything else.
`CLAUDE.md` only points here; add new guidance to this file.

## Never delete listings

Filters, de-duplication and staleness decide what is **shown**, in
`db.load_listings()`. They must not `DELETE`. Deleting made a listing come back
as "new" on the next scrape and left `carta_log` pointing at nothing. If a view
needs different rules, add a parameter to `load_listings()`; do not query
`listings` directly for anything a user sees.

## IDs must be stable

A listing's ID is `source:external_id` and must be the same on every run. Never
use Python's `hash()` for it (it changes per process, so every row looked new
every run and alerts repeated). Use the site's own ID, else
`common.stable_id(...)`. When changing how a source builds IDs, keep the old
form for rows that already exist (see Citius's `-2` suffix, `id_prefix`).

## One score, one loader

`scoring.score()` is the only scorer; the dashboard used to have its own copy
that disagreed with the report. `scoring.property_kind()` is the one classifier
(Offers and letters use it too). Keywords go through `common.find_terms()`:
whole words, accent-insensitive, negation-aware. Never go back to `x in text`:
that is how "desocupado" counted as occupied and "11/2023" as a 1/2 share.

## One goal per tab, and one budget each

The owner is buying several different things (`scoring.MODES`), and each is
ranked on its own: a **home to live in**, a **home to let or resell**, a
**plot as an investment**, a **forestry project** on such a plot, and
**bare ownership** (future possession while someone else keeps use). A
listing is judged only against the goal asked for, and says where it does
belong ("a plot, not a place to live — see Investment land") instead of
scoring badly as something it never was. Keep changes to a score pointed at
*that* goal, with a test, and keep `buyer_priorities(targets, mode)` — the AI
check's copy of the goal — in step with it.

Everything that is not one of the Listings tabs — alerts, the report, the
Offers shortlist, the AI check — reads `db.load_best()`, which scores each
listing for the goal it suits best and tags it with `mode`. Never give those
one goal's ranking: a flat worth letting and a cheap plot used to be scored as
somewhere to live, fall under the minimum score and never be mentioned.

Each goal has its own budget (`common.mode_max_price()`, set on Settings). A
scan keeps anything under the highest of them (`common.scrape_max_price()`),
because a listing thrown away at scrape time can serve no goal later; the caps
are applied when a view shows it. Do not reintroduce a single `max_price` as
the one ceiling.

## Money figures are estimates, in one place

`costs.py` holds every tax and fee rate: the Portuguese IMT brackets
(`IMT_YEAR` says which year's), imposto do selo, the registry, the per-country
transfer taxes and the renovation €/m² bands. Do not repeat a rate anywhere
else — the AI check's prompt asks `costs.bands_text()` rather than naming its
own numbers, so the two cannot drift. What you pay for a listing (current bid,
else minimum, else base value) is `common.price_to_pay()`; the scorer, the
round matcher and the estimate all call it.

Every figure is shown as an estimate and says so, because the scanner does not
know the VPT, the region's rate or the state of the building. Never present one
as a fact.

## Educated guesses: they rank, they never bid

Court and tax notices (Citius, e-leilões, Finanças) seldom state the floor or
give coordinates; scored on stated facts alone they never reach the top. So
`guesses.py` may fill the gaps listed there, and a new one is added there, with a
test, not improvised in a scorer:

- a floor the notice does not state: the map's outline with its levels, else
  the **lower quartile** of the floors the scanner has seen for that type of
  home (T3, V2…) in the district (`MIN_FLOORS` of them), else the country;
- the sea from a village, parish or town pin, at its **worst case** (the
  distance plus `SPREAD_KM` for that precision), for Live and invest;
- the usufructuary's age for Bare ownership when the notice states none
  (`DEFAULT_USUFRUCT_AGE`, conservative).

A guess is conservative (a lower quartile or a worst case, never a middle),
named in the reasons with what it came from, and charged `GUESS_FACTOR` of the
rank each, so a sale known for certain beats one guessed at the same numbers.
Repairs are priced on a guessed floor, so the discount is not flattered. A
guess never sets a bid: the bid cap and the evaluator take only a stated floor
(`costs.STATED_FLOORS`); the scorers also take a guess (`costs.SCORED_FLOORS`).
Guesses come from what the scanner has seen or a map, never from a made-up table.

`land_prices.py` is the same rule for what land costs. Outside France (whose
forest price is published) no one publishes it, so the benchmark is the median
**asking** price per hectare of the rural plots the scanner has itself seen in
that district — labelled as such, and only once there are `MIN_PLOTS` of them.
Where no figure can be honestly named it returns `None` and the score says
nothing: a plot compared with the wrong kind of land shows a discount that is
not there. Do not add a made-up table of land prices.

Habitat status is the same rule: score it from the listing's own words and
from a stored `site_check` (Natura 2000 / ZNIEFF), never invent a designation.
A map miss is not "not protected". Eucalyptus is fire-prone and new planting
is normally restricted in Portugal (DL 96/2013) — it is not a timber crop.

## How low a forced sale may go: one place, never a bid

`sale_floors.legal_floor()` holds each country's rule for the lowest price a
court or tax sale may accept (Spain's LEC 670.4 claim rule, Germany's ZVG value
limits, Portugal's 85% and the tax ladder, Italy's 75%…), hedged and with what
to check. Only a floor well under the price (`RANK_AT_MOST`) adds to a rank,
through `rank_share()`; a Spanish claim with charges not stated ranks only as the
half-value rule. `bidcap`, the evaluator and `price_to_pay()` never read it.
Add a country there, with a test, not in a scorer.

A Spanish court sale whose claim (plus the charges it states) fits a budget is
kept in view though its value does not (`sale_floors.fits_budget`, in
`load_listings`, `load_best` and the Listings price filter), with a note saying
so; it is still priced at its value. Spain's BOE is read every day
(`es_every_hours`), sales not open yet ("PU") included, and each new
small-claim sale is alerted once (`telegram_alert.alert_small_claims`).

For those sales the registry's charges certificate is read from the BOE once
(`sources.es.fetch_spain_certificates` → `registry_charges`). Its reading is
conservative and says it was automatic: only a charge naming this sale's case
(from the BOE account number) or "la entidad actora" is the creditor's own;
every other mortgage or seizure counts as passing to the buyer; a garbled
amount makes the total unknown, never smaller; a scan, a bundle of properties or
a list it cannot follow is "unclear" and left to the person. Fixtures are
made up: real certificates name people.

## A position is not a fact about the building

`geo.py` says where a listing is and how exact that is ("sale", "street",
"village", "parish", "municipality"). Anything built on a position must
respect the precision: the distance from a "municipality" pin to its own town
is zero by construction, so it is not a distance, and a town lookup that lands
more than `MAX_TOWN_KM` away found the wrong town (there are two Lagoas). Say
nothing rather than score on a number that is not real, and label a parish-level
answer "about"; the one exception is the worst-case beach of `guesses.py`. OpenStreetMap allows one request a second and wants the
User-Agent that names this app; look each place up once and keep the answer,
including "looked for, not found".

`outline.py` (the house, its annexes and its plot, from the cadastre and
OpenStreetMap) is looked up only at a pin that is the building (sale,
cadastre, verified, advertised): at a street pin the outline is a neighbour's.
Its figures are estimates shown beside the notice's; they reach a score only
as a floor guess (`guesses.floor_guess`), when the notice states none.

## One app, one of each

This is a desktop app (`app.py` → `dashboard.py` in its own window). Keep it
congruent — one way to do each thing:

- **One scan routine:** `pipeline.run_scan()`. The app's "Scan now", the
  timetable and `scraper.py` all call it; it holds `scan.lock` and writes
  progress to `scan_state`, which is how the app shows scans started elsewhere.
  To finish a scan that was cut off in its scoring, run `python pipeline.py
  --rescore` (`pipeline.run_rescore()`), which holds the same lock. Never
  rescore or write to `auctions.db` in bulk from a script outside that lock,
  and never delete `scan.lock` by hand: on 2026-11-22 that made 15 sources of a
  running scan fail with "database is locked".
- **One letter builder:** `letters.build_letter()`. The Offers preview, its PDF,
  its e-mail (sent or opened in a mail app) and `--cartas` all use it. Never
  write letter text in JavaScript or a second template. Which letters a sale
  gets, and how it is bid on (`channel`: letter / online / hearing / formal /
  lawyer), is decided by `letters.LETTER_TYPES`; add a new letter there, with a
  test. Information requests are logged in `carta_log` with `is_offer = 0` and
  never count as an offer. A sent letter is a record: `carta_log.letter_text`
  holds it exactly as sent (edits included), and the Sent tab and its PDF use
  that text; never rebuild a sent letter from today's data. Legal claims in letters and guidance are hedged ("normally",
  "check with…"): do not state rules the code cannot confirm.
- **One layout:** every page extends `templates/base.html` and uses
  `static/app.css` / `static/app.js`. No inline page-specific design systems,
  no second nav. Listings' own scripts are plain files loaded in order
  (`static/listings-view.js`, `-summary.js`, `-details.js`, `-notes.js`, `listings.js`; no
  bundler, no second namespace beside `AS`); the template passes only public
  data through a small `tojson` bootstrap. A row's price, cost, check and deadline
  summaries come from `presentation.py` (display only, over the owning modules); the
  page never prices, verifies or ranks a listing itself. UI text is English; letters are in the sale's language.
- **One way to e-mail an offer:** `outbox.email_operation()`, through the
  durable outbox (`durable_outbox.py`, table `operational_outbox`). The exact
  content is stored before sending under an idempotency key; only a `failed`
  send may be retried, and `delivery_unknown` is never resent automatically.
  Typed offer amounts go through `offer_safety.parse_offer_text` (integer
  cents), never `parse_price`. SMTP uses `notifications.begin_verified_tls`.
  The dashboard binds to loopback only (`local_guard.require_local_host`).
- **Evidence is never inferred from a page that merely loads (Beta):** a
  generic HTTP 200 link check is `unknown`, never `available`; only a
  source-specific reading of the exact lot (`basis: "source_lot"`) may say
  available. `confirm._store` patches only `link_check`, reloading `raw_json`
  inside the write. Photo `shows_house` is `True`/`False`/`None` (unknown) and
  only `True` lets photos describe the house. Flood and fire readings go through
  `collection_contracts.hazard_metrics` in both scoring and the evaluator. New
  producer-owned evidence goes through `evidence_store.write_owned` (table
  `evidence_current`, append-only `evidence_observations`). Exclusions over
  nullable columns use `NOT EXISTS`, never `NOT IN (SELECT ...)`.
- **`raw_json` is patched, not rewritten:** a step saving what it found calls
  `common.patch_raw` with its own keys, and a key a scraper does not send goes in
  `db.LEARNED_RAW_KEYS`, or the next rescrape or an older loaded copy wipes it.
- **One place for user choices:** shortlist/dismiss in `listing_status`,
  offers in `carta_log`, settings in `config.json` via the Settings page.

## `master` is what runs on the owner's PC

The desktop app updates itself from `origin/master` every time it starts
(`updater.py`): a fast-forward, a database backup, `pip install` when
`requirements.txt` changed, then a restart. So:

- Merge into `master` only through a PR whose CI is green on Windows and Ubuntu.
- Never rewrite `master`'s history (the PC can only fast-forward).
- Schema changes must migrate an existing `auctions.db` in place (see below);
  new settings need a default in `config.DEFAULTS`.
- `updater.py` and the start of `app.main()` run before packages may be
  reinstalled: keep them to the standard library.
- A version that does not start on the PC is rolled back (`updater.roll_back`)
  and skipped until master moves on. That is a safety net, not a test: CI runs
  the suite on Windows and Ubuntu with Python 3.11 (the oldest supported) and
  3.13 (the PC's).

## Scrapers

- Live in `sources/<country>.py`, registered with `@register(name, country)`.
- Build rows with `common.make_listing()`, save with `db.upsert_listing()`.
- Let the **first** request's exception propagate: `run_source()` records it and
  it shows on the Sources page. Swallowing it makes a dead site look like "0 listings".
- Parse a whole card's text with `find_price()` (needs a € sign), a dedicated
  price field with `parse_price()`.
- Selectors for many sources are unconfirmed. Do not claim a scraper works
  unless you have seen it return listings.

## Scraped data is untrusted

URLs go through `common.safe_url()` (http/https only); titles and descriptions
are escaped in every HTML, Markdown and Telegram output (`AS.esc` in the
browser; pass IDs through `data-` attributes, never into `onclick` source).
Keep the dashboard's `debug` off. The local server refuses foreign Host headers
and cross-origin POSTs (`_guard_local`) — it can change settings and install a
scheduled task, so keep that guard.

## Schema changes

Add a numbered `_migrate_vN` in `db.py` and bump `SCHEMA_VERSION`. Migrations
must work on a database created by any earlier version (use `_add_column`).
Keep them additive: the updater rolls back to the previous release when a new
one fails to start, and that release must still read the newer database. A
migration that older code cannot read must also write
`schema_compat(min_reader)` (create the table) with the first `SCHEMA_VERSION`
that can; `release_safety.require_readable_schema` then makes older releases
refuse the database instead of using or downgrading it.

## AI output

Everything a model says about a listing goes through
`advisory_output.advisory_result` (REVIEW or SKIP, advisory text only) before
it is stored, shown or written to a file. Never ask a model for a bid, a value
or readiness, and never copy its answer out verbatim. Carbon credits are never
base-case income (`project_cashflows.carbon_revenue_cents`).

## Tests

`python -m pytest -q` must pass and stays offline (a fixture refuses network
access). New parsing logic gets a fixture-based test. CI runs the suite and
pyflakes on every push.

## Personal data

`config.json`, `auctions.db`, `reports/`, generated cartas and logs are
gitignored; keep it that way. The proponente's details belong in `config.json`
(edited on the Settings page). **This repository is public:** never put real
names, tax numbers, addresses, phone numbers, tokens or passwords in code,
defaults, tests or fixtures (a test checks the config defaults).
