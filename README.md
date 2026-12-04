# selective-gov-official-records-explorer-sgore

A small collector that reads official government gazettes issue by issue.

An official gazette is the journal in which a government publishes its new laws, rules and notices. The Federal Register is the gazette of the United States federal government. Nearly every country has one. For each date asked for, this collector lists every item in each gazette's issue, with its title, its issuing body and its official link, and it stores a SHA-256 hash of everything it collects.

## Rules the collector follows

- **Official sources only.** Each reader opens the gazette's own official service. It never reads news coverage or a copy on another site.
- **A site's refusal is respected.** The collector reads a site's `robots.txt` first and does not open an address that the file does not allow. When a site refuses, the refusal is written into the manifest and no other route is tried.
- **It reads slowly.** It waits between requests to the same site and names itself in every request.
- **It stores the index of an issue**, which is the list of items with their titles, identifiers and links. It does not store the full text of each item.

## Sources in this version

| Name | Government | Gazette | Official service that is read |
|---|---|---|---|
| `us_federal_register` | United States | Federal Register | federalregister.gov documents service |
| `ca_gazette` | Canada | Canada Gazette, Parts I, II and III | gazette.gc.ca index page of each issue |
| `mx_dof` | Mexico | Diario Oficial de la Federación | dof.gob.mx daily index pages for the morning, evening and extraordinary editions |
| `br_dou` | Brazil | Diário Oficial da União, Seção 1 | in.gov.br daily reading page. The site refuses automated readers, so nothing is collected. |
| `ar_boletin` | Argentina | Boletín Oficial de la República Argentina, Primera Sección | boletinoficial.gob.ar daily page of the first section |
| `eu_official_journal` | European Union | Official Journal of the European Union, L and C series | Publications Office query service |
| `es_boe` | Spain | Boletín Oficial del Estado | boe.es open data daily summary |
| `fr_jorf` | France | Journal officiel de la République française | DILA open data folder of daily files |
| `ch_fedlex` | Switzerland | Bundesblatt and Amtliche Sammlung des Bundesrechts | Fedlex query service |
| `lu_legilux` | Luxembourg | Journal officiel du Grand-Duché de Luxembourg | Legilux query service |
| `pl_journals` | Poland | Dziennik Ustaw and Monitor Polski | api.sejm.gov.pl legal acts service |
| `uk_legislation` | United Kingdom | New legislation | legislation.gov.uk daily feed |
| `uk_gazette` | United Kingdom | The Gazette, notices of the state and of public bodies | thegazette.co.uk notice feed |
| `au_legislation` | Australia | Federal Register of Legislation | api.prod.legislation.gov.au titles service |

`data/summary.csv` shows, for each date, which of these sources answered, which found no issue, which refused and which failed.

### Collections so far

Every day from November 1 to November 21, 2026 is collected: 9,894 records from 11 countries and the European Union. Of those records, 177 carry a mark. Every record hash and every file hash was recomputed after the collection and matched.

| Source | Days with an issue | Items |
|---|---|---|
| `us_federal_register` | 14 | 1,438 |
| `ca_gazette` | 5 | 100 |
| `mx_dof` | 14 | 212 |
| `br_dou` | refused on all 21 days | 0 |
| `ar_boletin` | 13 | 756 |
| `eu_official_journal` | 14 | 616 |
| `es_boe` | 18 | 4,289 |
| `fr_jorf` | 11 (the open data folder held no daily file for November 1 to 7) | 1,034 |
| `ch_fedlex` | 15 | 230 |
| `lu_legilux` | 15 | 438 |
| `pl_journals` | 15 | 206 |
| `uk_legislation` | 16 | 115 |
| `uk_gazette` | 16 | 330 |
| `au_legislation` | 16 | 130 |

`data/summary.csv` always holds the current counts for every date.

## What it writes

```
data/
  summary.csv                 one line per date and source: status, number of items, number of marked items
  2026-11-20/
    manifest.json             what was asked of each source, what came back, and the hash of every answer
    es_boe.jsonl              one record per line for one source
    ...
    selected.jsonl            the records of that date that carry at least one mark
```

Each record has these fields: `source`, `government`, `region`, `gazette`, `issue_date`, `issue`, `section`, `issuing_body`, `type`, `native_id`, `title`, `summary`, `official_link`, `document_link`, `record_sha256` and `marks`.

