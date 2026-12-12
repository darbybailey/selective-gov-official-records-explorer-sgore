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

- It has one job for each source, 27 in all. GitHub runs about twenty jobs at the same time, and the others wait their turn.
- Each job collects the last three days again, then walks back month by month, newest first, for up to 320 minutes.
- A job for France, Austria or Germany first takes in the large file or long list that its service offers for older years, if that was not done yet. What was taken in is written down in `data/<source>/bulk.json`. To take one in again, delete its entry from that file.
- Finished dates are skipped. A new run carries on where the last one stopped.
- A date of a service that lists acts late is asked for again on every run until it has settled (`DAYS_TO_SETTLE` in `sgore/sources.py`).
- Each job saves its work to the branch every few minutes with `tools/save.sh`.
- When all jobs are done, the `index` job rebuilds `data/STATUS.md`, `data/coverage.csv` and `data/SHA256SUMS` and checks every hash.
- Only one job for each source runs at a time. A newer run waits for the older one.

A run starts in three ways:

1. **By itself, four times a day,** once the workflow file is on the main branch.
2. **By hand:** Actions tab, choose **Collect official gazette indexes**, press **Run workflow**. The box `sources` takes names separated by commas. Leave it blank for all sources.
3. **On a branch whose name starts with `claude/`:** change the file `requests/run.txt` and push. Any change to that file, or to `requests/backfill.txt`, starts a run.

## How far back it goes

`requests/backfill.txt` holds the plan. The line `oldest=1950-01` names the month at which every source stops walking back. A line such as `oldest.pl_journals=1918-01` names another month for one source. Use such a line for a service that holds older years, and for a service that is known to start later, so that it is not asked questions that cannot have an answer.

A source stops earlier by itself in two cases: its service says it has nothing older, or a number of months in a row had no issue at all. That number is 6 for a source that is asked date by date and 120 for a source that is asked once for a whole month or year. `EMPTY_MONTHS_THAT_END_THE_WALK_FOR` in `sgore/sources.py` names another number for single sources. Poland's is 72, because its journals did not appear from 1940 to 1943.

To go further back, change a month in the plan. Nothing that is already collected is removed.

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
2. **Look at what the service answers.** Write the addresses into `requests/look.txt`, one on each line, and push that file on a branch whose name starts with `claude/`, or run the **Look at official services** workflow by hand. Read its log. `tools/look.py` describes the options: it can print the start of an answer, the places where a pattern matches, the links on a page, the shape of a JSON answer, and it can fill in a search form. It reads the site's `robots.txt` first. If the result is `refused`, stop and write the source down in the list at the end of this file.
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
   - Check every date that a service gives against the range that was asked for (`_inside`). Several services ignore a range that they do not understand and answer with their newest items.
   - When the service offers a long list that is sorted newest first and split into pages, use `_rows_of_paged_list`. It finds the pages of a month without reading the whole list.
   - When the service offers older years only as one large file or one long list, write a function that takes it in and register it in `BULK`.
   - When the service lists an act days or weeks after its date, name the number of days in `DAYS_TO_SETTLE`.
   - When a reader is corrected and the older version finished dates wrongly, raise `VERSION` in `sgore/core.py` and name the source in `ASK_AGAIN_BEFORE`. Those dates are then asked for once more.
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

What was found in December 2026 from GitHub's machines:

