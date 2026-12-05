# Run book

This file is for a person or an automation agent who keeps the collection going, checks it, or adds a source. Read `README.md` first. It says what the collection is and how it is organized.

## Rules that must not be broken

1. **Official sources only.** A reader opens the gazette's own official service. It does not read news sites, law firm summaries, mirrors or archives run by anyone else.
2. **Respect a refusal.** The reader in `sgore/core.py` reads each site's `robots.txt` and stops when the site does not allow an address. Do not remove that check. Do not change the name the collector gives itself to look like a browser. Do not use a proxy, a cache or a second address to get around a refusal. A refused site is written down as refused.
3. **Read slowly.** Keep the wait between requests to one site at 1.5 seconds or more. When a site answers with status 429 or stops answering, the reader slows down by itself. Do not remove that. A site that needs a slower pace from the start goes into `SLOWER_SITES` in `sgore/core.py`.
4. **Store the index, not the full text.** A record holds a title, identifiers, the issuing body and links.
5. **Leave private persons out.** Do not collect insolvency notices, notices about the estates of people who have died, or other notices about private persons.
6. **Never edit a file under `data/` by hand.** Only the collector writes there. A hand edit breaks the hashes.
7. **Never rewrite history.** Do not force a push and do not delete commits. The commit history is the record of when each file was collected.
8. **Keep the checks passing.** Run `python3 -m unittest discover -s tests` before every commit that changes code.

## How the collection runs by itself

The workflow `.github/workflows/collect.yml` (named **Collect official gazette indexes**) does the collecting on GitHub's machines.

- It has one job for each source. The jobs run at the same time.
- Each job collects the last three days again, then walks back month by month, newest first, for up to 320 minutes.
- Finished dates are skipped. A new run carries on where the last one stopped.
- Each job saves its work to the branch every few minutes with `tools/save.sh`.
- When all jobs are done, the `index` job rebuilds `data/STATUS.md`, `data/coverage.csv` and `data/SHA256SUMS` and checks every hash.
- Only one job for each source runs at a time. A newer run waits for the older one.

A run starts in three ways:

1. **By itself, four times a day,** once the workflow file is on the main branch.
2. **By hand:** Actions tab, choose **Collect official gazette indexes**, press **Run workflow**. The box `sources` takes names separated by commas. Leave it blank for all sources.
3. **On a branch whose name starts with `claude/`:** change the file `requests/run.txt` and push. Any change to that file, or to `requests/backfill.txt`, starts a run.

## How far back it goes

`requests/backfill.txt` holds one line, such as `oldest=1950-01`. Each source walks back to that month. A source stops earlier by itself in two cases: its service says it has nothing older, or six months in a row had no issue at all.

To go further back, change the month in that line. To stop at a later month, change it the other way. Nothing that is already collected is removed.

## How to see what happened

- `data/STATUS.md` adds up each source: first date, last date, dates with an issue, records, marked records.
- `data/coverage.csv` has one line per source and month.
- In the Actions tab, the log of each job ends with one line that says why that source stopped, for example `es_boe: the time for this run was used up in 2009-03.`
- `data/<source>/<year>/<month>/manifest.json` says what happened on each date, with the note the service gave when a date failed.

## How to check the collection

```
python3 -m sgore.index --check      # rebuilds the three files above, then recomputes every hash
sha256sum -c data/SHA256SUMS        # checks every data file against the list
```

Both must end without a problem. If a problem is reported, do not repair the file by hand. Collect that date again:

```
python3 -m sgore.collect --sources <source> --dates <YYYY-MM-DD>
```

## How to add a source

1. **Find the official service.** Look for the gazette's own site, and on it a daily index, a data service or a feed that lists the items of one date.
2. **Ask whether the site lets the collector in.** Add one line to the list in `tools/probe.py` and run the **Probe official services** workflow. Read its log. If the result is `refused`, stop and write the source down in the list at the end of this file.
3. **Write the reader** in `sgore/sources.py`. A reader is one function that takes the shared reader and a date and returns a list of records:

   ```python
   def xx_gazette(reader, day):
       status, body = reader.get("https://official.example/index?date=" + day)
       if status == 404:
           return []                      # no issue on that date
       _answered(status)                  # any other status than 200 is a failure
       return [record(source="xx_gazette", government="...", region="...", gazette="...", issue_date=day,
                      native_id=..., title=..., official_link=...)
               for item in ...]
   ```

   - Return an empty list when the date has no issue.
   - Raise `NotAvailable("...")` when the service does not offer the date at all.
   - Check that each item belongs to the date that was asked for. Several sites show another date when the date asked for has no issue.
   - Use `reader.get(url, reuse=True)` for an answer that does not depend on the date, such as a list of a whole year.
   - When the service can answer for a whole range of dates in one question, also write a function that takes the first and the last date and returns the records of each date, and register it in `RANGES`. The walk back then asks once for a block of months and falls back to the reader for single dates when the range does not work.
