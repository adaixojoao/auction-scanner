# EU Auction Scanner

A desktop app that watches judicial auctions, forced sales, tax seizures and bank
repossessions in 12 EU countries, scores every listing for deep-discount
potential, and helps you prepare, send and track your offers.

```
40 sources ──scan──► SQLite (auctions.db) ──► Listings · Offers · Map · Sources · Settings
                     never deleted              one score, one set of rules, everywhere
```

## Install (once)

1. Install [Python 3.11+](https://www.python.org/downloads/) — tick **"Add python.exe to PATH"** —
   and [Git for Windows](https://git-scm.com/download/win).
2. Open a terminal where you want the app and run:
   ```
   git clone https://github.com/adaixojoao/auction-scanner.git
   cd auction-scanner
   pip install -r requirements.txt
   ```
   (Installing with `git clone` is what lets the app update itself.)
3. Double-click **`create_shortcut.bat`**. An **Auction Scanner** icon appears on your Desktop.

## Updates

New versions are published on GitHub, in the `master` branch. Each time the app
starts, it checks GitHub and, if there is a newer version:

1. copies your database to `backups/` (the last 5 copies are kept);
2. updates the code — a clean fast-forward only;
3. installs any new packages from `requirements.txt`;
4. restarts itself with the new version, and says so once.

**Settings → Updates** shows the version you have, lists the changes waiting,
and has **Update now**. During a scan, the update waits for the scan to finish.
Untick *Update automatically when the app starts* to update only by hand.
From a terminal: `python updater.py` (check) or `python updater.py apply`.

It never overwrites your data (`auctions.db`, `config.json`, `reports/`,
`kept_photos/` and logs are not in git) and never overwrites files you changed in the app
folder: then it tells you why it did not update. It skips the update when
offline, when git is missing, or when the folder was not installed with
`git clone`, and the app starts as it is.

**A version that does not start is rolled back.** If a new version crashes
while starting, or a start of it never completes, the app goes back to the
last version that started on this PC and restarts. It does not install that
version again until a newer one is published, and it tells you in the window
and in Settings → Updates. The database backup from before the update is in
`backups/` if you ever need it.

## Use

Double-click **Auction Scanner** on the Desktop. The app opens in its own
window; close the window and it quits by itself a few minutes later (after
finishing a scan that is in progress). Opening it while it runs just opens
another window.

| Page | What it is for |
|---|---|
| **Listings** | Everything found, scored; it shows at most **100** (Settings → *Show at most*), chosen after the filters and the selected sort: a filter or *cheapest first* looks through every eligible match, not only the best 100 by score (see *Filters* below). **ⓘ** opens the **property drawer** (the same one from the table and from the research cards) with everything known about a listing: description, case and court, agente / court / lawyer with contacts, deposit, occupancy, visits, rooms, the same sale on another site (a Citius case that is also on e-leilões), Spain's land registry, a map. **Where it is:** Street View and the satellite view at the property — from the sale's coordinates, or its address looked up on OpenStreetMap (always with the municipality; the panel says when the position is approximate). Add a free Google Maps Embed API key in Settings to see Street View inside the panel. **Official records:** for Portugal, the land-register numbers (description number, parish, conservatória, tax article) read from the sale, with Copy buttons and the steps to get the *certidão permanente* on Predial Online (you sign in and pay €15; it shows owners, area, composition and every charge); for Spain, what Catastro says (built area, plot, year, use), read automatically and compared with the sale; for France, the parcel named in the notice (its plot area and a map link) and, when the listing scores 85 or more and that parcel has a single building, the year and the use from the national building database. A listing at **85 or more** in any goal keeps its photos on this PC after the sale site takes them down, and the panel shows that gallery and the full description. **What it really costs:** the taxes, fees and the work it needs, added to the price (below). Citius has no page per sale, so its title opens the drawer at **How to find this sale on Citius** (court and case number to copy, the filters to set). ☆ shortlists a listing for an offer, ✕ dismisses it (restore it from *Show → Hidden*). *Export report* gives Word, PDF or Markdown. |
| **Offers** | Prepare a letter, check it, send it, and record what happened. Tabs: *To review* (strong candidates + your shortlist), *Sent*, *Closed* (won / lost / cancelled), *Rejected*. |
| **Map** | Portuguese listings by district (the older overview; the Listings page's *Show map* places the current results page by their stored positions). |
| **Sources** | Every site the scanner reads and whether it works. Run one source on demand. |
| **Settings** | What you are looking for (rural plot size and price), a budget per goal (a home to live in, a home to let or resell, land), what to hide, your details for letters, alerts, automatic scanning. **Appearance** (System, Light or Dark) applies at once on every page; it is kept in this browser only (not in `config.json`, not on your other computers), System follows the computer's light or dark setting, and if the browser blocks its storage the choice holds for the page you are on and says it was not saved. |

**Scan now** (top right) scans Portugal or every country; progress shows
next to it. On Windows the scan runs at a lower priority, so the programs
you are using stay ahead of it. While the app is open it also scans on the
timetable in Settings (by default Portugal once a week, every other country
once a fortnight, fotocasa in full weekly, and a source whose last scan failed
again after 2 h; a timetable you already saved is kept as it is). Tick
*Keep scanning when the app is closed* to install a quiet Windows background
task that does the same when the app is closed. When the app starts it scores
Live and invest and My home, and writes to its log how much memory that used
and how much was still free. The other goals are scored when you open them.

**Keyboard and screen readers.** Tab first reaches *Skip to main content*.
On Listings the goal tabs move with ←/→ (Home/End) and open with Enter or
Space; each column heading is a button that sorts it; the *Scan now* and
*Export report* lists open with ↓ and close with Esc. Scan start and finish,
and the confirmations, are announced to screen readers. Dismissing asks for a
reason; Cancel or Esc never dismisses, and a dismissed listing can be restored
from *Status → Hidden*. The wide Listings table still scrolls sideways on a
narrow window.

**Filters.** Lists and boxes apply at once; *Search* and the numbers apply
after a short pause or on Enter (an invalid number is pointed out and waits).
The goal, filters, sort and page are in the address, so a link or a reload
shows the same view, and Back/Forward step through your changes. Opening
Listings without them in the address brings back the last view on this PC
(only these browsing choices are remembered, never notes or buyer details).
**Saved searches** keep a named goal, filters and sort to come back to:
*Save current search* names what the controls show (a number that is not
valid yet is never saved), *Apply* puts it back once, at page 1, as one step
in your history, and *Update selected*, *Rename* and *Delete* ask first. A
search changed after you applied it says so. They live **in this browser
only**: not on the server, not on your other computers, gone if you clear
the browser's data, at most 50. Only the goal, filters and sort are saved,
never notes, buyer details, the page, the listing open in the drawer or the
layout; the name and the search text are kept as you typed them, so keep
anything sensitive out of them. Applying never starts a scan. A search that
names a source or sale method this page does not offer now (or whose lists
could not be loaded) is not applied and says why, rather than widening to
all; a maximum above the goal's budget is applied as the budget, and says so.
If the browser blocks or cannot read its storage, or it is full, the
toolbar says so, nothing is shown as saved and what is stored is not
overwritten. A change made in another tab is reported and has to be
reloaded (*Reload saved searches*) before editing; between two tabs writing
at the same moment, the last write wins. This is separate from the last view
remembered above.
**Compare** (on each row, card, research card and in the drawer) selects up
to four properties; the tray at the bottom lists them, and *Compare selected*
shows them side by side. The comparison is for research only: it shows each
listing's own summaries as text (which price it is based on, what the all-in
estimate leaves out, each check as it really stands, a deadline given only as
a date), says *Not established* where nothing is known, and ranks nothing or
names no best. The selection is kept while you change filters, pages or the
layout (a property no longer in the results stays and says so) until you
leave or reload the page; it is never stored, put in the address or turned
into a status, and notes are never part of it. Only the selected properties
are read, when you open the comparison; after a scan or a status change it
says what may be out of date, and *Refresh* reads that one again.
**Show map** (next to *Table* / *Cards*) adds a map of **this results page**:
the same properties as the table or cards, after the filters, sort, *Show at
most* and the page, never the other pages, the research candidates or the
whole database, so few pins is not few matches. Only positions already stored
are used (the sale's coordinates, one you verified, or a stored OpenStreetMap
or cadastre lookup): nothing is looked up when the map is drawn. A property
without one, or with coordinates out of range, stays in the results and is
listed under *Properties without established coordinates*; a listing known
only by its municipality gets no pin at the town centre. A village, parish or
municipality pin says *approximate* in words and is drawn dashed; no pin is a
surveyed boundary or proof of legal access. Properties at the same spot share
one marker whose popup lists each of them; the lists below the map have
*Details*, *Show on map* and *Compare* for each one (the keyboard way in).
The map fits the page the first time it is shown and then stays where you put
it (*Fit this page* fits it again); moving it changes no filter or page. When
a refresh fails it says it shows the previous results. The map library comes
from unpkg.com and the tiles from OpenStreetMap, as on the Map page, and only
once you show the map: that sends the area you look at to them (nothing about
notes or searches). Without an internet connection the map says it could not
be loaded and the lists still hold every property on the page. Only whether
the map is shown is remembered in this browser.
*Reset filters* goes back to the defaults of the tab you are on; each active
filter shows as a chip whose × removes just that one. **Max listed price** is
the listed or base figure as stored, not the current bid or the all-in
estimate; each tab's budget is the most it shows (an empty field means the
budget), and *Live and invest* does not use it (the all-in estimate against
your cash is its ceiling). **Sale method** is the method the sale states
(e.g. *carta fechada*, *leilão eletrónico*). Only Portuguese labels
(*modalidade*) and Dutch ones (*veilingwijze*: online or in the room) are read;
other countries' listings, and Spain's legal sale type, show as *Unknown*,
which means none is stated or it is not recognised, never guessed from the
site. The count under the filters
says how many match, how many are shown after *Show at most*, and which ones
are on this page.

**Loading, saving and refreshing.** Listings says *Loading listings…* the
first time and *Updating results…* after that, keeping the rows on screen. If
an update fails, the rows stay but are marked as your previous view, with
*Retry listings*; a failure is never shown as "no listings". The property drawer
opens at once with *Loading details…* and, if it fails, a *Retry details*
button; closing it or switching goal discards a late answer. Notes save
themselves a moment after you stop typing (and when you leave the field), one
save at a time per listing; beside each note it says *Unsaved changes*,
*Saving…*, *Saved* or *Could not save* with *Retry saving note*, which sends
the latest text. A draft is kept in memory while you change filters or the
row leaves the view, never in the address or the browser's storage; leaving
for another page while a note is unsaved asks *Save and leave*, *Stay* or
*Leave without saving*; closing the tab or the desktop window (a Chrome or
Edge app window) while a note is unsaved asks first too. Starring, dismissing and restoring keep your
place, open panels and focus; after a dismissal, *Undo dismissal* puts the
listing back as it was (on Offers or open); the dismissal and its reason stay
in the listing's *Status history* in the details panel. When a scan finishes, a quiet page refreshes in place; while you are
typing or a note is unsaved it shows *New results are available* with
*Refresh results* instead. With no results, the scan button matches what is
selected (*Scan Spain*, *Scan citius*, *Scan all countries*) and says what it
covers; nothing scans until you click it.

**Drafts and details freshness.** *Saved* means the server acknowledged this
listing and the exact length of the text sent; a failed save keeps the draft,
never retries by itself, and *Retry* sends the latest text. A refresh never
overwrites a newer draft. Details are reused only while the listing's detail
token is unchanged and for a bounded time, from a bounded cache; a finished
scan (even while the redraw waits for you) or a location or status change
marks them out of date at once, and they show as *loaded earlier* until fresh
ones arrive. Neither a token nor the time limit proves legal or financial
evidence is current. Where the same property stays in view, open panels,
focus and scroll come back after a refresh, including focus into a panel that
loads after the rows, unless you have moved focus since. Drafts are not a
backup across reloads or crashes, and two windows editing one note: the last
save wins.

**The property drawer.** One drawer, sliding in from the right, shows a
listing's details for the table and the research cards alike; it is modal, so
the page behind it cannot be clicked or tabbed to until it closes (Close or
Escape), and focus then goes back to the button that opened it. Its sections
(Overview; Costs and planning; Location and climate; Official records and
sale procedure; Research and stewardship; Notes and history) are listed at
the top as buttons that jump to them. The listing shown is in the address as
`?property=`, replaced rather than added to history, so a reload or Back and
Forward bring it back and filter changes keep it; a listing outside the
results now shown still opens, but its Shortlist and Dismiss wait until it is
back in them. Dismissing from the drawer closes it, so *Undo dismissal* is in
reach. A photo opens larger inside the drawer (Escape closes the photo
first); only web addresses without a user name or password are enlarged, and
one that fails to load says so. When a scan finishes while it is open the
drawer says its details may be out of date, with *Refresh details*; a
location you are typing is never redrawn under you. Costs, research and
records in it are estimates and leads from public data, not legal or
financial advice, and an amount that is not known shows *Not established*,
never €0. Note drafts in it are the same page-session drafts as above: kept
while the drawer closes or switches listing, not a backup across a crash,
and with no guarantee between two windows.

### Offers, step by step

1. A listing you ☆ on Listings, or a strong sale where the offer is a letter,
   appears under **To review**.
2. The page says how that sale is actually bid on, and offers the letters that
   fit it (pick one at the top of the letter):

   | Sale | How you bid | Letters |
   |---|---|---|
   | 🇵🇹 Court sale (Citius) | Sealed letter, or negotiation with the agente de execução | Offer (carta fechada / negociação particular / adjudicação) · Information request |
   | 🇵🇹 Town hall (hasta pública) | Sealed envelope at the town hall, then open bidding | **Log my offer** |
   | 🇵🇹 e-leilões, Finanças, auction houses | Online, on the site | Information request (e-leilões) · **Log my bid** |
   | 🇵🇹 Banks (Novo Banco, CGD, BPI…) | Negotiation | Purchase offer to the bank |
   | 🇪🇸 BOE court and tax auctions | Online at subastas.boe.es (Cl@ve or certificate, 5% deposit) | Information request to the court (occupancy, visits, charges, debts) · **Log my bid** |
   | 🇪🇸 Sareb, Haya, Servihabitat | Negotiation | Purchase offer (oferta de compra) |
   | 🇫🇷 Court sales (licitor, Enchères Publiques) | Only a lawyer at that court can bid, at the hearing | Instructions to your lawyer with your maximum (mandat) · Information request to the seller's lawyer (cahier des conditions de vente, visits, occupancy) |
   | 🇩🇪 Zwangsversteigerung (zvg) | In person at the Amtsgericht hearing, 10% security | Request to the court (Gutachten, whether the hearing goes ahead, occupancy, how to pay the security) · **Log my bid** |
   | 🇮🇹 Court sales (PVP, astegiudiziarie…) | Formal offer with a deposit, online on the PVP or in a sealed envelope | Request to the custode / delegato (visit, perizia, occupancy, condominium arrears) · **Log my offer** |
   | 🇳🇱 Executieveiling | Online, through the notary | Request to the notary (veilingvoorwaarden, viewing, tenants) · **Log my bid** |
   | 🇧🇪 biddit · 🇭🇷 FINA · 🇬🇷 eauction · 🇩🇪 justiz-auktion | Online | **Log my bid** |
   | 🇵🇱 🇷🇴 🇨🇾 | Not covered yet | General offer letter in English — check how offers must be made |

3. For an offer, pick an amount (presets or type one). Portuguese letters write
   it in words for you (*quatro mil euros*). The letter updates as you type. It
   is built from your details in Settings and the listing, and it is exactly
   what the PDF and e-mail contain. **Edit text** lets you change anything,
   such as adding your lawyer's name to a French mandat; the PDF and e-mail
   then use your version.
4. **Send by e-mail with PDF** sends it from the account in *Settings → E-mail*
   (a copy comes back to you), addressed to the court, agente or lawyer when
   the listing names one. Or **Download PDF** / **Open in my e-mail app** and
   then **Mark letter as sent** (e-mailed, posted, by hand, given to my lawyer).
   - **It never sends twice.** The exact letter, recipient, PDF and amount are
     saved before anything goes out. A second click on Send names the same
     send, so it isn't repeated. If the connection breaks while the e-mail is
     going out, the app says the outcome is **unknown** and won't offer to
     send it again: look in your mailbox's Sent folder first. Only a send that
     certainly failed (no connection, wrong password, recipient refused) can
     be tried again. "Sent" means your mail server accepted it, not that it
     arrived or counts as a valid submission.
   - **Amounts must be exact:** 26000, 26000,50 or 26.000,50. Anything else
     (a currency word, a decimal point, spaces) is refused before anything is
     saved or sent.
   - **The cost scenario is saved with the send.** It adds the offer, taxes and
     fees, the high end of the works estimate, the reserve and any debts that
     pass with the property. While any of these is unknown the scenario says
     **incomplete**. That is shown, not hidden, and the app never calls an
     offer approved.
5. It moves to **Sent**, which keeps the letter exactly as you sent it (and
   reprints that PDF). Mark an offer **won**, **lost** or **cancelled**; mark
   an information request **answered**, and the listing returns to *To review*
   so you can make the offer. A letter with no answer after 10 days is
   flagged there, and mentioned once in the Telegram morning message.

Online auctions, German hearings, Italian formal offers: make the bid where the
sale says, then **Log my bid** to track it.

**Calendar.** *📅 Deadlines to my calendar* (top of Offers) downloads the sale
dates of your shortlist and pending offers as a calendar file (Outlook, Google
Calendar, Apple Calendar), each with a reminder the day before; *Add to
calendar* on a listing does it for one sale. Times are converted from the
sale country's time zone.

**The 85% rule.** In Portuguese executive sales by *propostas em carta fechada*
(and on e-leilões) the announced value is 85% of the *valor base*, and offers
below it are normally not accepted. The Offers page warns when an amount is
under that line, when a French maximum is below the *mise à prix*, when an
Italian offer is below the *offerta minima* (75% of the base price) and when a
German bid is under the 50% / 70% limits of a first hearing. The
low fixed amounts suggested for Portuguese court sales make sense for
*negociação particular*; confirm the sale type with the agente de execução.
The guidance in the app is a summary, not legal advice.

**Details from the sale page.** For BOE auctions the scanner also reads the
authority, deposit and goods tabs (court name and e-mail, file number,
*situación posesoria*, visits); for licitor it opens each annonce (tribunal,
hearing date and time, *mise à prix*, the seller's lawyer, visits, occupancy,
each part of the property, and the street). A map pin on the page is used for
the beach, the climate and the distances. The page says its accuracy is not
guaranteed, and that warning stays on the pin. A
sponsored "prices nearby" figure is not used. Occupancy from these pages feeds
the score. These parsers were written from
the sites' public layout and could not be tested against the live sites; the
Sources page shows if they stop finding anything.

**AI check** (on Offers) asks Claude for a verdict and risks. It is research
advice only: the verdict is REVIEW or SKIP, and Claude is no longer asked for a
bid, a market value, a discount or a confidence score, because acquisition
readiness is not established. A listing the scanner knows is described to
Claude from what is stored, not from the page. `scraper.py --analyze` writes
the same advisory verdicts; an answer it cannot read is reported as unreadable,
never copied out. The maximum bid
on Offers is a separate, deterministic planning estimate (bidcap.py) from your
settings, not an AI figure. It needs the `ANTHROPIC_API_KEY` environment variable.

## What gets shown

Listings are **never deleted**. Every page, the report and the alerts hide a
listing when it is:

1. **dismissed** by you;
2. **expired** — the sale date has passed (a date without a time counts until the end of that day);
3. a **duplicate** — same country + municipality, price within €500 and area within 5 m² of a more complete listing from another source;
4. **stale** — its source has scanned successfully for 3+ days without seeing it (sold or withdrawn);
5. **filtered** — countries, hidden words, minimum area (Settings);
6. **low score** — below the minimum score (Settings).

A shortlisted listing ignores 5 and 6: you picked it on purpose. *Listings →
Show → Hidden* shows what is hidden and why.

**Cached deadlines.** Listings reuses scored records for speed, but checks
deadline visibility on each results read, including a newly built list. Open
results, hidden reasons, research eligibility, counts and pages use the same
UTC request snapshot and the existing deadline interpretation. An expired
property disappears on the next results read; an unchanged page does not
update itself. Date-only and legacy naive-midnight deadlines keep the
whole-day rule, while timestamps with an explicit time zone are exact
instants. This updates visibility, not cached scoring reasons, valuations or
evidence freshness.

**Settings consistency.** A kept Listings list is tagged with the settings it
was built under. A change to filters, budgets or ranking settings builds a new
list; notification credentials and other unrelated settings do not throw away
the scores. A build whose settings change before it is kept is discarded and
built again. If settings keep changing through all three attempts, the page
gets a retryable error (it keeps the rows it showed and offers Retry) rather
than old-settings rows presented as current. Settings updates merge under the
thread and file locks and report that update's own result; whole-file
replacements stay last-writer-wins.

**Legacy offer log.** `POST /api/carta-log` defaults to `purpose: historical`
for compatibility: such a record is an imported event, marked as never checked
against today's offer safeguards, and may name a case no longer stored.
`purpose: operational` needs an existing listing and a positive euro
`bid_amount` with at most two decimals (locale-formatted text such as
`4.000,00` belongs to the typed Offers API), and goes through the same
location, checklist and cash gates, log and evidence helpers as
`/api/offers/sent`. Earlier dates and settled outcomes are history; an
information request recorded now uses `/api/offers/sent` with its letter type,
so the exact letter and its non-offer kind are kept. This route sends no email,
and its evidence writes (like the Offers route's) are separate steps, not one
transaction.

## Reading a Listings row

Each row answers six questions. None of them says a listing is verified or ready to buy.

- **Property:** one small photo (a copy kept on this PC, else the sale's own
  cover picture; *No image* when there is none or it does not load), the title,
  place, source and kind. A photo is not evidence of condition.
- **Price basis:** which figure it is, said in words: *Current bid* (bidding can
  go higher), *Minimum offer* (the lowest accepted), *Base value* (a court or
  bank reference, not a price you can buy at), *Asking price* (a portal advert),
  *Not a purchase price* (an advert's deposit or opening bid) or *Price not
  published*. The other figures the sale gives are listed under it. *Max listed
  price* and the *Listed price* sort use the stored listed figure, which can
  differ from the basis shown.
- **Estimated all-in:** the planning estimate from *What it really costs*
  (below), always labelled *Estimated* and with the figure it starts from. A
  home whose floor area is not established shows a **known subtotal** (price,
  taxes and fees) marked *Incomplete cost estimate*, never a range with the
  repairs left at €0. What it lacks (repairs not priced, a guessed floor, a
  condition not stated) is listed; fire insurance, and in Portugal IMT on a
  taxable value above the price, are never included. The required reserve is a
  separate total on Live and invest, not part of this range.
- **Opportunity:** the score and the first two reasons, in the scorer's order;
  *N more reasons* opens the rest. A high score means interesting for this
  goal, not checked.
- **Unresolved checks:** title and charges, possession, legal access (rural
  plots) and condition, from your checklist: *Verified by you*, *Not applicable*,
  *Concern recorded* (always shown first), *Needs rechecking* (a check you
  completed before the listing changed), *Source reports…* (the notice says so;
  not verified) or *No verification recorded*. Nothing recorded is never shown
  as clean title, vacant or good condition.
- **Deadline:** how long is left and the exact date. A date without a time
  stays a date (*Today — closing time not published*); a time is shown in the
  sale country's time zone; a missing or unreadable deadline says so. Whether
  a sale has ended is still decided by the server, not by this label.

**Layout: Table / Cards** draws the same page of results either as the
table or as one card per listing: the same listings, count, sort, page and
cap, with the same price basis, all-in estimate, checks, deadline and
caveats, and the same Details, Shortlist and Dismiss (a change on its way
keeps its buttons disabled in both). Switching asks the server for nothing.
**Display: Comfortable / Compact** changes only spacing and photo size, in
either layout. Both choices are remembered in this browser; filters, ranking
and warnings are the same.
Every sort is in **Sort by**; Property, Opportunity and Deadline also sort
from their column headings. Each goal opens with one line; **How this ranking
works** has the full description. The three counts say what they count, and
**Source health** (failing sources, sources with no good read) folds away,
linked to Sources. On Live and invest, **Research candidates — diligence
incomplete** can be collapsed; its count and *Not verified as ready to buy*
stay visible, and collapsing it keeps open details and unsaved notes. Those
cards can also be in the table and are not added to its count.

## Investigating a property

A high score says a property is worth a look, not that anything about it is
known. **Investigations** (in the top bar) lists the goal's first 20 eligible
properties in the Listings score order (10 or 50 on request; not every
opportunity) and, for each, what is still unknown and the one thing to find
out next. **Investigate these properties** on Listings opens it with the
filters you have set (country, search, kind, price, score, climate, sale
method), and the page says which apply. The same assessment is the
**Investigation** section of a property's details, with **Download the
investigation brief** (Markdown, no notes, contacts or buyer details). Every
Listings row, card and research card says how many questions are unresolved
and the next one; the comparison has the same two lines.

Under each question, **Record what you found** sets the checklist items behind
it (the same record as Offers → checklist) and the assessment is worked out
again at once. An information request is drafted on Offers once the property
is shortlisted.

Eight questions are assessed separately, never added up into a confidence
score: price interpretation, sale availability, whole ownership, title and
charges, possession, lawful access, intended use (the goal you are looking
at) and project costs. They come from what the app already stores: the
checklist, the price cell, the sale-page check and the listing's words. A
claim in the notice is *source-reported, unverified*; a checklist tick whose
listing details have since changed needs a recheck and is not verified; a
verified map position establishes nothing about title, possession, access or
use; an unknown cost is never zero; conflicting records stay visible.

The next action follows a fixed research order: a recorded concern or
conflict first, then what is for sale and whether it still is, then title,
possession and access, then permitted use, then costs. Each names the evidence
to ask for and, where Offers can draft one, the information-request letter
(nothing is sent from here). Recording that you asked does not verify the
answer: record what you found in the checklist. Nothing here rescores, hides,
rejects or bids, and no property is ever shown as ready to buy. Dismissed or
ended properties with checklist work move to **Earlier research** on the same
page.

**Research progress** records where each property stands: discovered,
screening, documents requested, evidence reviewed, visit warranted,
professional review, decision recorded, or set aside as paused or rejected.
Each entry says why (a confirmed issue, insufficient evidence, a changed
preference or plain progress) in your own words, can point at the checklist
items it rests on, and can carry what you actually spent (amount, currency,
date, what for; nothing recorded is unknown, not zero). Entries are only ever
added: moving back or correcting one is a new entry, and the history keeps
them all. An entry recorded before the price or deadline changed says so. A
stage never shortlists, dismisses, sends a letter or verifies anything, and
none of them, the last included, means a property is ready to buy. The
Investigations page can show one stage at a time, and the brief lists the
stages and spending but not your reasons. (Database v32 adds this table; it is
empty on upgrade and nothing else changes. Settings → Backup first if you may
go back to an older version of the app.)

## What it really costs

A €20 000 house is not a €20 000 house. Under **ⓘ → Estimated costs: what it really costs**
(and in the Telegram alert, and in the AI check) the scanner adds up what you
pay on top of the price:

- **Portugal**: IMT at the published brackets — 1% for a dwelling up to
  €104 261, 5% for a prédio rústico, 6.5% for anything else — plus imposto do
  selo (0.8%) and the land registry (€250). A bank or private sale also pays for
  the escritura; a court sale has none.
- **Other countries**: one typical transfer tax and notary/registry figure per
  country. Spain, Germany and Belgium set their rates by region, so those are a
  ballpark.
- **The work**, for a home whose floor area is known: €0–150/m² when the listing
  says it is in good condition, €300–600/m² when it says it needs work,
  €700–1 200/m² for a ruin, €200–500/m² when it says nothing. It is shown as a
  range because it is a guess.
- **What it would let for**, from the rent per m² in its municipality (INE's
  median of new leases in Portugal, the carte des loyers in France), on the
  all-in cost — so the yield is on what it takes to own it, not on the asking
  price. Both the gross figure and a **net** one are given: about 20% goes on
  the property tax, insurance, repairs and management, and about 8% on the
  months it stands empty (`costs.py`). The *Investment home* score uses the net
  figure. Income tax is not in it. A building the ad counts as several flats
  ("trois appartements T3") but gives no floor area is let as that many homes,
  each at a modest planning size that the figure names. That size is not used
  as the building's floor, so it is not a discount against local sale prices,
  and the repairs are not in the yield. Italian cadastral *vani* are rooms, not
  square metres. When the notice states no floor, one consistenza is counted at
  15 m² a vano — below the 20 m² agents often use — and the figure says so.
  Several different vani are not added together.

All of it is an estimate. The Portuguese IMT is charged on the higher of the
price and the taxable value (VPT), which the listings do not publish, and the
brackets change with each Orçamento do Estado — they live in `costs.py`
(`IMT_YEAR`), one table to update.

## Scoring (0–100)

**Four goals, each ranked on its own.** The tabs at the top of Listings decide
which one the list is sorted for, and a listing is judged only against that
goal: a plot is not a bad home, it is somewhere else on the board.

| Tab | What it ranks | Budget (Settings) |
|---|---|---|
| **My home** | A home to live in — not a plot. The sea within 10 km, with more points the closer it is; your five wishes; mild winters if the Atlantic current fails. | *a home to live in* |
| **Investment home** | A home to make money on: far below the local price **all-in** (price + taxes + fees + the work), a net rental yield, by the beach, forced and bank sales. | *a home to let or resell* |
| **Investment land** | A plot as an investment: cheap per hectare against what land goes for in that district, big enough, reachable, water on it — with the forestry upside counted on top. | *land* |
| **Forestry** | A forestry project: cheap per hectare, and a sale that can close sooner. 10 ha is the project, from 5 ha a first plot. Portugal first, because you can visit it. No deadline of this year. | *land* |

**What a listing is worth checking** (Settings → Budget). Over *Ignore
listings over* (€100,000) a listing is kept only so the scanner knows it: it is
never scored, checked or shown, and no budget goes higher (a ☆ one, or one you
made an offer on, stays). Once a list page already shows a price over that
line, the scanner does not open the listing's own page. Listings says how many
were left that way, for example *1,234 over €100,000, not checked*, so the
cutoff can be raised in Settings if it removes too much. From *Light checks
first from* (€50,000) the climate maps and the photos are read for Live and
invest only when the price, taxes and fees fit the cash you can lose.

**Is it still for sale?** Each scan opens the links of the top 20 of each goal.
A page that is gone, sold or reserved takes the listing off the list. A page
that simply loads is recorded as *reachable*, not as "still for sale":
availability stays unknown until a source-specific check of this lot confirms
its sale is open. A login wall or a bot check is recorded as blocked and never
bypassed. Each scan also rechecks up to five listings marked reserved or
withdrawn more than a week ago, so a sale that comes back can return. *A link
check counts for (hours)* (Settings → Budget) says how long a confirmed check
is current availability for Live and invest; 0, the default, means not set, and
availability then stays unknown. A stored decision whose availability has
expired is treated as out of date until the listing is evaluated again.

On **My home** the order of preference is:

1. a house in good condition, in a great location, well under market price;
2. a house needing some repairs, dirt cheap, in a great location;
3. a house in good condition, dirt cheap, in an ordinary location.

Not wanted there: plots (they rank on *Investment land*), small or partial
homes, homes needing heavy work, expensive homes, bad locations. On
**Investment land** the order is a large farm plot next to water and very
cheap, then a medium one, dirt cheap. These examples are a test
(`tests/test_scoring.py`), so the order holds whenever the weights change.

**Everything outside the Listings tabs scores each listing for the goal it
suits best** (`db.load_best`): the alerts, the report, the Offers shortlist and
the AI check. A flat worth letting and a cheap plot used to be judged as
somewhere to live, fall under the minimum score and never be mentioned. Each
says which goal it was scored for.

Every listing is sorted into a kind (Listings → *What*): home, urban plot,
rural plot, or other. Starts at 50.

**Amounts score smoothly.** Price, size, discount to local prices, €/m² of
land, bid-to-value ratio, price cuts and days left each move the score along
a curve (`scoring.py`, the `*_POINTS` lists), so €20,000 scores a little more
than €20,001 instead of jumping at a step.

- **Rejected (hidden, "rejected: …"):** unfinished buildings, properties not in the land register, occupied ones (any language), and land sold only together with another lot.
- **Skip (score 0):** fractional shares (`1/2`, `29/84`, `4986/100000`, *metade*, quota-parte, avos…), usufruct, and timeshares (*habitação periódica*, *multipropriedade*, *semana 37 de cada año*, *aprovechamiento por turno*, *multipropriété*…).
- **Homes:** up for good condition (*bom estado*, *renovado*…), **how far it
  is from town** (below), size up to about 150 m², and the discount to local
  prices per m². Down for
  needing some work, and a lot for an isolated location or heavy work
  (*ruína*, *para recuperar*…). Local prices in Portugal are the median price
  per m² of homes sold in each municipality (INE), from
  `data/pt_home_prices.csv`; refresh it with `python scripts/update_prices.py`
  on a PC that can reach ine.pt. Elsewhere, and for any municipality the file
  lacks, a small table of city prices is used. Each reason says which.
- **An old village house is not worth the town's median.** INE's median is
  mostly sound homes in town, so the local price is scaled per house before the
  discount is measured: condition (not stated 75%, some work 60%, heavy work
  35%), year built (1940 → 80%, 1980 → 90%) and distance from town (5 km →
  85%, 10 km → 70%). The reason says so: *57% below local prices (…; counted at
  54%: condition not stated, built 1937, 4 km from town)*.
- **Years on sale cost points.** Nobody bought it in all that time, which
  usually has a reason: up to −12 for years since the portal published it
  (Whitestar's detail page, read once per listing) and up to −8 for an old court
  case (the year in the case number).
- **A fração autónoma is a whole flat**, a home like any other (partial shares
  are *fração ideal*, *quota-parte*, and are skipped). One whose named use is a
  laundry, linen room, shop or garage is not a home, nor is a home's furniture
  (*recheio*) sold on its own.
- **Condition from the photos.** When the text says nothing about the state of
  a house, a vision model looks at its photos after a scan (the best homes, a
  few a scan, each once) and the reason says *(from the photos)*. By default an
  open model on this PC through [Ollama](https://ollama.com) (free and private:
  install it, then `ollama pull qwen2.5vl:3b`); or Claude with an Anthropic API
  key. Settings → Photo check. A home with no photos of its own, but a pin on the
  building (the sale's coordinates, the cadastre, or a pin you verified), is
  looked at with open pictures and no key: a [Panoramax](https://panoramax.fr)
  street photo when one was taken within 40 m, and the national aerial survey
  in Portugal (DGT), Spain (PNOA) and France (IGN). Germany and Italy have no
  single open aerial survey wired in, so only the street photo is asked for
  there. Only an obvious ruin — no roof, a collapsed roof, or missing walls —
  changes the score, and the reason says it came from an open aerial or street
  photo. A roof that is still on is noted and does not count as good condition:
  the inside was not in the picture. No picture, or a town pin, leaves the
  condition unstated. A listing shown at **85 or more** in any goal keeps its
  photos on this PC (the sale site takes them down afterwards) and its detail
  panel shows the whole gallery and the full description. Those listings are
  also the first to be placed and checked for climate.
- **Water from the map.** For a property with an exact position (the sale's
  coordinates or its street), OpenStreetMap is asked whether a river, stream,
  lake or reservoir is within 300 m; it counts like the words *junto ao rio*.
- **Local price by parish** where INE publishes one (the Porto and Lisbon
  areas, Setúbal, the Algarve, big cities); elsewhere the municipality's.
- **Unknown size** says *size unknown — ask* (−4), and a text that registers a
  property at the criminal registry is flagged *confirm with the court*.
- **Old court cases.** A Citius notice with no real sale date in a case from
  before 2023 is hidden (*Show → Hidden* lists it) unless you starred it or have
  an open letter about it. One with a date still to come stays, marked **Old case**.
- **Verify price.** A Portuguese or sealed-bid sale whose price is missing, is over
  70% under what homes there sell for, or (sealed bids) cannot be compared because
  the size is not stated is marked **Verify price**, and gets no sealed-bid bonus
  until that is settled.
- **Citius and e-leilões are one sale.** A Citius electronic auction is joined
  to its e-leilões page (case number, else municipality and exact base value):
  it gets the link, end date, photo and bids, and is listed once.
- **Reminders.** A starred listing gets a Telegram message three days before
  its sale ends and on the last day, with the 85% floor and the 5% cheque for a
  Portuguese sealed offer.
- **How far a house is from town.** "Good location" used to be guessed from
  words the listing often does not contain. When the property has a position on
  the map (its own coordinates, or the address found on OpenStreetMap) and the
  middle of its municipality's town has been looked up, the score uses the real
  distance: in the town is worth about as much as the old *centro* guess, 10 km
  out costs a little, and past 20 km the house is held down like an isolated one
  — a house nobody can reach services from is not what you are looking for. The
  panel shows it as *Distance to town*. A position no better than
  "municipality" is ignored (that pin **is** the town), and so is any distance
  over 40 km, which means the wrong town was found. Without a distance the old
  word-matching still applies.
- **Rural plots** (*Investment land*): size as a multiple of the minimum (1 ha
  by default; about 5× scores as large), next to water, and €/m² against the
  maximum (€0.50/m² by default). Both limits are in **Settings → What you are
  looking for**. The absolute price counts half for land: its €/m² already says
  how cheap it is.
- **What land goes for there.** A plot's price per hectare is also compared
  with what land actually sells for where it is: for French woodland the
  official SAFER forest price, and everywhere else the median asking price of
  the rural plots the scanner has itself seen in that district (at least 5 of
  them), else in that country. Asking prices, not sales, and only from the
  sites scanned — enough to say "cheap for around here", not what the land is
  worth, and the reason says which it is. Where neither figure can be named,
  nothing is claimed: a plot compared with the wrong kind of land shows a
  discount that is not there. A gap wider than 80% costs points instead of
  earning them, because it usually means a share, no access or a wrong area.
- **Building land resells to anyone**, not only to the neighbour, so an urban
  plot scores above rustic land on *Investment land* — the opposite of
  *Forestry*, where building land is dearer to hold and to plant.
- **Forestry is upside on a plot, not the only way it can rank.** A plot of
  10 ha+ in Portugal, Spain, France or Benelux says what a project on it would
  return a year (the Forestry tab's own figures) and scores a little higher for
  it. A 2 ha plot can still be a good buy; it simply has no forestry case.
- **A project is planned on the land budget.** Open a plot and the panel says what acquiring it costs against the land budget in Settings, what is left, and how many hectares of the crop the climate still allows that leftover plants. Over the budget, it says not to buy. The figures are estimates (transfer tax, the CAOF planting matrix, the crop model).
- **Carbon credits are not counted.** A crop's carbon is shown as "+ up to €… carbon if an eligible project is found — not counted". Selling credits needs a specific methodology, additionality, approval and a buyer; until a project like that is evidenced, the base case earns nothing from carbon, and land machines cannot reach earns nothing at all.
- **Inflation counts against you (3.5% a year).** Planting costs are brought forward to 2026 prices. Income (timber, cork, produce, grant premiums) stays at its published price, fixed in euros, so each later year is worth 3.5% less on top of the 3% for waiting. The Forestry return and the 20% goal are after inflation.
- **A confirmed grant is in the Forestry return; an unconfirmed one is only named.** `data/forest_grants.csv` lists the planting and replanting schemes with their legal text and the day they were checked: PEPAC C.3.2.1 in Portugal, the replanting aid in France. The panel names a grant that may apply and what to ask the forest service. A row marked confirmed, with a rate and a cost cap, adds its figure to the Forestry return as an estimate, and only if an application is approved. It does not set a bid and it never pays for the land. A partial row, an existing stand you keep, eucalyptus and a nut orchard stay unscored. The shipped rows are still partial, so nothing moves until the official amounts are read. Spain's grants are regional and not in the table yet. What is still to do is in `docs/forestry_grants_todo.md`.
- **Habitat is scored, never invented.** Natura 2000 / ZNIEFF from a stored
  site check, and Natura, REN or RAN named in the notice, cost the land and
  forestry scores because planting, felling and building normally need permits.
  A map miss is not "not protected". Eucalyptus is fire-prone; new planting is
  normally restricted in Portugal — converting to natives is the habitat case,
  not a timber crop.
- **Shops, garages, storage:** down.
- **Price:** up the lower the amount you would actually pay (current bid, else
  minimum, else price); down above about €60,000. Up for a deep bid-to-value
  discount, no bids yet and a price cut since first seen.
- **Sale:** a sealed-bid (*carta fechada*) sale is a great chance (+20, once its price needs no checking), and so
  is one where you name the price and none is published (+18). Up for forced
  and tax sales, a tiny minimum bid, ending soon. Down if occupied, no road
  access, or inheritance rights only.
- **On sale before:** when a property is back after an earlier round of its
  sale ended (same court case, same property; across Citius and e-leilões),
  nobody bought it then, so the seller is likely to take less. That is the
  first reason shown ("on sale before (ended 2026-08-12 at €40,000) — not
  sold then"), with "25% cheaper than the last round" when it is, and the
  listing's ⓘ panel links the earlier round. The scanner only knows rounds
  that ended since it was installed, so this finds more the longer it runs.

What is not the goal stays under the default minimum score (45), however good
the sale looks: other (at most 35), homes needing heavy work or in an isolated
location (40), and anything belonging to another goal — a plot on *My home*, a
home on *Investment land* (40, with the tab to look at instead). Small homes
and plots and expensive homes are held down along a curve: a 25 m² home at most
35, 40 m² at most 45, no limit from about 100 m²; a home at €60,000 at most
100, €75,000 at most 55, €90,000 at most 40. They are hidden unless you
shortlist them.

Words match whole words, accents ignored, and negations are understood:
*desocupado* is vacant, not occupied; *não necessita de obras* does not count
as needing work; *Casal do Mato* is not a *casa*; *Rio Maior* is a town, not a
river. A size spelled out in the notice is read too ("cincuenta y cinco metros
con sesenta y seis decímetros cuadrados", "190 metros cuadrados", "128 metri
quadri"). When the notice states no floor, one dwelling in Catastro is used,
and labelled as such; several dwellings are not added together. An Italian lot
marked *libero* or *occupato*, and a Spanish posesoria that names an occupant,
counts as vacant or occupied. A Spanish sale marked as the debtor's main home
counts as occupied, and the stricter bid rules for a main home are named. A sale
that cannot be visited is left off the lists. A Spanish cadastral reference,
including the one stored on the detail page, is used to place the building.
A French notice that names one parcel (section and number, or the 14-character
id) is placed on that parcel, and the cadastre's plot area is shown. Several
parcels, or two communes, are not given one pin. A listing at 85 or more is
also asked of France's national building database: the year and the use are
shown only when that parcel has a single building, and they do not change the
score. A German list that gives a postcode and a town ("78647 Trossingen") is placed
there; a street and a house number in that line are looked up as the building.
Two different towns in one lot are not given one pin. The town alone is an
approximate position: climate and distances say "about", and it is not treated
as the building's beach. Germany has no municipal rent series in the scanner,
so a rent is not invented from the town. The **AI check** is told the goal of the tab the listing came from, not
a mixture of all of them.

## Sources and their health

Many scrapers were written from a site's address without confirming the page
layout, and sites change. A scraper that silently finds nothing looks exactly
like "no listings today", so every run is recorded and the **Sources** page
says which state each is in: **ok**, **broken** (worked before, finds nothing
now), **never worked**, **blocked** (bot wall, closed site, or login-only — never
worked around), or **error** (HTTP/network, with the reason in plain words). Each
source also shows its kind (official / bank / aggregator / experimental) and
access mode. **Validate** checks the offline parser fixture when one exists;
**Live** makes one rate-limited request to the site's public page and stops at
a CAPTCHA or bot wall. A maintenance list ranks sources that used to yield
listings or offers but are degraded now. Offline fixtures live under
`tests/fixtures/sources/` (start with e-leilões); add one when you confirm a
parser. Failing sources are also listed in the report and the weekly Telegram
summary.

| Country | Sources |
|---|---|
| PT | e-leilões, Citius, leilosoc, BCP, Whitestar, CGD, Santander, BPI, Imobancos, Centro de Leilões, Bid Leiloeira · insolvency sellers: Solventium, VAMGO, VLeilões, Domus Legis, Exclusivagora, Leiloeira do Lena, Via Serumos, Onefix, Leiloport, Maximovalor, Leiloversátil, INLEX, LeilOn, Leilosil, C. Paraíso, Justavenda, Lex Leilões, Leilostar · town halls selling by sealed bid: Figueira da Foz, Leiria, Coimbra, Aveiro, Ílhavo, Vila Nova de Gaia, Viseu, Barreiro, Moita, Palmela, Portimão, Mafra, Montijo · portals: Imovirtual, Custo Justo, Casa Sapo, OLX, Decisões e Soluções, Predimed, Crédito Agrícola (the bank) · *idealista (Selenium, on request)* · Portal das Finanças (with your account: Settings → Accounts) · not scanned: Novo Banco (portal closed), Segurança Social property (IGFSS: its list was empty in Dec 2026) |
| ES | BOE subastas (includes AEAT tax auctions), Servihabitat (cheapest 20 per province), Haya · public bodies: the State (Hacienda), BOE notices, the public tenders platform · portals: Tecnocasa, Subastas Procuradores, Pisos Embargados (banks' homes), Urbaniza · not scanned: Sareb (bot wall); SubastasActivas (aggregator, largely the same as BOE; on request) |
| FR | Licitor, Enchères Publiques, Info-Enchères, Enchères Immobilières · public bodies: Agorastore · notaries: Immonot, and its 36h online offers, 36 Heures iMMO · portals: Arthurimmo, Immoregion, Repimmo, Bien'ici, Être Proprio, French-Property, Maison à vendre · not scanned: Capifrance, Orpi (their robots.txt says no) |
| IT | astegiudiziarie, PVP Giustizia (search API), Astalegale (search API) · sealed or written offer: Agenzia del Demanio (the State), Ferservizi (the railways), Rete Aste Notarili · portals: Tecnocasa, Tecnorete, Gabetti, Quimmo · not scanned: ATER Verona (its homes are for first-home buyers only) · not scanned: Gobid Real (bot wall) |
| DE | zvg-portal (courts; the price is the court's valuation) · auction houses: DGA, SGA, NDGA, WDGA · public bodies: BImA, Bavaria and NRW · portals: immobilien.de, ohne-makler.net, 1a-Immobilienmarkt · not scanned: justiz-auktion (no property left); zwangsversteigerung.de (blocks scrapers; same lots as zvg-portal) |
| NL | openbareverkoop (each lot's page: size, year, use, date), veilingnotaris + vastgoedveiling (one platform, read as one; also its German lots) · not scanned: veilingbiljet (the same lots as openbareverkoop) |
| BE | Immoweb, Immovlan, ERA, the notaries · written offer: Finimmoweb (the State), SPW Finances (Wallonia) · not scanned: Zimmo (robots.txt says no to its filtered search) |
| AT | Ediktsdatei (courts) |
| HR · PL | e-oglasna, FINA · komornik · not scanned (bot wall or broken certificate): biddit (BE), eauction (GR), ANAF (RO), DLS (CY) |
| EU | Green-Acres (FR, PT, ES, IT) · *CourtBid via Apify (needs `apify_token` in config.json, on request)* |

Polish and Romanian sites price in PLN/RON; only amounts marked € are read.

A site behind a bot wall (Cloudflare, Incapsula, an F5 firewall) is not worked around: it leaves the
default scan with the reason written next to it in `sources/`, and can still be run by name.

## Alerts

Set up in **Settings**:

- **Telegram** — new listings above a score (one message each, or one digest
  when there are more than 5), a twice-daily list of sales ending within 4 days
  with no offer sent, a weekly summary, and a message when you mark an offer won.
  Each new-listing message has **☆ Shortlist** and **✕ Dismiss** buttons (then
  **↩ Undo**), which do the same as in the app. Send **/top** for the best
  listings you have not decided on yet. While the app is open a tap works in
  seconds; when it is closed, the background task handles it on its next round
  (every 30 minutes). Only your own chat (the Chat ID in Settings) can use them.
- **Price cuts** — when a listing's *valor base* falls by 5% or more between
  scans, Telegram says so with the old and the new price: <s>€40,000</s> →
  **€32,000**. Anything on your shortlist counts whatever it scores; everything
  else from score 60 up. Both numbers are in Settings → Telegram alerts. A bid
  going up is an auction working, not a discount, so it is not a cut. Each cut
  is sent once, and a second, deeper cut later is sent again.
- **Information requests, prepared for you** — after a scan, for strong sales
  (score 75+, at least 5 days before the end) where the recipient's e-mail is
  known (the agente de execução on e-leilões, the court on BOE, the seller's
  lawyer on licitor), the app prepares the information request and sends it to
  Telegram with **✉ Send**, **📄 Show letter** and **✕ Skip**. Nothing is sent
  until you tap Send; it then goes from your e-mail account with its PDF and
  appears under Offers → Sent. At most 5 new ones a day, each sale once.
  Settings → Information requests. It needs Telegram, the e-mail account, and
  your name and e-mail.
- **E-mail** — the same new-listing alerts by SMTP. The same account sends letters from the Offers page.

Each listing is alerted once per channel; a failed send is retried next time.
A price cut is the one thing that can be sent about the same listing twice,
because a second cut is news again.

## Backup

Everything you have decided — the shortlist, the offers, the letters, the whole
history — is in `auctions.db`, on this PC only. **Settings → Backup** takes a
folder that is *not* on this PC (a OneDrive or Dropbox folder, another drive, a
memory stick) and copies the database there **once a day**, keeping the last 14
copies. **Back up now** does it immediately.

The copy is made with SQLite's own backup, so it is a whole, working database
even if the app is busy. To go back to one: close the app, then rename the copy
to `auctions.db` in the app's folder. The app also keeps a few copies in
`backups/` before each update — those are on the same disk, so they do not help
if the PC does.

## Files

| | |
|---|---|
| `auctions.db` | Everything found, your decisions and your offers. Settings → Backup copies it off this PC. |
| `config.json` | Your settings (written by the Settings page). |
| `reports/` | The latest report (`.md`, `.docx`, `.pdf`). |
| `app.log`, `scheduler.log` | What the app and the background task did. |

All of these stay on your computer and are ignored by git.

## Command line (optional)

Everything the app does is also available from a terminal:

```bash
python scraper.py --country PT           # scan Portugal and write the report
python scraper.py --country ES,FR        # several countries
python scraper.py --source citius        # one source
python scraper.py --list-sources
python scraper.py --health               # the Sources page, in the terminal
python scraper.py --report-only
python scraper.py --cartas --cartas-top 20   # batch: PDF letters for active Citius sales
python scraper.py --check-active         # which Citius processes are still "Em venda"
python scraper.py --analyze              # Claude verdicts on the top 25
python scheduler.py due | tick | status  # the timetable
python dashboard.py                      # the web interface without the desktop window
```

## Development

```
app.py          desktop launcher      dashboard.py   Flask routes (templates/, static/)
updater.py      updates from GitHub
pipeline.py     the one scan routine  sources/       one module per country + registry
db.py           schema, load_listings common.py      HTTP, parsing, matching
scoring.py      the score             letters.py     the one letter builder (+ PDF)
costs.py        taxes, fees, work     prices.py      local €/m² (data/pt_home_prices.csv)
cartas.py       Citius batch letters  report.py      report files
analysis.py     Claude calls          ics_export.py  calendar files
geo.py          map positions, towns  listing_info.py  the ⓘ panel
cadastre.py     parcel from the notice photos.py       photo check, kept photos
scheduler.py    timetable             telegram_alert.py, notifications.py
```

`requirements-dev.txt` includes `requirements-climate.txt`, the optional
libraries the climate check reads its maps with. The app runs without them;
it then scores listings without the climate.

The **Climate** panel (listing details and Offers) grades a place excellent /
good / caution / poor from those maps: heat by 2071-2100, the 100-year flood,
permanent water (a benefit only where it does not flood), water stress, past
fires and fire danger. A reading belongs to the pin it was taken at. When that
pin moves, the next scan reads the climate again for the new spot. From a town
or parish position it says "approximate" and never grades poor on local risks.
It is a planning risk indicator, not a survey, an insurance assessment, or
legal or environmental due diligence. The former AI bid guardrail is retired:
the AI check no longer suggests bids, so there is nothing for it to lower.

Every listing's ⓘ panel says how exact its **location** is: exact (the sale's
coordinates, the cadastre, or a position you verified), street, village or
parish, municipality, or unknown. It also says what the checks are good for at
that level. **Verify location** takes coordinates (or a Google Maps link), an
address (looked up on OpenStreetMap) or, in Spain, a cadastral reference.
A French parcel is read from the notice on the next scan; this box does not
look one up. Your position comes first, the scanner's own is kept beside it,
and each change is logged. On Offers, an offer for a listing placed only at its town warns you;
with Settings → Location check set to "ask my reason", it is sent or logged
only with a reason, which is kept with the offer.

Each sale on Offers has a **due-diligence checklist** that follows how it is
sold (Portugal court / e-leiloes / bank, Spain BOE / bank, France court,
Germany ZVG, Italy court, Netherlands executieveiling, or a generic list), with
rural-land items for plots. You set each item to not started, requested,
verified, not applicable or a concern, with notes, a link or document
reference, a date and who checked it; every change is logged. Items that block
(the land registry and charges by default; Settings → Due-diligence checklist
changes them) must be verified or not applicable before an offer is sent or
logged, or you give a reason, which is kept with the offer along with the
checklist summary. "Checklist PDF" prints it. It is your own record, not legal
advice.

The **maximum bid** calculator (Listings ⓘ and Offers) turns the local median
price (or your rural €/m² target), the taxes and fees, the renovation bands, a
risk and climate reserve and your Settings → Maximum bid policy into a
recommended bid and an absolute maximum, shown as a waterfall. It never changes
an amount you type; when you send a different figure the difference is kept
with the offer. It is an estimate from local medians, not a valuation.

The **Outcomes** page summarises how your offers did (won / lost / cancelled /
no response) by country, source, sale method, property kind, score band and
bid-to-value band, with median days from discovery to submission and a
feedback list for scoring — weights are never changed automatically. Optional
fields on each offer (winning bid, all-in cost, lost reason, diligence
blocker, occupancy/title/access/condition found) feed that page. An anonymised
CSV export stays on this PC.

Rural listings get a non-binding **Climate & Land Stewardship Plan** on
Listings → ⓘ (risks, opportunities, 90-day and 3-year actions, questions for
local advisers, planning-allowance costs). It uses the climate maps and
location confidence only; cork/oak or riparian ideas are labelled "verify
locally". Export as Markdown, PDF or Word. Settings → Stewardship can also
show it on homes and urban plots.

```bash
pip install -r requirements-dev.txt
python -m pytest -q          # offline: the suite refuses network access
                             # includes a start on 20,000 listings under a memory limit
python -m pyflakes *.py sources/ tests/ scripts/

# Optional, dev-only: the Listings page in headless Chromium
pip install -r requirements-browser.txt
python -m playwright install chromium     # downloads the browser once
REQUIRE_BROWSER=1 python -m pytest -q tests/test_browser_*.py
```

The browser tests answer every request in-process from a temporary database
(no site is contacted) and are skipped where Playwright is not installed;
`REQUIRE_BROWSER=1` makes a missing browser a failure instead. They cover late
and aborted reads, note saves and leaving with an unsaved note, refreshes that
keep open details and drafts, focus when a listing leaves the results,
the property drawer (focus, late answers, `?property=`, dismissal, the photo viewer), saved
searches (storage failures, other tabs, what is never saved) and the card layout, Back/Forward, keyboard sorting and menus, and hostile IDs and titles. The note
store and details cache also run in Node when it is installed
(`tests/test_batch04_frontend_state.py`, `tests/test_batch05_details_cache_order.py`), and so does the
saved-search store (`tests/test_batch08_saved_searches.py`).
None of this replaces checking the desktop window, a screen reader, 200% zoom
or contrast by hand. CI
runs the suite on Windows and Ubuntu on every push, and the browser tests in a
separate Ubuntu job. Rules for AI agents working here: [AGENTS.md](AGENTS.md).

## License

MIT