| Government | Official address | What was found |
|---|---|---|
| Ireland | `https://www.irishstatutebook.ie/eli/<year>/si/` | The page lists every statutory instrument of a year with its number and title and without a date. The page of one instrument, `https://www.irishstatutebook.ie/eli/<year>/si/<number>/made/en/html`, holds the date on which it was made (`eli:date_document`) and the sentence that says in which issue of Iris Oifigiúil its making was published. A reader has to open about seven hundred pages for one year. |
| Finland | `https://opendata.finlex.fi/finlex/avoindata/v1/akn/fi/act/statute/<year>/<number>/fin@` | The answer for one statute holds its title and the date on which it was published (`datePublished`). The list of a year gives addresses only. A reader has to open about two thousand statutes for one year. |
| Hungary | `https://magyarkozlony.hu/?year=<year>&month=<month>` | The page lists the issues of a month, ten to a page, each with its date (`datePublished`) and a link to the file of the issue. The list names whole issues, not the acts inside them. |
| Vietnam | `https://congbao.chinhphu.vn/cong-bao.htm` | The page lists the newest issues of the Công báo, each with its number and date. The page of an issue links to its documents. How to reach older issues was not found. |
| Estonia | `https://www.riigiteataja.ee/api/oigusakt_otsing/1/otsi` | The search service answers with titles, types and issuers. The names of its date filters were not found. |
| Denmark | `https://api.retsinformation.dk/v1/Documents?date=<date>` | The service answers only between 03:00 and 23:45 Danish time and gives the changes of recent days. The gazette site lovtidende.dk builds its pages inside the browser. |
| Hong Kong | `https://egazette.gld.gov.hk/en/list-of-gazette` | The page is built inside the browser. The data service behind it was not found. |
| Singapore | `https://www.egazette.gov.sg/egazette-browse/` | The page is built inside the browser. The data service behind it was not found. |
| Israel | `https://knesset.gov.il/Odata/ParliamentInfo.svc/KNS_IsraelLaw` | The Knesset's data service lists laws with their dates of publication. Which of its lists matches the gazette was not worked out. |
| Greece | `https://diavgeia.gov.gr/opendata/search.json` | The transparency portal lists every administrative act of the state, several thousand a day. A reader would need a narrow choice of kinds of act. |
| Colombia, Costa Rica, Portugal, Saudi Arabia, Slovakia, South Korea, Uruguay | the gazette site of each | The site answered. The page is built inside the browser or holds the whole issue as one text, and no list of items was found. |

### Sources that are read and can be improved

- **Italy.** The reader takes the main issues of the Serie Generale. Each issue page also names its supplements, which are not read. The other series (Corte costituzionale, Unione europea, Regioni, Concorsi, Contratti pubblici) are not read.
- **Germany.** The Federal Law Gazette before 2023 is not on recht.bund.de.
- **Japan and Sweden.** Both sources list laws as wholes and leave out laws that only amend. Japan's gazette pages refuse automated readers, and Sweden's own gazette site answers with status 403.
- **Kenya.** The lists name whole issues. The notices inside an issue are in the file of the issue.
- **Russia.** Only the federal parts are read. The part for the regions holds about eight hundred acts a day.
- **Croatia.** The part for announcements is left out because it holds notices of companies and private persons.
- **Argentina.** The site answers with status 429 after about forty requests in a few minutes. The reader asks it every fifteen seconds and stands still when the site says so, which comes to about one request every two minutes. The Ministry of Justice publishes a data set of national legislation named Infoleg on datos.jus.gob.ar. Its catalogue service is closed to automated readers by `robots.txt`.
- **European Union.** For dates before October 1, 2023 the series of each act (L or C) is not filled in.
- **United States.** Only the Federal Register is read. The registers of the states and territories each need their own reader.
- **Ranges for more sources.** Austria's and Australia's services can be asked for a whole range of dates in one question. Both are finished back to their start, so this matters only for the daily collection.
- **Repository size.** The collection grows with every source and year. GitHub advises keeping a repository under 1 gigabyte and strongly advises staying under 5. `data/STATUS.md` says how many records there are. Each collecting job fetches only the code and its own source folder. The `index` job fetches everything.

### Sources that refuse, and what that means

These do not allow automated readers at the addresses that were tried: Belgium, Brazil (the gazette on in.gov.br, the search service of LexML and the open data of the Senate), Chile (the gazette, and the law service of the Library of Congress asks for a key), China's Ministry of Commerce page, Japan's daily gazette pages, Malaysia, the Netherlands' search service, New Zealand's gazette search, Norway, the Philippines and Singapore's statutes site. Czechia, India, Indonesia, Slovenia and Taiwan could not be reached from GitHub's machines. Do not work around these. Two honest routes remain: a person reads the gazette in a browser, or the owner of this repository registers for the data access that some of these governments offer (Brazil's is named INLABS, and Chile's law service gives out keys) and a reader is written for that access.