4. **Register it** at the end of `sgore/sources.py`, in `SOURCES`.
5. **Add a check** in `tests/test_offline.py` with a small made-up answer in the shape of the real one. Run the checks.
6. **Collect one date** and read the result:

   ```
   python3 -m sgore.collect --sources xx_gazette --dates 2026-11-20 --out /tmp/try
   gunzip -c /tmp/try/xx_gazette/2026/11/2026-11-20.jsonl.gz | head
   ```

   A computer that cannot reach the site can do this step through the workflow, with the `sources` box set to the new name.
7. **Add the source to the table in `README.md`.**

## Work that is waiting

### Sources that answered and need a reader

What was found on December 4 and 5, 2026 from GitHub's machines:

| Government | Official address | What was found |
|---|---|---|
| Croatia | `https://narodne-novine.nn.hr/search.aspx?sortiraj=4&kategorija=1&godina=<year>&broj=<issue>&rpp=200&qtype=1&pretraga=da` | The page of one issue lists its items with links under `/clanci/sluzbeni/`. The home page lists the issues of each year with their dates, so a reader has to match a date to its issue numbers first. |
| Ireland | `https://www.irisoifigiuil.ie/archive/<year>/<month>/<day>/IR<day><month><two-digit year>.html` | One page for each issue, on Tuesdays and Fridays. The shape of the page was not read yet. `https://www.irishstatutebook.ie/eli/<year>/si/` lists every statutory instrument of a year with its title and without a date. |
| Finland | `https://opendata.finlex.fi/finlex/avoindata/v1/akn/fi/act/statute/list?format=json&startYear=<year>&endYear=<year>` | The list gives the address of each statute and no title or date. Each statute has to be opened for those. |
| Estonia | `https://www.riigiteataja.ee/api/oigusakt_otsing/1/otsi` | The search service answers with titles, types and issuers. The names of its date filters were not found yet. |
| Denmark | `https://api.retsinformation.dk/v1/Documents?date=<date>` | Answered with status 400 for two dates. The right form of the request was not found yet. |
| Russia | `http://publication.pravo.gov.ru/api/Documents` | Answered with status 400. The right form of the request was not found yet. |
| Hong Kong | `https://egazette.gld.gov.hk/en/list-of-gazette` | The page is built inside the browser. The data service behind it was not found yet. |
| Singapore | `https://www.egazette.gov.sg/egazette-browse/` | The page is built inside the browser. The data service behind it was not found yet. |
| Taiwan | `https://gazette.nat.gov.tw/egFront/index.do` | The portal answered. The daily list was not found yet. |
| New Zealand | `https://gazette.govt.nz/` | The home page lists notices with their dates. The address of the search by date was not found yet. |
| Colombia, Peru, Portugal, Czechia, Saudi Arabia, Kenya, South Africa | see `tools/probe.py` | The site answered. Nothing more was read yet. |

### Sources that are read and can be improved

- **France, older issues.** The daily files in the open data folder cover a few weeks. The folder also holds one large yearly file (its name starts with `Freemium_jorf_global`). A tool that reads that file once, and keeps only the table of contents of each issue, would add every older French issue.
- **Ranges for more sources.** The European Union, Switzerland, Luxembourg and The Gazette are asked for a whole range of dates in one question (`RANGES` at the end of `sgore/sources.py`). Austria's and Australia's services can be asked the same way. Both are already finished back to their start, so this matters only for the daily collection.
- **Argentina, older years.** The Ministry of Justice publishes a data set of national legislation named Infoleg on datos.jus.gob.ar. Its catalogue service is closed to automated readers by `robots.txt`. Whether the data files themselves may be fetched was not tested.
- **Argentina.** The site answers with status 429 after about forty requests in a few minutes. The reader asks it every fifteen seconds and stands still when the site says so. The request log in the manifest keeps what the site said about when to come back (`retry_after`), which shows the pace the site allows.
- **Austria.** The reader uses the part of the service that starts in 2004 (`Applikation=BgblAuth`). Older issues are in other parts of the same service.
- **European Union.** For dates before October 1, 2023 the series of each act (L or C) is not filled in.
- **United States.** Only the Federal Register is read. The registers of the states and territories each need their own reader.
- **Repository size.** On December 5, 2026 the repository was about 730 megabytes. GitHub advises keeping a repository under 1 gigabyte and strongly advises staying under 5. Each collecting job fetches only the code and its own source folder. The `index` job fetches everything.

### Sources that refuse, and what that means

Brazil (in.gov.br), Belgium, Chile, China's Ministry of Commerce page, Japan's daily pages, the Netherlands' search service, Norway and the Philippines do not allow automated readers at the addresses that were tried. Germany and India could not be reached from GitHub's machines. Do not work around these. Two honest routes remain: a person reads the gazette in a browser, or the owner of this repository registers for the data access that some of these governments offer (Brazil's is named INLABS) and a reader is written for that access.
