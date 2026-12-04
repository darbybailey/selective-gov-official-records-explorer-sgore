# selective-gov-official-records-explorer-sgore

A small collector that reads official government gazettes issue by issue.

An official gazette is the journal in which a government publishes its new laws, rules and notices. The Federal Register is the gazette of the United States federal government. Nearly every country has one. For each date asked for, this collector lists every item in each gazette's issue, with its title, its issuing body and its official link, and it stores a SHA-256 hash of everything it collects.

## Rules the collector follows

- **Official sources only.** Each reader opens the gazette's own official service. It never reads news coverage or a copy on another site.
- **A site's refusal is respected.** The collector reads a site's `robots.txt` first and does not open an address that the file does not allow. When a site refuses, the refusal is written into the manifest and no other route is tried.
- **It reads slowly.** It waits between requests to the same site and names itself in every request.
- **It stores the index of an issue**, which is the list of items with their titles, identifiers and links. It does not store the full text of each item.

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

## Hashes

- `record_sha256` in each record is the SHA-256 hash of the record's content fields, written as JSON with sorted keys.
- `file_sha256` in the manifest is the hash of each `.jsonl` file as written.
- `sha256` in each request entry of the manifest is the hash of the exact answer the official service gave.

## Marks

A mark is a hint that a person should look at a record. Marks are made only from the words of the title and summary, so they can be wrong in both directions. The lists are in `sgore/select.py`.

| Mark | Meaning |
|---|---|
| `names_the_united_states` | A gazette outside the United States names the United States. |
| `names_a_us_state` | A gazette outside the United States names a United States state. |
| `trade_measure` | Words such as anti-dumping, tariff, safeguard or export control. |
| `materials_or_structures` | Words such as steel, aluminium, titanium, rare earths, semiconductors, cement or polymers. |
| `aerospace` | Words such as aerospace, aeronautics, spacecraft or satellite. |

## Sources in this version

| Name | Government | Gazette | Official service that is read |
|---|---|---|---|
| `us_federal_register` | United States | Federal Register | federalregister.gov documents service |
| `ca_gazette` | Canada | Canada Gazette, Parts I, II and III | gazette.gc.ca issue index pages |
| `mx_dof` | Mexico | Diario Oficial de la Federación | dof.gob.mx daily index page |
| `br_dou` | Brazil | Diário Oficial da União, Seção 1 | in.gov.br daily reading page |
| `eu_official_journal` | European Union | Official Journal of the European Union | Publications Office query service |
| `es_boe` | Spain | Boletín Oficial del Estado | boe.es open data daily summary |
| `pl_journals` | Poland | Dziennik Ustaw and Monitor Polski | api.sejm.gov.pl legal acts service |
| `uk_legislation` | United Kingdom | legislation.gov.uk, new legislation | legislation.gov.uk daily feed |

`data/summary.csv` shows, for each date, which of these sources answered, which found no issue, which refused and which failed.

## Run it

On GitHub: open the **Actions** tab, choose **Collect official gazette indexes**, press **Run workflow** and type the dates. The results are committed to the `data` folder.

On a computer with Python 3.9 or later (no packages to install):

```
python3 -m sgore.collect --dates 2026-11-20,2026-11-21
python3 -m sgore.collect --from 2026-11-16 --to 2026-11-21 --sources es_boe,pl_journals
python3 -m unittest discover -s tests
```

## Limits

- A source can change its service at any time. The manifest of each date says what happened.
- The `robots.txt` check does not understand wildcard rules, so it reads those rules as plain text.
- Marks are hints, not findings.
- Many gazettes are not covered yet, among them France, Germany, Italy, the Netherlands, Switzerland, Argentina, Chile, Colombia, Peru, India, Japan, South Korea, Australia, New Zealand and South Africa.