A date that is collected a second time changes a file only when the gazette's issue reads differently. When a later attempt fails or finds nothing, the earlier collection is kept and the manifest notes the later attempt.

## Hashes

- `record_sha256` in each record is the SHA-256 hash of the record's content fields, written as JSON with sorted keys.
- `file_sha256` in the manifest is the hash of each `.jsonl` file as written.
- `sha256` in each request entry of the manifest is the hash of the exact answer the official service gave.

## Marks

A mark is a hint that a person should look at a record. Marks are made only from the words of the title, the summary and the type line of a record, so they can be wrong in both directions. The word lists are in `sgore/select.py` and cover English, Spanish, Portuguese, French, German and Polish to different depths.

| Mark | Meaning |
|---|---|
| `names_the_united_states` | A gazette outside the United States names the United States. |
| `names_a_us_state` | A gazette outside the United States names a United States state. |
| `trade_measure` | Words such as anti-dumping, tariff, safeguard or export control. |
| `materials_or_structures` | Words such as steel, aluminium, titanium, rare earths, semiconductors, alloys, cement or polymers. |
| `aerospace` | Words such as aerospace, aeronautics, spacecraft or satellite. |

## Run it

**Every day, by itself.** Once this repository's main branch holds the workflow file, GitHub runs the collection every day at 11:23 Coordinated Universal Time for the two days before, and commits the results to the `data` folder. To stop that, delete the two `schedule` lines in `.github/workflows/collect.yml`.

**By hand on GitHub.** Open the **Actions** tab, choose **Collect official gazette indexes**, press **Run workflow** and type either a list of dates or the first and last date of a range. A long range is best run one month at a time, because one run may last three hours at most.

**On a computer** with Python 3.9 or later (there are no packages to install):

```
python3 -m sgore.collect --dates 2026-11-20,2026-11-21
python3 -m sgore.collect --from 2026-11-16 --to 2026-11-21 --sources es_boe,pl_journals
python3 -m unittest discover -s tests
```

## Official sites that were tested and are not read yet

`tools/probe.py` asks a list of official gazette sites whether they let this collector in. The **Probe official services** workflow runs it on GitHub's machines. The result on December 4, 2026 was:

- **The site allowed the address and sent a page:** Austria, China (State Council policy releases), Colombia, Croatia, Czechia, Denmark, Estonia, Finland, Hong Kong, Ireland, Japan, Kenya, Peru, Portugal, Russia, Saudi Arabia, Singapore, South Africa, Taiwan and Turkey. A reader still has to be written for each one. Several of these sites build their pages inside the browser, so a sent page does not always hold the list of items.
- **The result differed between two tries:** Italy (the home page was sent, and a search address was rejected), New Zealand (the home page was sent, and a search address was not found) and South Korea (reached once, not reached once).
- **The site refuses automated readers, or its `robots.txt` forbids the address:** Belgium, Brazil, Chile, China (Ministry of Commerce policy releases), the Netherlands, Norway and the Philippines.
- **The site could not be reached from GitHub's machines:** Germany and India.
- **The site answered with an error:** Sweden (status 403) and Uruguay (status 404 for the address that was tried).

For the sites that refuse, a person can still read the gazette in a browser, and some offer registered access to their data.

## Limits

- The collector stores the index of each issue as the gazette publishes it. Gazettes name people in appointments, honours and enforcement notices, and those titles are stored as published. From the United Kingdom's Gazette, only notices of the state and of public bodies are collected (notice codes 1100 to 2299). Insolvency notices, notices about private persons such as bankruptcy orders and the estates of people who have died, and the mixed notices of code 2300 and above are left out.
- For the United States, only the Federal Register is read. The registers of the states and territories are not covered.
- France's open data folder keeps daily files for a few weeks. An older date is reported as failed, with a note that says so.
- Brazil's official site refuses automated readers. Its data service for registered users is not used here.
- Titles are stored in the gazette's own language. Switzerland's titles are stored in German.
- A source can change its service at any time. The manifest of each date says what happened.
- The `robots.txt` check does not understand wildcard rules, so it reads those rules as plain text.
- Marks are hints, not findings.
