# selective-gov-official-records-explorer-sgore

A collector that reads official government gazettes issue by issue, keeps the list of items of every issue, and hashes everything it keeps.

An official gazette is the journal in which a government publishes its new laws, rules and notices. The Federal Register is the gazette of the United States federal government. Nearly every country has one.

**What the collection holds right now is in [`data/STATUS.md`](data/STATUS.md).** That file is rebuilt after every run.

## Rules the collector follows

- **Official sources only.** Each reader opens the gazette's own official service. It never reads news coverage or a copy on another site.
- **A site's refusal is respected.** The collector reads a site's `robots.txt` first and does not open an address that the file does not allow. When a site refuses, the refusal is written into the manifest and no other route is tried.
- **It reads slowly.** It waits between requests to the same site, and it names itself in every request. Where a site asks for a longer wait, answers that the collector asks too often, or stops answering, the collector slows down for that site.
- **It stores the index of an issue**, which is the list of items with their titles, identifiers and links. It does not store the full text of each item.

## How the collection is organized

```
data/
  STATUS.md                     what the collection holds, added up for each source
  coverage.csv                  one line per source and month: dates collected, records, marked records
  SHA256SUMS                    the SHA-256 hash of every data file
  <source>/<year>/<month>/
    <date>.jsonl.gz             the records of one date, one JSON object per line, compressed with gzip
    manifest.json               what happened on each date of that month, with every hash and every request
    selected.jsonl              the records of that month that carry a mark, as plain text
```

For example, Spain's issue of November 20, 2026 is `data/es_boe/2026/11/2026-11-20.jsonl.gz`.

Each record has these fields: `source`, `government`, `region`, `gazette`, `issue_date`, `issue`, `section`, `issuing_body`, `type`, `native_id`, `title`, `summary`, `official_link`, `document_link`, `record_sha256` and `marks`.

The file of a date is written once. It changes only when the gazette's issue of that date reads differently in a later collection. When a later attempt fails or finds nothing, the earlier collection is kept and the manifest notes the later attempt.

Each date in a manifest has one of these statuses:

| Status | Meaning |
|---|---|
| `collected` | The issue was read and its records are in the file of that date. |
| `no items found` | The service answered and had no issue for that date, as on most weekends. |
| `not available` | The service does not offer that date, for example because it is older than what the service keeps. |
| `refused` | The site does not allow automated readers. Nothing was collected. |
| `failed` | The attempt did not work. A failed date is tried again on later runs, three times in all. |
| `postponed` | The site asked the collector to slow down. The date is tried again on the next run. |

To read one file on a computer:

```
gunzip -c data/es_boe/2026/11/2026-11-20.jsonl.gz | head
```

## Hashes

- `record_sha256` in each record is the SHA-256 hash of the record's content fields, written as JSON with sorted keys.
- `content_sha256` in the manifest is the hash of a date's records as text, and `file_sha256` is the hash of the compressed file.
- `sha256` in each request entry of the manifest is the hash of the exact answer the official service gave.
- `data/SHA256SUMS` lists the hash of every data file, so the hash of that one file fixes the whole collection.

To check everything:

```
sha256sum -c data/SHA256SUMS        # every data file against the list
python3 -m sgore.index --check      # every file and every record against the manifests
```

## Marks

A mark is a hint that a person should look at a record. Marks are made only from the words of the title, the summary and the type line of a record, so they can be wrong in both directions. The word lists are in `sgore/select.py` and cover English, Spanish, Portuguese, French, German, Polish, Turkish and Chinese to different depths.

| Mark | Meaning |
|---|---|
| `names_the_united_states` | A gazette outside the United States names the United States. |
| `names_a_us_state` | A gazette outside the United States names a United States state. |
| `trade_measure` | Words such as anti-dumping, tariff, safeguard or export control. |
| `materials_or_structures` | Words such as steel, aluminium, titanium, rare earths, semiconductors, alloys, cement or polymers. |
| `aerospace` | Words such as aerospace, aeronautics, spacecraft or satellite. |

## Sources in this version

