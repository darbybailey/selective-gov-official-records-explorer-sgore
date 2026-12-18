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
  <source>/bulk.json            only for a few sources: what was taken in from one large file or one long list
  <source>/<year>/<month>/
    <date>.jsonl.gz             the records of one date, one JSON object per line, compressed with gzip
    manifest.json               what happened on each date of that month, with every hash and every request
    selected.jsonl              the records of that month that carry a mark, as plain text
```

For example, Spain's issue of November 20, 2026 is `data/es_boe/2026/11/2026-11-20.jsonl.gz`.

Each record has these fields: `source`, `government`, `region`, `gazette`, `issue_date`, `issue`, `section`, `issuing_body`, `type`, `native_id`, `title`, `summary`, `official_link`, `document_link`, `record_sha256` and `marks`.

The file of a date is written once. It changes only when the gazette's issue of that date reads differently in a later collection. When a later attempt fails or finds nothing, the earlier collection is kept and the manifest notes the later attempt.

A few official services offer their older years as one large file or as one long list, and not as an answer for each date. The collector takes such a file or list in once and files its records under their dates like all others. `bulk.json` in the folder of that source says which file or list was taken in, when, with which requests, and with the hash of the file. The manifest entry of each such date points to it.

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

A mark is a hint that a person should look at a record. Marks are made only from the words of the title, the summary and the type line of a record, so they can be wrong in both directions. The word lists are in `sgore/select.py` and cover English, Spanish, Portuguese, French, German, Italian, Polish, Russian, Swedish, Turkish, Chinese and Japanese to different depths, with a few words in Croatian and Latvian. A record keeps the marks it was given when it was collected. The lists grew in version 0.4.0, so a record collected before that version was marked with the shorter lists.

| Mark | Meaning |
|---|---|
| `names_the_united_states` | A gazette outside the United States names the United States. |
| `names_a_us_state` | A gazette outside the United States names a United States state. |
| `trade_measure` | Words such as anti-dumping, tariff, safeguard or export control. |
| `materials_or_structures` | Words such as steel, aluminium, titanium, rare earths, semiconductors, alloys, cement or polymers. |
| `aerospace` | Words such as aerospace, aeronautics, spacecraft or satellite. |

## Sources in this version

There are 33 sources from 32 governments. Brazil is listed and holds no records, because its site refuses automated readers. The six sources added in version 0.5.0 have passed the offline checks and have not yet been run on the real services.

| Name | Government | What is read, on the government's own official service | How far back the service answered in tests |
|---|---|---|---|
| `us_federal_register` | United States | Federal Register, from the documents service of federalregister.gov | January 1994 |
| `ca_gazette` | Canada | Canada Gazette, Parts I, II and III, from the index page of each issue on gazette.gc.ca | January 2011. Older issues have no index page. |
| `mx_dof` | Mexico | Diario Oficial de la Federación, from the daily index pages of dof.gob.mx for the morning, evening and extraordinary editions | June 1920. Issues before 1999 are kept as pictures of the printed pages, and their index names each note. |
| `br_dou` | Brazil | Diário Oficial da União, Seção 1. The site in.gov.br refuses automated readers, so nothing is collected. | none |
| `ar_boletin` | Argentina | Boletín Oficial, Primera Sección, from the daily page on boletinoficial.gob.ar | January 1990. The site allows about one request every two minutes. |
| `pe_peruano` | Peru | Normas Legales of the Diario Oficial El Peruano, through the search form on diariooficial.elperuano.pe | June 2005 |
| `eu_official_journal` | European Union | Official Journal of the European Union, from the query service of the Publications Office | December 30, 1952, which is the first issue |
| `es_boe` | Spain | Boletín Oficial del Estado, from the open data daily summary of boe.es | September 1960 |
| `fr_jorf` | France | Journal officiel de la République française, from the open data folder of DILA: one large file with the older issues, and a file for each day after it | see `data/STATUS.md` |
| `de_bgbl` | Germany | Bundesgesetzblatt, Teil I and Teil II, from recht.bund.de: the feed for the newest acts, and the page of each act by its number for the older ones | January 2023, when the gazette moved to this site |
| `it_gazzetta` | Italy | Gazzetta Ufficiale, Serie Generale, from gazzettaufficiale.it: the list of the issues of a year, and the contents page of each issue | The list of issues answered for 1900. Supplements are not read. |
| `ch_fedlex` | Switzerland | Bundesblatt and Amtliche Sammlung des Bundesrechts, from the Fedlex query service | November 1848 |
| `lu_legilux` | Luxembourg | Journal officiel du Grand-Duché de Luxembourg, from the Legilux query service | January 1950 and possibly older. The service allows one question every two and a half minutes. |
| `pl_journals` | Poland | Dziennik Ustaw and Monitor Polski, from the legal acts service of api.sejm.gov.pl | 1918 for Dziennik Ustaw and 1930 for Monitor Polski. Neither appeared from 1940 to 1943. |
| `uk_legislation` | United Kingdom | New legislation, from the daily feed of legislation.gov.uk | November 1997 and possibly older |
| `uk_gazette` | United Kingdom | The Gazette, notices of the state and of public bodies, from the notice feed of thegazette.co.uk | January 1998. Older issues are offered as whole pages, where notices about private persons cannot be told apart, so they are not collected. |
| `au_legislation` | Australia | Federal Register of Legislation, from the titles service of api.prod.legislation.gov.au | January 2005 |
| `at_bgbl` | Austria | Bundesgesetzblatt and the older state law gazettes, from the legal information service data.bka.gv.at: by date since 2004, and two long lists for 1945 to 2003 and for 1848 to 1940 | 1848 |
| `se_sfs` | Sweden | Svensk författningssamling, from the list of statutes in the Riksdag's open data on data.riksdagen.se | 1990 and possibly older. See the limits below. |
| `lv_vestnesis` | Latvia | Latvijas Vēstnesis, from vestnesis.lv: the list of the issues of a year, and the page of each issue | January 2026 was tested. The site says that it holds every issue since February 1993. |
| `hr_narodne_novine` | Croatia | Narodne novine, the official part and the part for international treaties, from the list of the acts of a year on narodne-novine.nn.hr | 1991 |
| `tr_resmi_gazete` | Türkiye | Resmî Gazete, from the daily index page on resmigazete.gov.tr | October 2013 and possibly older. June 2000 was not found. |
| `ru_pravo` | Russia | The official internet portal of legal information, publication.pravo.gov.ru: the federal parts, from its documents service | 2011, when the portal began |
| `cn_state_council` | China | State Council policy releases, from the list on gov.cn | January 2020 |
| `jp_laws` | Japan | The e-Gov law database, laws.e-gov.go.jp: laws and orders by date of promulgation | 1950 was tested, and the database holds older laws. See the limits below. |
| `za_gov_documents` | South Africa | Government Gazette notices and other government documents, from the list on gov.za | November 2022 was tested. The list has about 65,000 documents. |
| `ke_gazette` | Kenya | Kenya Gazette, from the lists of issues on Kenya Law (new.kenyalaw.org). The lists name whole issues, not the notices inside them. | 1975 was tested |
| `tz_gazette` | Tanzania | Gazette of the United Republic of Tanzania, from the lists of issues on TanzLII (tanzlii.org), which the Judiciary of Tanzania and the Office of the Attorney General operate. The lists name whole issues. | added in version 0.5.0; not yet run on the real service |
| `ug_gazette` | Uganda | The Uganda Gazette, from the lists of issues on ULII (ulii.org), a project of the Law Reporting Committee of the Judiciary of Uganda. The lists name whole issues. | added in version 0.5.0; not yet run on the real service |
| `na_gazette` | Namibia | Government Gazette of the Republic of Namibia, from the lists of issues on NamibLII (namiblii.org), a project of the Law Reform and Development Commission of the Ministry of Justice. The lists name whole issues. | added in version 0.5.0; not yet run on the real service; the list for 1990 holds 134 issues |
| `il_laws` | Israel | Laws of the State of Israel in the Knesset's open data service (knesset.gov.il), each under the date it was first published. A law that only amends another law is not listed on its own. | added in version 0.5.0; not yet run on the real service; the list holds 2,025 laws, the oldest of 1849 |
| `hu_kozlony` | Hungary | Magyar Közlöny and the journals published with it, from the lists of issues by month on magyarkozlony.hu. The lists name whole issues. | added in version 0.5.0; not yet run on the real service; June 2008 has a list, June 1995 has none |
| `bo_gaceta` | Bolivia | Gaceta Oficial del Estado Plurinacional de Bolivia, from the list of regular issues on gacetaoficialdebolivia.gob.bo, with each law and decree as the page of its issue names it. | added in version 0.5.0; not yet run on the real service |

The last column says what tests in December 2026 showed. It is not a promise about the service. How far the collection itself has reached is in `data/STATUS.md`.

## How the collection runs

The workflow **Collect official gazette indexes** gives each source its own job, and the jobs run at the same time. A job first collects the last three days again. Then it walks back month by month, newest first, until its time is used up or nothing is left. Every finished date is skipped, so each run carries on where the last one stopped.

- The walk back stops at the month named in `requests/backfill.txt`. That file can name another month for one source.
- A source also stops by itself when its service says it has nothing older, or after a number of months in a row with no issue at all. The usual number is six. It is larger for a source that is asked once for a whole month or year, so that such a source looks across gaps such as war years.
- Thirteen sources are asked for a whole range of dates in one question, which needs far fewer requests than asking date by date: the European Union, Switzerland, Luxembourg, The Gazette, Russia, Japan, Sweden, South Africa, Croatia, Peru, Israel, Hungary and Bolivia.
- France, Austria and Germany offer older years as one large file or one long list. A job takes that in once, before it walks back.
- Some services list an act days or weeks after its date. A date of such a source is asked for again on every run until enough days have passed (`DAYS_TO_SETTLE` in `sgore/sources.py`), so that acts listed late are not missed.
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

## Official sites that were tested and are not read

Two tools ask official sites from GitHub's machines and write nothing to the collection. `tools/probe.py` asks a list of gazette sites whether they let this collector in. `tools/look.py` shows what the addresses listed in `requests/look.txt` answer, which is what a person needs to write a reader. The results in December 2026 were:

- **A reader could be written, and is waiting:** Ireland (each statutory instrument has to be opened for its date), Finland (each statute has to be opened for its title and date), Hungary (the list names whole issues) and Vietnam (each issue has to be opened for its documents). `AUTOMATION.md` says what was found for each.
- **The page is built inside the browser, or the form of the request was not found:** Colombia, Costa Rica, Denmark, Estonia, Greece, Hong Kong, Israel, Portugal, Saudi Arabia, Singapore's gazette, Slovakia, South Korea and Uruguay.
- **The site refuses automated readers, or its `robots.txt` forbids the address:** Belgium, Brazil (the gazette, the search service of LexML and the open data of the Senate), Chile (the gazette refuses, and the law service of the Library of Congress asks for a key), China (Ministry of Commerce policy releases), Japan (the pages of each day's issue of the gazette), Malaysia, the Netherlands, New Zealand (the search of the gazette), Norway, the Philippines and Singapore (the statutes site).
- **The site could not be reached from GitHub's machines:** Czechia, India, Indonesia, Slovenia and Taiwan. Brazil's Planalto site closed the connection.
- **The site answered with an error:** Sweden's own gazette site (status 403). Sweden is read from the Riksdag's open data.

For the sites that refuse, a person can still read the gazette in a browser, and some offer registered access to their data.

## Limits

- The collector stores the index of each issue as the gazette publishes it. Gazettes name people in appointments, honours and enforcement notices, and those titles are stored as published. Notices about private persons are left out where the gazette lets them be told apart. From the United Kingdom's Gazette, only notices of the state and of public bodies are collected (notice codes 1100 to 2299), and insolvency notices, bankruptcy orders and notices about the estates of people who have died are left out. From Latvia's gazette, only the numbered official publications are collected, and the groups of announcements such as auctions and inheritances are left out. From Croatia's gazette, the part for announcements is left out.
- For the United States, only the Federal Register is read. The registers of the states and territories are not covered.
- Brazil's official site refuses automated readers. Its data service for registered users is not used here.
- China's source is the State Council's list of policy releases on gov.cn. It is not the whole State Council Gazette.
- Japan's source is the law database of the government, not the gazette. It lists a law or order under the date of its promulgation, and it lists laws and orders as wholes. A law that only amends another law is not listed on its own.
- Sweden's source is the list of statutes in the Riksdag's open data, not the gazette site. The date of a record is the date on which the statute was issued. A statute that only amends another statute is not listed on its own.
- Russia's source is the federal part of the official portal: the President, the two chambers of the Federal Assembly, the Government, the federal executive bodies, the Constitutional Court, international treaties and resolutions of the United Nations Security Council as the portal publishes them. The acts of the regions, about eight hundred a day, are not collected. The portal is read at its own address that begins with `http`, because its secure address uses a certificate that most computers do not know.
- Germany's source starts in January 2023, when the Federal Law Gazette moved to recht.bund.de. Acts read by their number carry a title, a citation and a link, and no issuing body.
- Italy's source is the main issues of the Serie Generale. Supplements and the other series are not read. For old issues, the site lists only the principal acts.
- Kenya's records are whole issues of the Kenya Gazette with a link to each issue. The notices inside an issue are not listed.
- South Africa's source is the list of documents that the government posts on gov.za, which holds gazette notices, acts, bills and other documents. The date of a record is the date of the document.
- Mexico's issues before 1999 are pictures of the printed pages. A record of such a note links to the picture.
- Titles are stored in the gazette's own language. Switzerland's titles are stored in German.
- A source can change its service at any time. The manifest of each month says what happened on each date.
- The `robots.txt` check does not understand wildcard rules, so it reads those rules as plain text.
- Marks are hints, not findings.