| Name | Government | Gazette | Official service that is read | Oldest date that answered in a test |
|---|---|---|---|---|
| `us_federal_register` | United States | Federal Register | federalregister.gov documents service | January 1994 |
| `ca_gazette` | Canada | Canada Gazette, Parts I, II and III | gazette.gc.ca index page of each issue | January 2012 |
| `mx_dof` | Mexico | Diario Oficial de la Federación | dof.gob.mx daily index pages for the morning, evening and extraordinary editions | January 2005 |
| `br_dou` | Brazil | Diário Oficial da União, Seção 1 | in.gov.br daily reading page. The site refuses automated readers, so nothing is collected. | none |
| `ar_boletin` | Argentina | Boletín Oficial de la República Argentina, Primera Sección | boletinoficial.gob.ar daily page of the first section | January 1990 |
| `eu_official_journal` | European Union | Official Journal of the European Union | Publications Office query service | March 2010 |
| `es_boe` | Spain | Boletín Oficial del Estado | boe.es open data daily summary | January 1961 |
| `fr_jorf` | France | Journal officiel de la République française | DILA open data folder of daily files | the last few weeks only |
| `ch_fedlex` | Switzerland | Bundesblatt and Amtliche Sammlung des Bundesrechts | Fedlex query service | January 2000 |
| `lu_legilux` | Luxembourg | Journal officiel du Grand-Duché de Luxembourg | Legilux query service | January 2000 |
| `pl_journals` | Poland | Dziennik Ustaw and Monitor Polski | api.sejm.gov.pl legal acts service | January 2021 |
| `uk_legislation` | United Kingdom | New legislation | legislation.gov.uk daily feed | January 2000 |
| `uk_gazette` | United Kingdom | The Gazette, notices of the state and of public bodies | thegazette.co.uk notice feed | January 2021 |
| `au_legislation` | Australia | Federal Register of Legislation | api.prod.legislation.gov.au titles service | January 2006 |
| `at_bgbl` | Austria | Bundesgesetzblatt für die Republik Österreich | data.bka.gv.at legal information service | November 2026 |
| `tr_resmi_gazete` | Türkiye | Resmî Gazete | resmigazete.gov.tr daily index page | November 2026 |
| `cn_state_council` | China | State Council policy releases | gov.cn list of policy releases | the dates that the list holds |

The last column says only what a test on December 4 and 5, 2026 showed. A service may hold older dates than the oldest one that was tested. The walk back finds the real start of each service by itself.

## How the collection runs

The workflow **Collect official gazette indexes** gives each source its own job, and the jobs run at the same time. A job first collects the last three days again. Then it walks back month by month, newest first, until its time is used up or nothing is left. Every finished date is skipped, so each run carries on where the last one stopped.

- The walk back stops at the month named in `requests/backfill.txt`.
- A source also stops by itself when its service says it has nothing older, or after six months in a row with no issue at all.
- The European Union, Switzerland, Luxembourg and The Gazette are asked for a whole range of dates in one question, which needs far fewer requests than asking date by date.
- Once this workflow is on the main branch, GitHub starts it four times a day by itself. To stop that, delete the two `schedule` lines in `.github/workflows/collect.yml`.
- It can also be started by hand: open the **Actions** tab, choose the workflow and press **Run workflow**.

On a computer with Python 3.9 or later (there are no packages to install):

```
python3 -m sgore.collect --sources es_boe --dates 2026-11-20,2026-11-21
python3 -m sgore.collect --sources es_boe --recent 3 --backfill --plan requests/backfill.txt --minutes 60
python3 -m sgore.index --check
python3 -m unittest discover -s tests
```

[`AUTOMATION.md`](AUTOMATION.md) is the run book for a person or an automation agent who keeps the collection going or adds a source.

## Official sites that were tested and are not read yet

`tools/probe.py` asks a list of official gazette sites whether they let this collector in. The **Probe official services** workflow runs it on GitHub's machines. The results on December 4 and 5, 2026 were:

- **The site allowed the address and sent a page:** Colombia, Croatia, Czechia, Denmark, Estonia, Finland, Hong Kong, Ireland, Kenya, Peru, Portugal, Russia, Saudi Arabia, Singapore, South Africa and Taiwan. A reader still has to be written for each one. Several of these sites build their pages inside the browser, so a sent page does not always hold the list of items.
- **The result differed between two tries:** Italy (the home page was sent, and a search address was rejected), New Zealand (the home page was sent, and a search address was not found) and South Korea (reached once, not reached once).
- **The site refuses automated readers, or its `robots.txt` forbids the address:** Belgium, Brazil, Chile, China (Ministry of Commerce policy releases), Japan (the pages of each day's issue), the Netherlands, Norway and the Philippines.
- **The site could not be reached from GitHub's machines:** Germany and India.
- **The site answered with an error:** Sweden (status 403) and Uruguay (status 404 for the address that was tried).

For the sites that refuse, a person can still read the gazette in a browser, and some offer registered access to their data.

## Limits

- The collector stores the index of each issue as the gazette publishes it. Gazettes name people in appointments, honours and enforcement notices, and those titles are stored as published. From the United Kingdom's Gazette, only notices of the state and of public bodies are collected (notice codes 1100 to 2299). Insolvency notices, notices about private persons such as bankruptcy orders and the estates of people who have died, and the mixed notices of code 2300 and above are left out.
- For the United States, only the Federal Register is read. The registers of the states and territories are not covered.
- France's open data folder keeps daily files for a few weeks. Older dates are marked `not available`. The older issues are inside one large yearly file that this version does not read.
- Brazil's official site refuses automated readers. Its data service for registered users is not used here.
- China's source is the State Council's list of policy releases on gov.cn. It is not the whole State Council Gazette.
- Titles are stored in the gazette's own language. Switzerland's titles are stored in German.
- A source can change its service at any time. The manifest of each month says what happened on each date.
- The `robots.txt` check does not understand wildcard rules, so it reads those rules as plain text.
- Marks are hints, not findings.
