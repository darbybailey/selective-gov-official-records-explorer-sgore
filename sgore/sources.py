"""One reader per official gazette.

Each reader takes the shared Reader and a date (YYYY-MM-DD) and returns the list of records
published in that gazette on that date. A reader opens only the gazette's own official service.
A date with no issue returns an empty list.
"""
import csv
import html
import io
import json
import os
import re
import sys
import tarfile
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from html.parser import HTMLParser

from .core import NotAvailable, clean, decode, record

US, EUROPE, CANADA_MEXICO, SOUTH_AMERICA, OCEANIA = "United States", "Europe", "Canada and Mexico", "South America", "Oceania"
MIDDLE_EAST, EAST_ASIA = "Middle East and North Africa", "East Asia"
AFRICA, RUSSIA_AND_CENTRAL_ASIA, SOUTHEAST_ASIA = "Sub-Saharan Africa", "Russia and Central Asia", "Southeast Asia"
A_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _text(value):
    """Some services give a link as plain text and some as an object that holds the text."""
    if isinstance(value, dict):
        return value.get("texto") or value.get("#text") or value.get("text") or ""
    return value or ""


def _answered(status):
    if status != 200:
        raise IOError("the service answered with status %d" % status)


def _plain(markup):
    """A piece of a page as one line of plain text, without its tags."""
    return clean(html.unescape(re.sub(r"<[^>]+>", " ", markup or "")))


def _inside(day, first, last):
    """Check that a date that a service gave lies inside the range that was asked for. Some services ignore a
    range that they do not understand and answer with their newest items, which must not be filed under other dates."""
    if not (A_DATE.match(day or "") and first <= day <= last):
        raise IOError("an item in the answer has the date %r, which is not inside the range that was asked for" % day)


class Anchors(HTMLParser):
    """Collects every link on a page with its text and the headings above it."""

    HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []      # (href, text, nearest heading, {heading level: text})
        self.heading = ""
        self.levels = {}
        self._href = None
        self._text = []
        self._heading_text = None
        self._heading_tag = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self._href, self._text = attrs["href"], []
        css = (attrs.get("class") or "").lower()
        if tag in self.HEADINGS or "subtit" in css:
            self._heading_text, self._heading_tag = [], tag

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)
        if self._heading_text is not None:
            self._heading_text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join("".join(self._text).split()), self.heading, dict(self.levels)))
            self._href = None
        if self._heading_text is not None and tag == self._heading_tag:
            heading = " ".join("".join(self._heading_text).split())
            if heading:
                self.heading = heading
                if tag in self.HEADINGS:
                    level = int(tag[1])
                    self.levels = {n: text for n, text in self.levels.items() if n < level}
                    self.levels[level] = heading
            self._heading_text = None


def outline(page):
    """Every link on a page as (href, text, nearest heading, {heading level: text})."""
    parser = Anchors()
    parser.feed(page)
    return parser.links


def anchors(page):
    """Every link on a page as (href, text, nearest heading)."""
    return [(href, text, heading) for href, text, heading, levels in outline(page)]


def sparql(reader, endpoint, query, columns):
    """Ask a public query service a question and return the rows of its answer as dictionaries.

    The answer is asked for as a table of comma-separated values first, and as JSON if that does not work.
    """
    problems = []
    for kind in ("text/csv", "application/sparql-results+json"):
        status, body = reader.get(endpoint + "?" + urllib.parse.urlencode({"query": query, "format": kind}))
        text = decode(body)
        if status != 200:
            problems.append("status %d: %s" % (status, clean(text)[:160]))
        elif kind == "text/csv":
            table = csv.DictReader(io.StringIO(text))
            if set(columns) <= set(table.fieldnames or []):
                return list(table)
            problems.append("the answer was not the table that was asked for")
        else:
            try:
                return [{name: cell.get("value", "") for name, cell in row.items()} for row in json.loads(text)["results"]["bindings"]]
            except (ValueError, KeyError, TypeError, AttributeError):
                problems.append("the answer was not the table that was asked for")
    raise IOError("the query service did not answer the question (%s)" % "; ".join(problems))


# ---------------------------------------------------------------- United States: Federal Register

def us_federal_register(reader, day):
    fields = ["document_number", "title", "type", "abstract", "html_url", "pdf_url", "agencies"]
    query = [("per_page", "1000"), ("order", "oldest"), ("conditions[publication_date][is]", day)]
    query += [("fields[]", name) for name in fields]
    url = "https://www.federalregister.gov/api/v1/documents.json?" + urllib.parse.urlencode(query)
    found = []
    while url:
        status, body = reader.get(url)
        _answered(status)
        data = json.loads(body)
        for item in data.get("results") or []:
            agencies = "; ".join(a.get("name") or a.get("raw_name") or "" for a in item.get("agencies") or [])
            found.append(record(
                source="us_federal_register", government="United States federal government", region=US,
                gazette="Federal Register", issue_date=day, issuing_body=agencies, type=item.get("type"),
                native_id=item.get("document_number"), title=item.get("title"), summary=item.get("abstract"),
                official_link=item.get("html_url"), document_link=item.get("pdf_url")))
        url = data.get("next_page_url")
    return found


# ---------------------------------------------------------------- Canada: Canada Gazette

def ca_gazette(reader, day):
    parts = (("p1", "Canada Gazette, Part I"), ("p2", "Canada Gazette, Part II"), ("p3", "Canada Gazette, Part III"))
    found = []
    for part, gazette in parts:
        index = "https://gazette.gc.ca/rp-pr/%s/%s/%s/html/index-eng.html" % (part, day[:4], day)
        status, body = reader.get(index)
        if status == 404:
            continue
        _answered(status)
        folder = index.rsplit("/", 1)[0] + "/"
        entries = []
        for href, text, heading, levels in outline(decode(body)):
            link = urllib.parse.urljoin(index, href)
            name = link[len(folder):] if link.startswith(folder) else ""
            if name and not name.startswith("index-") and text:
                entries.append((name, link, text, levels))
        # A link to a whole page of notices is a section heading, not a notice, when the index also
        # links to places inside that page.
        pages_with_notices = {name.split("#")[0] for name, link, text, levels in entries if "#" in name}
        seen = set()
        for name, link, text, levels in entries:
            if link in seen or ("#" not in name and name in pages_with_notices):
                continue
            seen.add(link)
            issue = re.sub(r":\s*Index$", "", levels.get(1, ""))
            found.append(record(
                source="ca_gazette", government="Canada", region=CANADA_MEXICO, gazette=gazette, issue_date=day,
                issue=issue, section=levels.get(2), issuing_body=levels.get(3), type=levels.get(4),
                native_id=name, title=text, official_link=link))
    return found


# ---------------------------------------------------------------- Mexico: Diario Oficial de la Federación

# Issues before 1999 are kept as pictures of the printed pages. Their index names each note beside a link to its picture.
MX_PICTURED_NOTE = re.compile(
    r'href="(nota_to_imagen_fs\.php\?codnota=(\d+)&(?:amp;)?fecha=(\d\d/\d\d/\d{4})&(?:amp;)?cod_diario=\d+)"[^>]*>'
    r'(?:(?!nota_to_imagen_fs).){0,600}?<p class="enlaces">(.*?)</p>', re.DOTALL)


def mx_dof(reader, day):
    year, month, date_of_month = day.split("-")
    shown_date = "%s/%s/%s" % (date_of_month, month, year)
    editions = (("MAT", "Edición matutina"), ("VES", "Edición vespertina"), ("EXT", "Edición extraordinaria"))
    found, seen, answered = [], set(), 0
    for code, edition in editions:
        index = "https://dof.gob.mx/index_111.php?year=%s&month=%s&day=%s&edicion=%s" % (year, month, date_of_month, code)
        status, body = reader.get(index)
        if status != 200:
            continue
        answered += 1
        page, in_text, bodies = decode(body), 0, {}
        for href, text, heading in anchors(page):
            pictured = re.search(r"nota_to_imagen_fs\.php\?codnota=(\d+)", href)
            if pictured:
                bodies[pictured.group(1)] = heading
            if "nota_detalle.php" not in href or not text:
                continue
            link = urllib.parse.urljoin(index, href)
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)
            note = query.get("codigo", [""])[0]
            # The page shows another date when the date asked for has no issue, so the date in each link is checked.
            if not note or query.get("fecha", [""])[0] != shown_date:
                continue
            in_text += 1
            if note in seen:
                continue
            seen.add(note)
            found.append(record(
                source="mx_dof", government="Mexico", region=CANADA_MEXICO, gazette="Diario Oficial de la Federación",
                issue_date=day, issue=edition, issuing_body=heading, native_id=note, title=text, official_link=link))
        if in_text:
            continue  # from 1999 each note is offered as text, and the pictures on the page show the same notes
        for href, note, note_date, text in MX_PICTURED_NOTE.findall(page):
            title = _plain(text)
            if note in seen or note_date != shown_date or not title:
                continue
            seen.add(note)
            found.append(record(
                source="mx_dof", government="Mexico", region=CANADA_MEXICO, gazette="Diario Oficial de la Federación",
                issue_date=day, issue=edition, issuing_body=bodies.get(note, ""), type="Picture of the printed page", native_id=note,
                title=title, official_link=urllib.parse.urljoin(index, html.unescape(href))))
    if not answered:
        raise IOError("none of the index pages answered")
    return found


# ---------------------------------------------------------------- Brazil: Diário Oficial da União, section 1

def br_dou_items(page):
    match = re.search(r'<script[^>]*id="params"[^>]*>(.*?)</script>', page, re.DOTALL)
    if not match:
        raise IOError("the page did not hold the list of acts")
    return json.loads(match.group(1)).get("jsonArray") or []


def br_dou(reader, day):
    year, month, date_of_month = day.split("-")
    url = "https://www.in.gov.br/leiturajornal?data=%s-%s-%s&secao=do1" % (date_of_month, month, year)
    status, body = reader.get(url)
    _answered(status)
    return [record(
        source="br_dou", government="Brazil", region=SOUTH_AMERICA, gazette="Diário Oficial da União, Seção 1",
        issue_date=day, issue=item.get("editionNumber"), section=item.get("pubName"),
        issuing_body=item.get("hierarchyStr"), type=item.get("artType"), native_id=item.get("urlTitle"),
        title=item.get("title"), summary=item.get("content"),
        official_link="https://www.in.gov.br/web/dou/-/%s" % item.get("urlTitle"))
        for item in br_dou_items(decode(body))]


# ---------------------------------------------------------------- Argentina: Boletín Oficial, first section

def ar_boletin(reader, day):
    stamp = day.replace("-", "")
    index = "https://www.boletinoficial.gob.ar/seccion/primera/" + stamp
    status, body = reader.get(index)
    if status == 404:
        return []
    _answered(status)
    page = decode(body)
    # The first line of each notice in the index names the body or the subject.
    bodies = {notice: clean(html.unescape(re.sub(r"<[^>]+>", " ", text))) for notice, text in re.findall(
        r'href="[^"]*/detalleAviso/primera/(\d+)/\d{8}"[^>]*>\s*<div[^>]*>\s*<p class="item">(.*?)</p>', page, re.DOTALL)}
    found, seen = [], set()
    for href, text, heading in anchors(page):
        match = re.search(r"/detalleAviso/primera/(\d+)/(\d{8})", href)
        # The page shows another date when the date asked for has no issue, so the date in each link is checked.
        if not match or match.group(2) != stamp or not text or match.group(1) in seen:
            continue
        notice = match.group(1)
        seen.add(notice)
        found.append(record(
            source="ar_boletin", government="Argentina", region=SOUTH_AMERICA,
            gazette="Boletín Oficial de la República Argentina, Primera Sección", issue_date=day, section=heading,
            issuing_body=bodies.get(notice), native_id=notice, title=text,
            official_link="https://www.boletinoficial.gob.ar/detalleAviso/primera/%s/%s" % (notice, stamp)))
    return found


# ---------------------------------------------------------------- European Union: Official Journal

EU_QUERY = """PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?celex ?eli ?collection ?title ?worktitle WHERE {
  ?work cdm:official-journal-act_date_publication "%s"^^xsd:date .
  OPTIONAL { ?work cdm:resource_legal_id_celex ?celex }
  OPTIONAL { ?work cdm:resource_legal_eli ?eli }
  OPTIONAL { ?work cdm:official-journal-act_part_of_collection_document ?collection }
  OPTIONAL { ?expression cdm:expression_belongs_to_work ?work ;
             cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/ENG> ;
             cdm:expression_title ?title }
  OPTIONAL { ?work cdm:work_title ?worktitle }
} LIMIT 10000"""
# Before October 2023 the Official Journal was published in numbered issues, and the query service
# links each act to its issue. From October 1, 2023 each act is published on its own.
EU_ACT_BY_ACT_SINCE = "2023-10-01"
EU_ISSUES_QUERY = """PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?celex ?eli ?collection ?title ?worktitle WHERE {
  ?work cdm:resource_legal_published_in_official-journal ?journal .
  ?journal cdm:publication_general_date_publication "%s"^^xsd:date .
  OPTIONAL { ?work cdm:resource_legal_id_celex ?celex }
  OPTIONAL { ?work cdm:resource_legal_eli ?eli }
  OPTIONAL { ?journal cdm:official-journal_part_of_collection_document ?collection }
  OPTIONAL { ?expression cdm:expression_belongs_to_work ?work ;
             cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/ENG> ;
             cdm:expression_title ?title }
  OPTIONAL { ?work cdm:work_title ?worktitle }
} LIMIT 10000"""
EU_SERIES = {"OJ-L": "L series (legislation)", "OJ-C": "C series (information and notices)"}


EU_SERVICE = "https://publications.europa.eu/webapi/rdf/sparql"


def _eu_records(rows, day):
    """The rows of one date as records, one for each act."""
    acts = {}
    for row in rows:
        key = row.get("celex") or row.get("eli")
        if not key:
            continue
        act = acts.setdefault(key, {"celex": row.get("celex") or "", "eli": "", "collection": "", "title": "", "worktitle": ""})
        for name in ("eli", "collection", "title", "worktitle"):
            act[name] = act[name] or row.get(name) or ""
    found = []
    for key in sorted(acts):
        act = acts[key]
        text_link = "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:" + urllib.parse.quote(act["celex"]) if act["celex"] else ""
        series = act["collection"].rsplit("/", 1)[-1]
        found.append(record(
            source="eu_official_journal", government="European Union", region=EUROPE,
            gazette="Official Journal of the European Union", issue_date=day, section=EU_SERIES.get(series, series),
            native_id=key, title=act["title"] or act["worktitle"], official_link=text_link or act["eli"],
            document_link=act["eli"] if text_link else ""))
    return found


def eu_official_journal(reader, day):
    query = EU_QUERY if day >= EU_ACT_BY_ACT_SINCE else EU_ISSUES_QUERY
    return _eu_records(sparql(reader, EU_SERVICE, query % day, ("celex", "eli", "title")), day)


# The same two questions for a range of dates. The date of each act comes back with it.
EU_RANGE_QUERY = EU_QUERY.replace("SELECT DISTINCT ?celex", "SELECT DISTINCT ?date ?celex").replace(
    'cdm:official-journal-act_date_publication "%s"^^xsd:date .',
    'cdm:official-journal-act_date_publication ?date .\n  FILTER(?date >= "%s"^^xsd:date && ?date <= "%s"^^xsd:date)')
EU_ISSUES_RANGE_QUERY = EU_ISSUES_QUERY.replace("SELECT DISTINCT ?celex", "SELECT DISTINCT ?date ?celex").replace(
    'cdm:publication_general_date_publication "%s"^^xsd:date .',
    'cdm:publication_general_date_publication ?date .\n  FILTER(?date >= "%s"^^xsd:date && ?date <= "%s"^^xsd:date)')
assert "?date >=" in EU_RANGE_QUERY and "?date >=" in EU_ISSUES_RANGE_QUERY
ROWS_THAT_MAY_BE_CUT_OFF = 10000


def sparql_range(reader, endpoint, query, first, last, columns):
    """The rows of a question about a range of dates. An answer as long as the service allows may be cut off,
    so such a range is asked for again in two halves."""
    rows = sparql(reader, endpoint, query % (first, last), columns)
    if len(rows) < ROWS_THAT_MAY_BE_CUT_OFF:
        return rows
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    if start == end:
        raise IOError("the answer for %s may be cut off" % first)
    middle = start + (end - start) // 2
    return (sparql_range(reader, endpoint, query, first, middle.isoformat(), columns)
            + sparql_range(reader, endpoint, query, (middle + timedelta(days=1)).isoformat(), last, columns))


def eu_official_journal_range(reader, first, last):
    """Every date from first to last in one question: {date: records}."""
    if first < EU_ACT_BY_ACT_SINCE <= last:  # the range holds both ways of publishing, so each part is asked for in its own way
        day_before = (date.fromisoformat(EU_ACT_BY_ACT_SINCE) - timedelta(days=1)).isoformat()
        found = eu_official_journal_range(reader, first, day_before)
        found.update(eu_official_journal_range(reader, EU_ACT_BY_ACT_SINCE, last))
        return found
    query = EU_RANGE_QUERY if first >= EU_ACT_BY_ACT_SINCE else EU_ISSUES_RANGE_QUERY
    by_day = {}
    for row in sparql_range(reader, EU_SERVICE, query, first, last, ("date", "celex", "eli", "title")):
        day = (row.get("date") or "")[:10]
        if first <= day <= last:
            by_day.setdefault(day, []).append(row)
    return {day: _eu_records(rows, day) for day, rows in by_day.items()}


# ---------------------------------------------------------------- Spain: Boletín Oficial del Estado

def _boe_items(node, context, found):
    if isinstance(node, list):
        for child in node:
            _boe_items(child, context, found)
    elif isinstance(node, dict):
        if "identificador" in node and "titulo" in node:
            found.append((dict(context), node))
            return
        for key, child in node.items():
            if key in ("diario", "seccion", "departamento", "epigrafe"):
                for one in _list(child):
                    if isinstance(one, dict):
                        inner = dict(context)
                        inner[key] = one.get("nombre") or one.get("numero") or ""
                        _boe_items(one, inner, found)
            else:
                _boe_items(child, context, found)


def es_boe(reader, day):
    url = "https://www.boe.es/datosabiertos/api/boe/sumario/" + day.replace("-", "")
    status, body = reader.get(url, {"Accept": "application/json"})
    if status == 404:
        return []
    _answered(status)
    found = []
    _boe_items(json.loads(body), {}, found)
    return [record(
        source="es_boe", government="Spain", region=EUROPE, gazette="Boletín Oficial del Estado", issue_date=day,
        issue=context.get("diario"), section=context.get("seccion"), issuing_body=context.get("departamento"),
        type=context.get("epigrafe"), native_id=item.get("identificador"), title=item.get("titulo"),
        official_link=_text(item.get("url_html")), document_link=_text(item.get("url_pdf")))
        for context, item in found]


# ---------------------------------------------------------------- France: Journal officiel de la République française

def _jorf_items(node, path, found, seen):
    """The items of one issue in their order: (the headings above the item, its identifier, its title)."""
    for child in node:
        if child.tag == "TM":
            _jorf_items(child, path + [clean(child.findtext("TITRE_TM"))], found, seen)
        elif child.tag == "LIEN_TXT" and child.get("idtxt") and child.get("idtxt") not in seen:
            seen.add(child.get("idtxt"))
            found.append((tuple(path), child.get("idtxt"), child.get("titretxt") or ""))


def _jorf_record(day, issue, path, identifier, title, texts):
    headings = [heading for heading in path if heading and not heading.lower().startswith("journal officiel")]
    issuing_body = headings[-1] if len(headings) > 1 else ""
    section = " / ".join(headings[:-1] if issuing_body else headings)
    nature, eli = texts.get(identifier, ("", ""))
    return record(
        source="fr_jorf", government="France", region=EUROPE, gazette="Journal officiel de la République française",
        issue_date=day, issue=issue, section=section, issuing_body=issuing_body, type=nature, native_id=identifier,
        title=title, official_link="https://www.legifrance.gouv.fr/jorf/id/" + identifier, document_link=eli)


def _jorf_read(tar):
    """Read an archive of the French open data folder.

    Returns the issues as (date, name of the issue, items) and, for each text, its kind and its permanent address.
    """
    issues, texts = [], {}
    for number, member in enumerate(tar):
        if number % 2000 == 0:
            tar.members = []  # the large archive holds millions of files, and their descriptions are not needed again
        name = member.name.rsplit("/", 1)[-1]
        if not member.isfile() or not name.endswith(".xml"):
            continue
        if name.startswith("JORFCONT"):
            root = ET.fromstring(tar.extractfile(member).read())
            items, structure = [], root.find("STRUCTURE_TXT")
            if structure is not None:
                _jorf_items(structure, [], items, set())
            issues.append((clean(root.findtext(".//META_CONTENEUR/DATE_PUBLI")), clean(root.findtext(".//META_CONTENEUR/TITRE")), items))
        elif name.startswith("JORFTEXT"):
            head = decode(tar.extractfile(member).read(4000))
            nature = re.search(r"<NATURE>([^<]*)</NATURE>", head)
            eli = re.search(r"<ID_ELI>([^<]*)</ID_ELI>", head)
            known = texts.get(name[:-4], ("", ""))
            texts[name[:-4]] = (known[0] or sys.intern(nature.group(1) if nature else ""), known[1] or (eli.group(1) if eli else ""))
    return issues, texts


def _jorf_day(day, issues, texts):
    """The records of one date, from every issue of that date."""
    found, seen = [], set()
    for issue_day, issue, items in issues:
        if issue_day != day:
            continue
        for path, identifier, title in items:
            if identifier not in seen:
                seen.add(identifier)
                found.append(_jorf_record(day, issue, path, identifier, title, texts))
    return found


def jorf_records(archive, day):
    """Read one file of the French open data folder and return the items of the issue of that day."""
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as tar:
        issues, texts = _jorf_read(tar)
    return _jorf_day(day, issues, texts)


JORF_FOLDER = "https://echanges.dila.gouv.fr/OPENDATA/JORF/"


# The service that publishes the file (DILA) describes it as the documents of the "Lois et décrets" edition
# since 1990. The file also holds texts of 1861 to 1989, but only some of the texts of each issue of that time,
# and for many dates of that time none. The collection shows the same: about 27 texts a date in 1989 and 67 in 1990.
JORF_WHOLE_ISSUES_SINCE = "1990-01-01"
JORF_OLDER = "some of the texts that were published before 1990"
JORF_READING = ", read as whole issues since 1990 and as some of the texts before 1990"


def fr_jorf_large_file(reader, done):
    """The folder holds one large file with the older issues, and daily files after it. The large file is taken in once."""
    status, body = reader.get(JORF_FOLDER, reuse=True)
    _answered(status)
    names = sorted(set(re.findall(r'href="(Freemium_jorf_global_\d{8}-\d+\.tar\.gz)"', decode(body))))
    if not names or any(what.endswith(JORF_READING) for what in done):
        return None
    return names[-1] + JORF_READING, _jorf_large_file_parts(reader, JORF_FOLDER + names[-1])


def _jorf_large_file_parts(reader, address):
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "jorf.tar.gz")
        reader.download(address, path)
        with tarfile.open(path, mode="r|*") as tar:
            issues, texts = _jorf_read(tar)
    today = date.today().isoformat()
    by_year = {}
    for issue in issues:
        if A_DATE.match(issue[0]) and "1800-01-01" <= issue[0] <= today:
            by_year.setdefault(issue[0][:4], []).append(issue)
    days = sorted(issue[0] for year in by_year.values() for issue in year)
    for year in sorted(by_year):
        in_year = sorted(by_year[year], key=lambda issue: (issue[0], issue[1]))
        by_day = {day: _jorf_day(day, in_year, texts) for day in sorted({issue[0] for issue in in_year})}
        first, last = max(year + "-01-01", days[0]), min(year + "-12-31", days[-1])
        if first < JORF_WHOLE_ISSUES_SINCE:
            yield first, last, by_day, JORF_OLDER
        else:
            yield first, last, by_day


def fr_jorf(reader, day):
    folder = JORF_FOLDER
    status, body = reader.get(folder, reuse=True)
    _answered(status)
    listing, stamp = decode(body), day.replace("-", "")
    names = sorted(set(re.findall(r'href="(JORF_%s-\d+\.tar\.gz)"' % stamp, listing)))
    oldest = min(re.findall(r'href="JORF_(\d{8})-\d+\.tar\.gz"', listing), default="")
    if not names and oldest and stamp < oldest:
        # The folder keeps daily files for a few weeks only. Older issues are inside one large yearly file.
        raise NotAvailable("the open data folder holds daily files from %s-%s-%s onwards, and this date is earlier"
                           % (oldest[:4], oldest[4:6], oldest[6:]))
    for name in names:
        status, archive = reader.get(folder + name)
        _answered(status)
        found = jorf_records(archive, day)
        if found:
            # The first file of a day holds that day's issue. Later files of the day repeat it among older issues.
            return found
    return []


# ---------------------------------------------------------------- Switzerland and Luxembourg

JOLUX_QUERY = """PREFIX jolux: <http://data.legilux.public.lu/resource/ontology/jolux#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?act ?lang ?title WHERE {
  ?act jolux:publicationDate "%s"^^xsd:date ; a jolux:Act .
  OPTIONAL { ?act jolux:isRealizedBy ?e . ?e jolux:title ?title ; jolux:language ?lang }
} LIMIT 10000"""


def jolux_acts(reader, endpoint, day, languages):
    """Acts published on a date, from a service that uses the JOLux data model: (address, title) pairs."""
    acts = {}
    for row in sparql(reader, endpoint, JOLUX_QUERY % day, ("act", "lang", "title")):
        if row.get("act"):
            titles = acts.setdefault(row["act"], {})
            if row.get("title"):
                titles.setdefault((row.get("lang") or "").rsplit("/", 1)[-1], row["title"].replace("\\n", " "))
    pairs = []
    for act in sorted(acts):
        titles = acts[act]
        pairs.append((act, next((titles[l] for l in languages if l in titles), "") or next(iter(titles.values()), "")))
    return pairs


def _ch_record(day, act, title):
    gazettes = {"fga": "Bundesblatt (Federal Gazette)", "oc": "Amtliche Sammlung des Bundesrechts (Official Compilation of Federal Legislation)"}
    name = act.split("/eli/", 1)[-1]
    return record(
        source="ch_fedlex", government="Switzerland", region=EUROPE, gazette=gazettes.get(name.split("/")[0], "Fedlex"),
        issue_date=day, native_id=name, title=title, official_link="https://www.fedlex.admin.ch/eli/%s/de" % name)


def ch_fedlex(reader, day):
    return [_ch_record(day, act, title)
            for act, title in jolux_acts(reader, "https://fedlex.data.admin.ch/sparqlendpoint", day, ("DEU", "FRA", "ITA"))]


def ch_fedlex_range(reader, first, last):
    """Every date from first to last in one question: {date: records}."""
    found = jolux_range(reader, "https://fedlex.data.admin.ch/sparqlendpoint", first, last, ("DEU", "FRA", "ITA"))
    return {day: [_ch_record(day, act, title) for act, title in pairs] for day, pairs in found.items()}


def _lu_record(day, act, title):
    name = act.split("/eli/", 1)[-1]
    part = "Mémorial A" if name.startswith("etat/leg/") else "Mémorial B" if name.startswith("etat/adm/") else ""
    return record(
        source="lu_legilux", government="Luxembourg", region=EUROPE,
        gazette="Journal officiel du Grand-Duché de Luxembourg" + (", " + part if part else ""),
        issue_date=day, native_id=name, title=title, official_link="https://legilux.public.lu/eli/" + name)


def lu_legilux(reader, day):
    return [_lu_record(day, act, title)
            for act, title in jolux_acts(reader, "https://data.legilux.public.lu/sparqlendpoint", day, ("FRA", "DEU"))]


JOLUX_RANGE_QUERY = """PREFIX jolux: <http://data.legilux.public.lu/resource/ontology/jolux#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?act ?date ?lang ?title WHERE {
  ?act jolux:publicationDate ?date ; a jolux:Act .
  FILTER(?date >= "%s"^^xsd:date && ?date <= "%s"^^xsd:date)
  OPTIONAL { ?act jolux:isRealizedBy ?e . ?e jolux:title ?title ; jolux:language ?lang }
} LIMIT 10000"""
def jolux_range(reader, endpoint, first, last, languages):
    """Acts published from first to last, from a service that uses the JOLux data model: {date: [(address, title)]}."""
    acts = {}
    for row in sparql_range(reader, endpoint, JOLUX_RANGE_QUERY, first, last, ("act", "date", "lang", "title")):
        day = (row.get("date") or "")[:10]
        if row.get("act") and first <= day <= last:
            titles = acts.setdefault((day, row["act"]), {})
            if row.get("title"):
                titles.setdefault((row.get("lang") or "").rsplit("/", 1)[-1], row["title"].replace("\\n", " "))
    found = {}
    for day, act in sorted(acts):
        titles = acts[(day, act)]
        found.setdefault(day, []).append((act, next((titles[l] for l in languages if l in titles), "") or next(iter(titles.values()), "")))
    return found


def lu_legilux_range(reader, first, last):
    """Every date from first to last in one question: {date: records}."""
    found = jolux_range(reader, "https://data.legilux.public.lu/sparqlendpoint", first, last, ("FRA", "DEU"))
    return {day: [_lu_record(day, act, title) for act, title in pairs] for day, pairs in found.items()}


# ---------------------------------------------------------------- Poland: Dziennik Ustaw and Monitor Polski

def pl_journals(reader, day):
    journals = (("DU", "Dziennik Ustaw", "https://dziennikustaw.gov.pl/"),
                ("MP", "Monitor Polski", "https://monitorpolski.gov.pl/"))
    found = []
    for publisher, gazette, site in journals:
        # This is the list of the whole year, so one run asks for it once and uses it for every date.
        status, body = reader.get("https://api.sejm.gov.pl/eli/acts/%s/%s" % (publisher, day[:4]), reuse=True)
        _answered(status)
        for item in json.loads(body).get("items") or []:
            # Older acts carry the date of announcement and no date of promulgation.
            if (item.get("promulgation") or item.get("announcementDate")) != day:
                continue
            eli = item.get("ELI") or ""
            found.append(record(
                source="pl_journals", government="Poland", region=EUROPE, gazette=gazette, issue_date=day,
                issue=item.get("displayAddress"), type=item.get("type"), native_id=eli, title=item.get("title"),
                official_link=site + eli, document_link="https://api.sejm.gov.pl/eli/acts/%s/text.pdf" % eli))
    return found


# ---------------------------------------------------------------- United Kingdom: legislation.gov.uk

ATOM = "{http://www.w3.org/2005/Atom}"


def uk_legislation(reader, day):
    url = "https://www.legislation.gov.uk/new/%s/data.feed" % day
    found, pages = [], 0
    while url and pages < 20:
        pages += 1
        status, body = reader.get(url)
        if status == 404:
            break
        _answered(status)
        root = ET.fromstring(body)
        for entry in root.iter(ATOM + "entry"):
            links = entry.findall(ATOM + "link")
            link = next((l.get("href") for l in links if l.get("rel") in (None, "alternate")), "") or \
                next((l.get("href") for l in links if l.get("href")), "")
            kind = next((child.get("Value") for child in entry.iter() if child.tag.endswith("DocumentMainType")), "")
            title = entry.find(ATOM + "title")
            found.append(record(
                source="uk_legislation", government="United Kingdom", region=EUROPE, gazette="legislation.gov.uk, new legislation",
                issue_date=day, type=kind, native_id=entry.findtext(ATOM + "id"),
                title="".join(title.itertext()) if title is not None else "",  # a title in two languages holds inner parts
                summary=entry.findtext(ATOM + "summary"), official_link=link))
        url = next((l.get("href") for l in root.findall(ATOM + "link") if l.get("rel") == "next"), None)
    return found


# ---------------------------------------------------------------- United Kingdom: The Gazette

# Notice codes from 1100 to 2299 are notices of the state and of public bodies: state, Parliament, church,
# public finance, transport, planning, health, environment, water, agriculture, energy, post and telecommunications.
# Codes from 2300 are mixed notices, insolvency notices and notices about private persons, such as bankruptcy
# orders and the estates of people who have died. Those are not collected.
UK_GAZETTE_FIRST_CODE_NOT_COLLECTED = 2300


def _gazette_record(entry, day, seen):
    code = str(entry.get("f:notice-code") or "")
    number = str(entry.get("id") or "").rstrip("/").rsplit("/", 1)[-1]
    if not code.isdigit() or int(code) >= UK_GAZETTE_FIRST_CODE_NOT_COLLECTED or not number or number in seen:
        return None
    seen.add(number)
    category = entry.get("category")
    # The feed gives the name of the category as the title, and the first words of the notice as its content.
    opening = html.unescape(re.sub(r"<[^>]+>", " ", _text(entry.get("content"))))
    return record(
        source="uk_gazette", government="United Kingdom", region=EUROPE, gazette="The Gazette", issue_date=day,
        section="Notice code " + code, type=_text(category.get("@term") if isinstance(category, dict) else category),
        native_id=number, title=_text(entry.get("title")), summary=opening,
        official_link="https://www.thegazette.co.uk/notice/" + number)


def _gazette_pages(reader, address):
    """Every entry of a search of the notice feed, page by page."""
    page = 1
    while page <= 400:
        status, body = reader.get(address + "&results-page-size=100&results-page=%d" % page)
        if status == 404:
            return
        _answered(status)
        data = json.loads(body)
        entries = _list(data.get("entry"))
        for entry in entries:
            yield entry
        if not entries or page * 100 >= int(data.get("f:total") or 0):
            return
        page += 1


def uk_gazette(reader, day):
    address = "https://www.thegazette.co.uk/all-notices/notice/data.json?start-publish-date=%s&end-publish-date=%s" % (day, day)
    seen = set()
    found = [_gazette_record(entry, day, seen) for entry in _gazette_pages(reader, address)]
    return [rec for rec in found if rec]


# The feed can be asked for chosen notice codes. Codes run from 01 upward inside each group, and the groups of
# the state and of public bodies are 11 to 22, so the codes 01 to 49 of each of those groups are asked for.
UK_GAZETTE_CODES = ",".join("%d%02d" % (group, number) for group in range(11, 23) for number in range(1, 50))


def uk_gazette_range(reader, first, last):
    """Every date from first to last with the wanted notice codes only: {date: records}. This is much faster than
    reading every notice of every date, because most notices are insolvency notices that are not collected."""
    address = ("https://www.thegazette.co.uk/all-notices/notice/data.json?start-publish-date=%s&end-publish-date=%s&noticetypes=%s"
               % (first, last, UK_GAZETTE_CODES))
    found, seen = {}, set()
    for entry in _gazette_pages(reader, address):
        day = str(entry.get("published") or "")[:10]
        if not first <= day <= last:
            raise IOError("a notice in the answer has no date inside the range that was asked for")
        rec = _gazette_record(entry, day, seen)
        if rec:
            found.setdefault(day, []).append(rec)
    return found


# ---------------------------------------------------------------- Australia: Federal Register of Legislation

def au_legislation(reader, day):
    next_day = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    condition = "asMadeRegisteredAt ge %sT00:00:00 and asMadeRegisteredAt lt %sT00:00:00" % (day, next_day)
    url = ("https://api.prod.legislation.gov.au/v1/titles?$count=true&$top=200&$select=id,name,collection,makingDate,asMadeRegisteredAt"
           "&$orderby=asMadeRegisteredAt&$filter=" + urllib.parse.quote(condition))
    found, seen, pages = [], set(), 0
    while url and pages < 50:
        pages += 1
        status, body = reader.get(url)
        _answered(status)
        data = json.loads(body)
        items = data.get("value") or []
        for item in items:
            identifier = item.get("id") or ""
            if not identifier or identifier in seen:
                continue
            seen.add(identifier)
            found.append(record(
                source="au_legislation", government="Australia", region=OCEANIA, gazette="Federal Register of Legislation",
                issue_date=day, type=item.get("collection"), native_id=identifier, title=item.get("name"),
                official_link="https://www.legislation.gov.au/%s/asmade/text" % identifier))
        url = data.get("@odata.nextLink")
        if not url and items and len(seen) < int(data.get("@odata.count") or 0):
            url = ("https://api.prod.legislation.gov.au/v1/titles?$count=true&$top=200&$skip=%d"
                   "&$select=id,name,collection,makingDate,asMadeRegisteredAt&$orderby=asMadeRegisteredAt&$filter=%s"
                   % (len(seen), urllib.parse.quote(condition)))
    return found


# ---------------------------------------------------------------- Austria: Bundesgesetzblatt

def at_bgbl(reader, day):
    base = ("https://data.bka.gv.at/ris/api/v2.6/Bundesrecht?Applikation=BgblAuth&Kundmachung.Von=%s&Kundmachung.Bis=%s"
            "&DokumenteProSeite=OneHundred&Seitennummer=" % (day, day))
    found, seen, page = [], set(), 1
    while page <= 20:
        status, body = reader.get(base + str(page))
        _answered(status)
        result = json.loads(body).get("OgdSearchResult") or {}
        if result.get("Error"):
            raise IOError("the service answered with an error: %s" % clean((result["Error"] or {}).get("Message"))[:200])
        results = result.get("OgdDocumentResults") or {}
        references = _list(results.get("OgdDocumentReference"))
        for reference in references:
            meta = (reference.get("Data") or {}).get("Metadaten") or {}
            technical, federal = meta.get("Technisch") or {}, meta.get("Bundesrecht") or {}
            issue = federal.get("BgblAuth") or {}
            identifier = technical.get("ID") or ""
            if not identifier or identifier in seen or (issue.get("Ausgabedatum") or day) != day:
                continue
            seen.add(identifier)
            found.append(record(
                source="at_bgbl", government="Austria", region=EUROPE, gazette="Bundesgesetzblatt für die Republik Österreich",
                issue_date=day, issue=issue.get("Bgblnummer"), section=issue.get("Teil"), issuing_body=_text(technical.get("Organ")),
                type=issue.get("Typ"), native_id=identifier, title=federal.get("Titel") or federal.get("Kurztitel"),
                summary=federal.get("Kurztitel") if federal.get("Titel") else "", official_link=federal.get("Eli"),
                document_link=(meta.get("Allgemein") or {}).get("DokumentUrl")))
        hits = results.get("Hits") or {}
        if not references or page * int(hits.get("@pageSize") or 100) >= int(hits.get("#text") or 0):
            break
        page += 1
    return found


# ---------------------------------------------------------------- China: State Council policy releases

def cn_state_council(reader, day):
    # One list holds the State Council's policy releases with the date of each, so one run asks for it once.
    status, body = reader.get("https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json", reuse=True)
    _answered(status)
    items = [item for item in json.loads(decode(body).lstrip(chr(0xFEFF))) if isinstance(item, dict)]
    oldest = min((str(item.get("DOCRELPUBTIME"))[:10] for item in items if item.get("DOCRELPUBTIME")), default="")
    if oldest and day < oldest:
        raise NotAvailable("the list of policy releases starts on %s, and this date is earlier" % oldest)
    found, seen = [], set()
    for item in items:
        link = item.get("URL") or ""
        if str(item.get("DOCRELPUBTIME") or "")[:10] != day or not link or link in seen:
            continue
        seen.add(link)
        number = re.search(r"content_(\d+)", link)
        found.append(record(
            source="cn_state_council", government="China", region=EAST_ASIA, gazette="State Council policy releases (gov.cn)",
            issue_date=day, native_id=number.group(1) if number else link, title=item.get("TITLE"), summary=item.get("SUB_TITLE"),
            official_link=link))
    return found


# ---------------------------------------------------------------- Türkiye: Resmî Gazete

def tr_resmi_gazete(reader, day):
    stamp = day.replace("-", "")
    index = "https://www.resmigazete.gov.tr/eskiler/%s/%s/%s.htm" % (day[:4], day[5:7], stamp)
    status, body = reader.get(index)
    if status == 404:
        return []
    _answered(status)
    found, seen = [], set()
    for href, text, heading in anchors(decode(body, "cp1254")):
        name = href.split("#")[0].rsplit("/", 1)[-1]
        # The items of an issue are files named after its date, such as 20261120-1.htm or 20261120-2.pdf.
        if not re.match(r"^%s(?:M\d+)?-\d+(?:-\d+)?\.(?:htm|html|pdf)$" % stamp, name, re.IGNORECASE) or not text or name in seen:
            continue
        seen.add(name)
        found.append(record(
            source="tr_resmi_gazete", government="Türkiye", region=MIDDLE_EAST, gazette="Resmî Gazete", issue_date=day,
            section=heading, native_id=name, title=re.sub(r"^[\s\u2013\u2014-]+", "", text),
            official_link=urllib.parse.urljoin(index, href)))
    return found


# ---------------------------------------------------------------- Austria: the law gazettes from 1848 to 2003

# The gazette since 2004 is asked for by date (at_bgbl above). The two older parts of Austria's legal information
# system cannot be asked for by date. Each is one long list, newest first, which is read once from end to end:
# BgblPdf holds the Bundesgesetzblatt from 1945 to 2003, and BgblAlt holds the state law gazettes from 1848 to 1940.

def _ris_older_record(reference, part_name):
    data = reference.get("Data") or {}
    meta = data.get("Metadaten") or {}
    technical, federal = meta.get("Technisch") or {}, meta.get("Bundesrecht") or {}
    part = federal.get(part_name) or {}
    day, identifier = clean(part.get("Kundmachungsdatum")), clean(technical.get("ID"))
    if not identifier or not A_DATE.match(day):
        return None
    documents = data.get("Dokumentliste") or {}
    addresses = [url for content in _list(documents.get("ContentReference") if isinstance(documents, dict) else None)
                 for url in _list((content.get("Urls") or {}).get("ContentUrl"))]
    pdf = next((url.get("Url") for url in addresses if url.get("DataType") == "Pdf"), "")
    return record(
        source="at_bgbl", government="Austria", region=EUROPE,
        gazette=clean(part.get("Kundmachungsorgan")) or "Bundesgesetzblatt für die Republik Österreich",
        issue_date=day, issue=part.get("Bgblnummer") or part.get("Fundstelle"),
        section=part.get("Teil") or ("Stück %s" % clean(part.get("Stueck")) if part.get("Stueck") else ""),
        issuing_body=_text(technical.get("Organ")), type=part.get("Typ"), native_id=identifier,
        title=federal.get("Titel") or federal.get("Kurztitel"), summary=federal.get("Kurztitel") if federal.get("Titel") else "",
        official_link=(meta.get("Allgemein") or {}).get("DokumentUrl"), document_link=pdf or part.get("AlexUrl"))


def _ris_whole_list(reader, part_name):
    """Every document of one older part, page by page, as one piece: (first date, last date, {date: records})."""
    base = "https://data.bka.gv.at/ris/api/v2.6/Bundesrecht?Applikation=%s&DokumenteProSeite=OneHundred&Seitennummer=" % part_name
    by_day, seen, page, pages = {}, set(), 1, 1
    while page <= pages and page <= 900:
        status, body = reader.get(base + str(page))
        _answered(status)
        result = json.loads(body).get("OgdSearchResult") or {}
        if result.get("Error"):
            raise IOError("the service answered with an error: %s" % clean((result["Error"] or {}).get("Message"))[:200])
        results = result.get("OgdDocumentResults") or {}
        hits = results.get("Hits") or {}
        pages = -(-int(hits.get("#text") or 0) // int(hits.get("@pageSize") or 100))
        for reference in _list(results.get("OgdDocumentReference")):
            rec = _ris_older_record(reference, part_name)
            if rec and rec["native_id"] not in seen:
                seen.add(rec["native_id"])
                by_day.setdefault(rec["issue_date"], []).append(rec)
        page += 1
    if by_day:
        yield min(by_day), max(by_day), by_day


def at_bgbl_1945_to_2003(reader, done):
    return None if "BgblPdf" in done else ("BgblPdf", _ris_whole_list(reader, "BgblPdf"))


def at_bgbl_1848_to_1940(reader, done):
    return None if "BgblAlt" in done else ("BgblAlt", _ris_whole_list(reader, "BgblAlt"))


# ---------------------------------------------------------------- Italy: Gazzetta Ufficiale, Serie Generale

IT_SITE = "https://www.gazzettaufficiale.it"
IT_ISSUE = re.compile(r"caricaDettaglio\?dataPubblicazioneGazzetta=(\d{4}-\d{2}-\d{2})&(?:amp;)?numeroGazzetta=(\d+)")
# The contents page of an issue names a heading, then the body that issued the acts, then each act.
IT_PART = re.compile(
    r'<span class="(rubrica|emettitore)">(.*?)</span>'
    r'|<span class="risultato">\s*<a href="([^"]+)">\s*<span class="data">(.*?)</span>\s*</a>\s*<a href="[^"]+">(.*?)<span class="riferimento">',
    re.DOTALL)


def it_gazzetta(reader, day):
    # The list of the issues of a year gives the number of the issue of each date. One run asks for it once.
    status, body = reader.get("%s/ricercaArchivioCompleto/serie_generale/%s" % (IT_SITE, day[:4]), reuse=True)
    if status == 404:
        return []
    _answered(status)
    numbers = sorted({number for issue_day, number in IT_ISSUE.findall(decode(body)) if issue_day == day}, key=int)
    found, seen = [], set()
    for number in numbers:
        status, body = reader.get("%s/gazzetta/serie_generale/caricaDettaglio?dataPubblicazioneGazzetta=%s&numeroGazzetta=%s"
                                  % (IT_SITE, day, number))
        _answered(status)
        section = issuing_body = ""
        for kind, heading, href, act, title in IT_PART.findall(decode(body)):
            if kind == "rubrica":
                section, issuing_body = _plain(heading), ""
            elif kind == "emettitore":
                issuing_body = _plain(heading)
            else:
                code = re.search(r"codiceRedazionale=([0-9A-Za-z]+)", html.unescape(href))
                if not code or code.group(1) in seen:
                    continue
                seen.add(code.group(1))
                named = _plain(act)  # such as: DECRETO-LEGGE 13 novembre 2026, n. 207
                kind_of_act = re.match(r"[^\d]*", named).group(0).strip(" ,")
                found.append(record(
                    source="it_gazzetta", government="Italy", region=EUROPE, gazette="Gazzetta Ufficiale della Repubblica Italiana, Serie Generale",
                    issue_date=day, issue="n. %s" % number, section=section, issuing_body=issuing_body, type=kind_of_act or named,
                    native_id=code.group(1), title=re.sub(r"\s*\(%s\)\s*$" % re.escape(code.group(1)), "", _plain(title)), summary=named,
                    official_link="%s/eli/id/%s/%s/%s/%s/sg" % (IT_SITE, day[:4], day[5:7], day[8:], code.group(1))))
    return found


# ---------------------------------------------------------------- Russia: official internet portal of legal information

RU_SITE = "http://publication.pravo.gov.ru"  # the portal's own address; its secure address uses a certificate that most computers do not know
# The federal parts of the portal. The part for the regions (about eight hundred acts a day) is not collected.
RU_PARTS = (("president", "President of the Russian Federation"), ("council_1", "Federation Council"), ("council_2", "State Duma"),
            ("assembly", "Federal Assembly"), ("government", "Government of the Russian Federation"),
            ("federal_authorities", "Federal executive bodies and federal state bodies"), ("court", "Constitutional Court"),
            ("international", "International treaties of the Russian Federation"),
            ("un_securitycouncil", "Resolutions of the United Nations Security Council"))


def _ru_names(reader, list_name):
    """The portal names bodies and kinds of act by a code. These two lists give the name for each code."""
    try:
        status, body = reader.get("%s/api/%s" % (RU_SITE, list_name), reuse=True)
        return {item.get("id"): item.get("name") for item in json.loads(body)} if status == 200 else {}
    except (IOError, ValueError, AttributeError):
        return {}  # the records are still right without these names


def ru_pravo_range(reader, first, last):
    """Every date from first to last: {date: records}."""
    bodies, kinds = _ru_names(reader, "SignatoryAuthorities"), _ru_names(reader, "DocumentTypes")
    # Without DocumentDateSearchType=1 the portal also narrows a whole month by the date on which an act was signed:
    # for the federal bodies in November 2026 it then gave 160 acts, and with it the 372 that were published in that month.
    asked = "PublishDateFrom=%s.%s.%s&PublishDateTo=%s.%s.%s&DocumentDateSearchType=1" % (
        first[8:], first[5:7], first[:4], last[8:], last[5:7], last[:4])
    by_day, seen = {}, set()
    for code, part in RU_PARTS:
        page, pages = 1, 1
        while page <= pages and page <= 300:
            status, body = reader.get("%s/api/Documents?block=%s&%s&PageSize=200&Index=%d" % (RU_SITE, code, asked, page))
            _answered(status)
            data = json.loads(body)
            pages = int(data.get("pagesTotalCount") or 0)
            for item in data.get("items") or []:
                day, number = str(item.get("publishDateShort") or "")[:10], clean(item.get("eoNumber"))
                _inside(day, first, last)
                if not number or number in seen:
                    continue
                seen.add(number)
                by_day.setdefault(day, []).append(record(
                    source="ru_pravo", government="Russia", region=RUSSIA_AND_CENTRAL_ASIA,
                    gazette="Official internet portal of legal information (publication.pravo.gov.ru)", issue_date=day,
                    issue=item.get("number"), section=part, issuing_body=bodies.get(item.get("signatoryAuthorityId")),
                    type=kinds.get(item.get("documentTypeId")), native_id=number,
                    title=item.get("complexName") or item.get("name"), official_link="%s/document/%s" % (RU_SITE, number),
                    document_link="%s/file/pdf?eoNumber=%s" % (RU_SITE, number)))
            page += 1
    return by_day


def ru_pravo(reader, day):
    return ru_pravo_range(reader, day, day).get(day, [])


# ---------------------------------------------------------------- Japan: e-Gov law database

JP_KINDS = {"Constitution": "Constitution", "Act": "Act", "CabinetOrder": "Cabinet Order", "ImperialOrder": "Imperial Order",
            "MinisterialOrdinance": "Ministerial Ordinance", "Rule": "Rule", "Misc": "Other"}


def jp_laws_range(reader, first, last):
    """Every date from first to last: {date: records}. The database lists a law under the date of its promulgation.
    It holds laws and orders as wholes: a law that only amends another law is not listed on its own."""
    by_day, seen, offset = {}, set(), 0
    while offset is not None and offset <= 50000:
        status, body = reader.get("https://laws.e-gov.go.jp/api/2/laws?promulgation_date_from=%s&promulgation_date_to=%s&limit=500&offset=%d"
                                  % (first, last, offset))
        _answered(status)
        data = json.loads(body)
        for law in data.get("laws") or []:
            info = law.get("law_info") or {}
            revision = law.get("current_revision_info") or law.get("revision_info") or {}
            day, identifier = clean(info.get("promulgation_date")), clean(info.get("law_id"))
            _inside(day, first, last)
            if not identifier or identifier in seen:
                continue
            seen.add(identifier)
            by_day.setdefault(day, []).append(record(
                source="jp_laws", government="Japan", region=EAST_ASIA, gazette="e-Gov law database (laws and orders by date of promulgation)",
                issue_date=day, issue=info.get("law_num"), section=revision.get("category"),
                type=JP_KINDS.get(info.get("law_type"), info.get("law_type")), native_id=identifier, title=revision.get("law_title"),
                summary=revision.get("abbrev"), official_link="https://laws.e-gov.go.jp/law/" + identifier))
        offset = data.get("next_offset")
    return by_day


def jp_laws(reader, day):
    return jp_laws_range(reader, day, day).get(day, [])


# ---------------------------------------------------------------- Sweden: Svensk författningssamling in the Riksdag's open data

def se_sfs_range(reader, first, last):
    """Every date from first to last: {date: records}. The date is the date on which a statute was issued.
    The list holds statutes as wholes: a statute that only amends another statute is not listed on its own."""
    by_day, seen, page, pages = {}, set(), 1, 1
    while page <= pages and page <= 200:
        status, body = reader.get("https://data.riksdagen.se/dokumentlista/?doktyp=sfs&from=%s&tom=%s&sort=datum&sortorder=asc"
                                  "&utformat=json&sz=200&p=%d" % (first, last, page))
        _answered(status)
        listing = json.loads(decode(body)).get("dokumentlista") or {}
        pages = int(listing.get("@sidor") or 0)
        for item in _list(listing.get("dokument")):
            day, identifier = str(item.get("datum") or "")[:10], clean(item.get("dok_id") or item.get("id"))
            _inside(day, first, last)
            if not identifier or identifier in seen:
                continue
            seen.add(identifier)
            by_day.setdefault(day, []).append(record(
                source="se_sfs", government="Sweden", region=EUROPE, gazette="Svensk författningssamling (statutes in the Riksdag's open data)",
                issue_date=day, issue=item.get("beteckning"), issuing_body=item.get("organ"), native_id=identifier,
                title=item.get("titel"), summary=item.get("undertitel"),
                official_link="https://data.riksdagen.se/dokument/%s.html" % identifier))
        page += 1
    return by_day


def se_sfs(reader, day):
    return se_sfs_range(reader, day, day).get(day, [])


# ---------------------------------------------------------------- Germany: Bundesgesetzblatt, Teil I and Teil II

DE_SITE = "https://www.recht.bund.de"
DE_META = "{http://recht.bund.de/rss/meta}"
DE_PARTS = {"I": "Bundesgesetzblatt Teil I", "II": "Bundesgesetzblatt Teil II"}
DE_FIRST_YEAR = 2023  # the Federal Law Gazette is published on this site since January 1, 2023


def _de_feed(reader):
    """The feed of the gazette holds the newest few hundred acts: [(date, record)], newest first."""
    status, body = reader.get(DE_SITE + "/rss/feeds/rss_bgbl-1-2.xml", reuse=True)
    _answered(status)
    found = []
    for item in ET.fromstring(body).iter("item"):
        day, link = clean(item.findtext("pubDate"))[:10], clean(item.findtext("link"))
        if not A_DATE.match(day) or not link:
            continue
        found.append((day, record(
            source="de_bgbl", government="Germany", region=EUROPE, gazette=DE_PARTS.get(clean(item.findtext(DE_META + "bgbl")), "Bundesgesetzblatt"),
            issue_date=day, issue=item.findtext(DE_META + "fundstelle"), section=item.findtext(DE_META + "sachgebiet"),
            issuing_body=item.findtext(DE_META + "initiant"), type=item.findtext(DE_META + "typ"),
            native_id=link.split("/eli/bund/", 1)[-1], title=item.findtext("title"), summary=item.findtext(DE_META + "shortTitle"),
            official_link=link)))
    return found


def de_bgbl(reader, day):
    items = _de_feed(reader)
    oldest = min((item_day for item_day, rec in items), default="")
    if not oldest or day <= oldest:
        # The oldest date in the feed may be cut off in the middle, so it is not taken from the feed either.
        raise NotAvailable("the feed of the gazette holds the newest acts only, from %s onwards, and this date is not after that" % (oldest or "no date"))
    return [rec for item_day, rec in items if item_day == day]


def _de_act(reader, part, year, number):
    """One act by its number, from its own page. Returns (date, record), or None where the number does not exist."""
    link = "%s/eli/bund/bgbl-%d/%d/%d" % (DE_SITE, part, year, number)
    status, body = reader.get(link)
    if status == 404:
        return None
    _answered(status)
    page = decode(body)
    title = re.search(r'<h1 id="introH"[^>]*>(.*?)</h1>', page, re.DOTALL)
    cited = re.search(r"BGBl\.\s*%d\s+I{1,2}\s+Nr\.\s*%d\s+vom\s+(\d{2})\.(\d{2})\.(\d{4})" % (year, number), _plain(page))
    if not title or not cited:
        return None
    day = "%s-%s-%s" % (cited.group(3), cited.group(2), cited.group(1))
    return day, record(
        source="de_bgbl", government="Germany", region=EUROPE, gazette=DE_PARTS["I" if part == 1 else "II"], issue_date=day,
        issue=cited.group(0), native_id="bgbl-%d/%d/%d" % (part, year, number), title=_plain(title.group(1)), official_link=link)


def de_bgbl_by_number(reader, done):
    """The acts that are older than the feed, read one by one by their numbers, once."""
    if "acts by number, before the feed" in done:
        return None
    return "acts by number, before the feed", _de_older_acts(reader)


def _de_older_acts(reader):
    feed_starts = min((day for day, rec in _de_feed(reader)), default=date.today().isoformat())
    by_day = {}
    for part in (1, 2):
        for year in range(DE_FIRST_YEAR, int(feed_starts[:4]) + 1):
            number, missing = 1, 0
            while missing < 5 and number <= 3000:
                found = _de_act(reader, part, year, number)
                number += 1
                if not found:
                    missing += 1  # a few numbers may be missing, and five in a row mean that the year has ended
                    continue
                missing = 0
                if found[0] > feed_starts:
                    break  # from here on the feed holds the acts, with more detail
                by_day.setdefault(found[0], []).append(found[1])
    if by_day:
        yield "%d-01-01" % DE_FIRST_YEAR, feed_starts, by_day


# ---------------------------------------------------------------- Lists that are sorted newest first and split into pages

def _rows_of_paged_list(reader, key, address_of_page, read_page, first, last):
    """The rows of a long list, sorted newest first and split into numbered pages, for the dates from first to last.

    read_page(text) returns (rows, number of the last page or None), and each row is (date, anything).
    The pages read during one run are remembered, so the walk back does not look for its place again every month.
    """
    memo = reader.memo.setdefault(key, {"pages": {}, "last_page": None})

    def page(number):
        if number not in memo["pages"]:
            status, body = reader.get(address_of_page(number))
            _answered(status)
            rows, last_page = read_page(decode(body))
            if last_page is not None:
                memo["last_page"] = last_page
            memo["pages"][number] = rows
        return memo["pages"][number]

    if not page(0):
        return []
    low, high = 0, memo["last_page"] or 0
    for number, rows in memo["pages"].items():  # what is already known narrows the search
        if rows and min(day for day, row in rows) > last:
            low = max(low, number + 1)
        elif number >= low:
            high = min(high, number)
    while low < high:  # find the first page that holds a date that is not after the last date wanted
        middle = (low + high) // 2
        rows = page(middle)
        if rows and min(day for day, row in rows) > last:
            low = middle + 1
        else:
            high = middle
    found, number = [], low
    while number <= (memo["last_page"] or 0):
        rows = page(number)
        if not rows:
            break
        found += [(day, row) for day, row in rows if first <= day <= last]
        if max(day for day, row in rows) < first:
            break
        number += 1
    return found


# ---------------------------------------------------------------- South Africa: government documents and gazette notices

ZA_SITE = "https://www.gov.za"
ZA_ROW = re.compile(r"<tr[^>]*>\s*<td[^>]*views-field-title-1.*?</tr>", re.DOTALL)


def _za_page(text):
    rows = []
    for row in ZA_ROW.findall(text):
        link = re.search(r'<div class="gazettetitle[^"]*">\s*<a href="([^"]+)"[^>]*>(.*?)</a>', row, re.DOTALL)
        day = re.search(r'views-field-field-gcisdoc-document-date">\s*<time datetime="(\d{4}-\d{2}-\d{2})', row)
        if not link or not day:
            continue
        details = [_plain(part) for part in re.findall(r'<div class="gazette-result">(.*?)</div>', row, re.DOTALL)]
        kind = re.search(r'views-field-field-gcisdoc-doctype">\s*(?:<a[^>]*>)?(.*?)(?:</a>|</td>)', row, re.DOTALL)
        notice = next((part for part in re.findall(r'<div class="gazette-result">(.*?)</div>', row, re.DOTALL) if "<h2" in part), "")
        rows.append((day.group(1), {
            "path": html.unescape(link.group(1)), "title": _plain(link.group(2)),
            "gazette": next((part for part in details if re.match(r"^G\s*\d+", part)), ""), "notice": _plain(notice),
            "comment": next((part.lstrip("- ") for part in details if part.lstrip("- ").lower().startswith("comment by")), ""),
            "kind": _plain(kind.group(1)) if kind else ""}))
    last_page = re.search(r'href="\?page=(\d+)"[^>]*title="Go to last page"', text)
    return rows, int(last_page.group(1)) if last_page else None


def za_gov_documents_range(reader, first, last):
    """Every date from first to last: {date: records}."""
    rows = _rows_of_paged_list(reader, "za_gov_documents", lambda number: "%s/documents/latest?page=%d" % (ZA_SITE, number),
                               _za_page, first, last)
    by_day, seen = {}, set()
    for day, row in rows:
        if row["path"] in seen:
            continue
        seen.add(row["path"])
        by_day.setdefault(day, []).append(record(
            source="za_gov_documents", government="South Africa", region=AFRICA,
            gazette="Government Gazette notices and government documents (gov.za)", issue_date=day, issue=row["gazette"],
            section=row["notice"], type=row["kind"], native_id=row["path"], title=row["title"], summary=row["comment"],
            official_link=ZA_SITE + row["path"]))
    return by_day


def za_gov_documents(reader, day):
    return za_gov_documents_range(reader, day, day).get(day, [])


# ---------------------------------------------------------------- Kenya, Tanzania, Uganda, Namibia: government gazettes listed by year

# Kenya Law and the three other sites run the same software. Each lists every issue of the government gazette of a year
# on one page. The lists name whole issues, not the notices inside them. Only sites that a body of the state runs are read.
# In the words of each site in December 2026:
#   Kenya     Kenya Law is the National Council for Law Reporting, a body set up by an Act of Parliament.
#   Tanzania  "TanzLII is operated by the Judiciary of Tanzania and the Office of the Attorney General, Chief Parliamentary Draftsman".
#   Uganda    "ULII is a project of the Law Reporting Committee of the Judiciary of Uganda."
#   Namibia   "NamibLII is a project of the Law Reform and Development Commission managed by the Directorate: Law Reform
#             of the Ministry of Justice of the Republic of Namibia."
# The sites for Zambia, Zimbabwe and Seychelles run on the same software and are not read, because each says that an
# independent body runs it.
GAZETTE_LISTS = {
    # source: (site, the country's letters in the address of an issue, government, gazette)
    "ke_gazette": ("https://new.kenyalaw.org", "ke", "Kenya", "Kenya Gazette"),
    "tz_gazette": ("https://tanzlii.org", "tz", "Tanzania", "Gazette of the United Republic of Tanzania"),
    "ug_gazette": ("https://ulii.org", "ug", "Uganda", "The Uganda Gazette"),
    "na_gazette": ("https://namiblii.org", "na", "Namibia", "Government Gazette of the Republic of Namibia"),
}
KE_SITE = GAZETTE_LISTS["ke_gazette"][0]


def _gazette_issue(letters):
    # The address of an issue holds its date. Some addresses have one more part before the date, such as
    # /akn/ke/officialGazette/gazette/2023-12-29/271/eng@2023-12-29, and some start with the language of the page, such as /en.
    return re.compile(r'href="((?:/[a-z]{2})?/akn/%s/officialGazette/(?:[A-Za-z][A-Za-z-]*/)?(\d{4}-\d{2}-\d{2})/[^"/]+/[^"]*)"[^>]*>(.*?)</a>'
                      % letters, re.DOTALL)


KE_ISSUE = _gazette_issue("ke")


def _gazette_list(source):
    """The reader for one of the sites above."""
    site, letters, government, gazette = GAZETTE_LISTS[source]
    issue_link = _gazette_issue(letters)

    def read(reader, day):
        # The site lists every issue of a year on one page. One run asks for that page once.
        status, body = reader.get("%s/gazettes/%s" % (site, day[:4]), reuse=True)
        if status == 404:
            return []
        _answered(status)
        found, seen = [], set()
        for path, issue_day, text in issue_link.findall(decode(body)):
            name, identifier = _plain(text), path.split("/officialGazette/", 1)[-1]
            if issue_day != day or identifier in seen or not name:
                continue
            seen.add(identifier)
            found.append(record(
                source=source, government=government, region=AFRICA, gazette=gazette, issue_date=day, issue=name,
                type="Whole issue", native_id=identifier, title=name, official_link=site + path))
        return found

    return read


ke_gazette, tz_gazette, ug_gazette, na_gazette = (_gazette_list(name) for name in ("ke_gazette", "tz_gazette", "ug_gazette", "na_gazette"))


# ---------------------------------------------------------------- Israel: the laws of the state in the Knesset's data service

IL_SERVICE = "https://knesset.gov.il/Odata/ParliamentInfo.svc/KNS_IsraelLaw"


def il_laws_range(reader, first, last):
    """Every date from first to last: {date: records}. The Knesset lists each law of the state under the date on which
    it was first published. The list holds laws as wholes: a law that only amends another law is not listed on its own."""
    by_day, seen, skip, count = {}, set(), 0, 1
    while skip < count and skip <= 20000:
        status, body = reader.get(
            IL_SERVICE + "?$format=json&$inlinecount=allpages&$orderby=PublicationDate,IsraelLawID&$skip=%d"
            "&$filter=PublicationDate%%20ge%%20datetime'%sT00:00:00'%%20and%%20PublicationDate%%20le%%20datetime'%sT23:59:59'"
            % (skip, first, last), {"Accept": "application/json"})
        _answered(status)
        data = json.loads(decode(body))
        rows = data.get("value") or []
        count = int(data.get("odata.count") or 0)
        if not rows:
            break
        skip += len(rows)
        for row in rows:
            day, identifier = clean(row.get("PublicationDate"))[:10], clean(str(row.get("IsraelLawID") or ""))
            _inside(day, first, last)
            if not identifier or identifier in seen:
                continue
            seen.add(identifier)
            by_day.setdefault(day, []).append(record(
                source="il_laws", government="Israel", region=MIDDLE_EAST,
                gazette="Laws of the State of Israel in the Knesset's legislation database (by date of first publication)",
                issue_date=day, type="Basic law" if row.get("IsBasicLaw") else "Budget law" if row.get("IsBudgetLaw") else "Law",
                native_id=identifier, title=row.get("Name"), summary=row.get("LawValidityDesc"),
                official_link="%s(%s)" % (IL_SERVICE, identifier)))
    return by_day


def il_laws(reader, day):
    return il_laws_range(reader, day, day).get(day, [])


# ---------------------------------------------------------------- Hungary: Magyar Közlöny and the journals published with it

HU_SITE = "https://magyarkozlony.hu"
HU_ISSUE = re.compile(r'href="(https://magyarkozlony\.hu/dokumentumok/([0-9a-f]+)/megtekintes)"[^>]*>\s*<b itemprop="name">([^<]+)</b>'
                      r'.*?itemprop="datePublished" content="(\d{4}-\d{2}-\d{2})"', re.DOTALL)


def hu_kozlony_range(reader, first, last):
    """Every date from first to last, which lie in one month: {date: records}. The site lists the issues of a month,
    ten to a page, newest first. The list names whole issues, not the acts inside them."""
    if first[:7] != last[:7]:
        raise IOError("the list of issues answers for one month at a time")
    by_day, seen, page = {}, set(), 1
    while page <= 80:
        status, body = reader.get("%s/?query=%%2A&year=%d&month=%d&page=%d" % (HU_SITE, int(first[:4]), int(first[5:7]), page), reuse=True)
        _answered(status)
        text = decode(body)
        for link, identifier, name, day in HU_ISSUE.findall(text):
            # The site answers with its newest issues when it does not understand a month, so the month of each issue is checked.
            _inside(day, first[:8] + "01", first[:8] + "31")
            name = clean(html.unescape(name))
            if not first <= day <= last or identifier in seen or not name:
                continue
            seen.add(identifier)
            journal = re.match(r"(.+?)\s+\d{4}\.", name)
            by_day.setdefault(day, []).append(record(
                source="hu_kozlony", government="Hungary", region=EUROPE, gazette=journal.group(1) if journal else "Magyar Közlöny",
                issue_date=day, issue=name, type="Whole issue", native_id=identifier, title=name, official_link=link))
        if 'rel="next"' not in text:
            break
        page += 1
    return by_day


def hu_kozlony(reader, day):
    return hu_kozlony_range(reader, day, day).get(day, [])


# ---------------------------------------------------------------- Bolivia: Gaceta Oficial del Estado Plurinacional de Bolivia

BO_SITE = "https://www.gacetaoficialdebolivia.gob.bo"
BO_LIST = BO_SITE + "/edicions/buscarEspeciales/13/page:%d"   # the list of the regular issues, fifty to a page, newest first
BO_ISSUE = re.compile(r'<p class="titulo\s*">\s*<a href="/edicions/view/([^"/]+)">.*?Fecha de Publicaci[^:<]*:\s*<strong>\s*(\d{2})-(\d{2})-(\d{4})\s*</strong>',
                      re.DOTALL)


def _bo_pages(reader):
    """How many pages the list of issues has. The site answers a page number that is too large with its last page."""
    memo = reader.memo.setdefault("bo_gaceta_list", {})
    if "pages" not in memo:
        status, body = reader.get(BO_LIST % 9999)
        _answered(status)
        current = re.search(r'<span class="current">\s*(\d+)\s*</span>', decode(body))
        if not current:
            raise IOError("the list of issues does not say how many pages it has")
        memo["pages"] = int(current.group(1))
    return memo["pages"]


def bo_gaceta_range(reader, first, last):
    """Every date from first to last: {date: records}. The list of issues gives the date of each issue, and the page
    of an issue names each law and decree in it with a short account of what it does."""
    pages = _bo_pages(reader)

    def read_page(text):
        rows = [("%s-%s-%s" % (year, month, date), issue) for issue, date, month, year in BO_ISSUE.findall(text)]
        return [row for row in rows if A_DATE.match(row[0])], pages - 1

    rows = _rows_of_paged_list(reader, "bo_gaceta", lambda number: BO_LIST % (number + 1), read_page, first, last)
    by_day, seen = {}, set()
    for day, issue in rows:
        if issue in seen:
            continue
        seen.add(issue)
        address = "%s/edicions/view/%s" % (BO_SITE, issue)
        status, body = reader.get(address)
        _answered(status)
        text = decode(body)
        if '/edicions/view/%s"' % issue not in text:
            raise IOError("the page of issue %s does not name that issue" % issue)
        found = []
        for part in text.split("<h6><b>")[1:]:
            heading, closed, rest = part.partition("</b></h6>")
            link = re.search(r'href="(/normas/verGratis[_a-z0-9]*/(\d+))"', rest)
            name = _plain(heading)
            if not closed or not link or not name:
                continue
            account = re.search(r'<div class="contentpaneopen">(.*?)</div>', rest, re.DOTALL)
            kind = re.match(r"(.+?)\s+N\s*[°ºo]", name)
            found.append(record(
                source="bo_gaceta", government="Bolivia", region=SOUTH_AMERICA, gazette="Gaceta Oficial del Estado Plurinacional de Bolivia",
                issue_date=day, issue="Edición " + issue, type=kind.group(1) if kind else name, native_id=link.group(2), title=name,
                summary=_plain(account.group(1)) if account else "", official_link=BO_SITE + link.group(1)))
        if not found:
            # An issue whose page names no law or decree is kept as a whole issue, so that its date is not empty.
            found.append(record(
                source="bo_gaceta", government="Bolivia", region=SOUTH_AMERICA, gazette="Gaceta Oficial del Estado Plurinacional de Bolivia",
                issue_date=day, issue="Edición " + issue, type="Whole issue", native_id=issue, title="Edición " + issue, official_link=address))
        by_day.setdefault(day, []).extend(found)
    return by_day


def bo_gaceta(reader, day):
    return bo_gaceta_range(reader, day, day).get(day, [])


# ---------------------------------------------------------------- Latvia: Latvijas Vēstnesis

LV_SITE = "https://www.vestnesis.lv"


def lv_vestnesis(reader, day):
    # The list of the issues of a year names the issue or issues of each date. One run asks for it once.
    status, body = reader.get("%s/laidiens/%s" % (LV_SITE, day[:4]), reuse=True)
    if status == 404:
        return []
    _answered(status)
    of_the_day = "/laidiens/%s/%s/%s/nr/" % (day[:4], day[5:7], day[8:])
    numbers = sorted({href.split(of_the_day, 1)[1].strip("/") for href, text, heading in anchors(decode(body)) if of_the_day in href})
    found, seen = [], set()
    for number in numbers:
        status, body = reader.get(LV_SITE + of_the_day + urllib.parse.quote(number))
        _answered(status)
        for href, text, heading in anchors(decode(body)):
            # Official publications are numbered inside the issue, such as 2026/1.4. Groups of announcements about
            # private persons and companies, such as auctions and inheritances, carry letters and are not collected.
            item = re.search(r"/op/%s/%s\.(\d+)$" % (day[:4], re.escape(number)), href)
            label = "OP %s/%s.%s" % (day[:4], number, item.group(1)) if item else ""
            if not item or href in seen or not text.startswith(label):
                continue  # the page also shows the newest publications of other issues, which begin with a date
            seen.add(href)
            title = text[len(label):].strip()
            kind = heading if heading and title.endswith(heading) and title != heading else ""
            found.append(record(
                source="lv_vestnesis", government="Latvia", region=EUROPE, gazette="Latvijas Vēstnesis", issue_date=day,
                issue="Nr. %s" % number, type=kind, native_id=label[3:], title=title[:len(title) - len(kind)].strip() if kind else title,
                official_link=urllib.parse.urljoin(LV_SITE, href)))
    return found


# ---------------------------------------------------------------- Croatia: Narodne novine

HR_SITE = "https://narodne-novine.nn.hr"
# The official part (službeni dio) and the part for international treaties (međunarodni ugovori). The part for
# announcements, which holds notices of companies and private persons, is not collected.
HR_PARTS = ((1, "sluzbeni", "Narodne novine, službeni dio"), (2, "medunarodni", "Narodne novine, međunarodni ugovori"))
HR_ROW = re.compile(r'<a href="/clanci/(?:sluzbeni|medunarodni)/(\d{4}_\d{2}_\d+_\d+)\.html"[^>]*>((?:(?!</a>).)*?)<span class="score".*?'
                    r'<div class="official-number-and-date">(.*?)</div>', re.DOTALL)
HR_CITED = re.compile(r"^NN\s+(\d+)/(\d{4}),\s*\((\d+)\),\s*(.*?),?\s*(\d{1,2})\.(\d{1,2})\.(\d{4})\.?$")


def _hr_page(text):
    rows = []
    for name, title, cited in HR_ROW.findall(text):
        parts = HR_CITED.match(_plain(cited))
        if not parts:
            continue
        issue, year, number, kind, date_of_month, month, year_of_date = parts.groups()
        rows.append(("%s-%02d-%02d" % (year_of_date, int(month), int(date_of_month)),
                     {"name": name, "title": _plain(title), "issue": "NN %s/%s" % (issue, year), "number": number, "kind": kind,
                      "cited": (year, issue, number)}))
    pages = [int(number) for number in re.findall(r"[?&](?:amp;)?str=(\d+)", text)]
    return rows, max(pages) if pages else None


def hr_narodne_novine_range(reader, first, last):
    """Every date from first to last, which must lie in one year: {date: records}.
    The site lists the acts of a year newest first, two hundred to a page."""
    by_day, seen = {}, set()
    for year in range(int(first[:4]), int(last[:4]) + 1):
        for category, folder, gazette in HR_PARTS:
            rows = _rows_of_paged_list(
                reader, "hr_narodne_novine %s %d" % (folder, year),
                lambda number: "%s/search.aspx?sortiraj=1&kategorija=%d&godina=%d&rpp=200&str=%d&qtype=3&pretraga=da"
                               % (HR_SITE, category, year, number), _hr_page, first, last)
            for day, row in rows:
                if (folder, row["name"]) in seen:
                    continue
                seen.add((folder, row["name"]))
                by_day.setdefault(day, []).append(record(
                    source="hr_narodne_novine", government="Croatia", region=EUROPE, gazette=gazette, issue_date=day,
                    issue=row["issue"], type=row["kind"], native_id="%s/%s" % (folder, row["name"]), title=row["title"],
                    official_link="%s/clanci/%s/%s.html" % (HR_SITE, folder, row["name"]),
                    document_link="%s/eli/%s/%s/%s/%s" % ((HR_SITE, folder) + row["cited"])))
    return by_day


def hr_narodne_novine(reader, day):
    return hr_narodne_novine_range(reader, day, day).get(day, [])


# ---------------------------------------------------------------- Peru: Diario Oficial El Peruano, Normas Legales

# The answer holds one article for each norm. A few articles carry a second class name, and they are norms too.
PE_ARTICLE = re.compile(r'<article class="edicionesoficiales_articulos[^"]*">(.*?)</article>', re.DOTALL)


def pe_peruano_range(reader, first, last):
    """Every date from first to last: {date: records}. The site's own search form is filled in with the two dates."""
    today = date.today()
    address = "https://diariooficial.elperuano.pe/Normas/Filtro?dateparam=" + urllib.parse.quote(
        "%02d/%02d/%d 00:00:00" % (today.month, today.day, today.year), safe="")
    in_their_form = lambda day: "%s/%s/%s" % (day[8:], day[5:7], day[:4])  # noqa: E731
    status, body = reader.get(address, form={"cddesde": in_their_form(first), "cdhasta": in_their_form(last)})
    _answered(status)
    by_day, seen, other_dates = {}, set(), 0
    for article in PE_ARTICLE.findall(decode(body)):
        link = re.search(r'<h5>\s*<a href="([^"]+)"[^>]*>(.*?)</a>', article, re.DOTALL)
        shown = re.search(r"Fecha:\s*(\d{2})/(\d{2})/(\d{4})", article)
        if not link or not shown:
            continue
        day = "%s-%s-%s" % (shown.group(3), shown.group(2), shown.group(1))
        identifier = html.unescape(link.group(1)).split("/dispositivo/", 1)[-1]
        if not first <= day <= last:
            other_dates += 1
            continue
        if identifier in seen:
            continue
        seen.add(identifier)
        sector = re.search(r"<h4>(.*?)</h4>", article, re.DOTALL)
        paragraphs = [_plain(text) for text in re.findall(r"<p>(.*?)</p>", article, re.DOTALL)]
        title = _plain(link.group(2))
        # The kind of norm is the words in capital letters at the start, such as RESOLUCIÓN MINISTERIAL, before its number.
        kind = []
        for word in title.split():
            if not word.isupper() or re.match(r"^N[°º.]", word):
                break
            kind.append(word)
        by_day.setdefault(day, []).append(record(
            source="pe_peruano", government="Peru", region=SOUTH_AMERICA, gazette="Diario Oficial El Peruano, Normas Legales",
            issue_date=day, issue="Edición extraordinaria" if "extraordinaria" in article.split("</h5>", 1)[-1].split("</p>", 1)[0].lower() else "",
            issuing_body=_plain(sector.group(1)) if sector else "", type=" ".join(kind), native_id=identifier,
            title=title, summary=next((text for text in paragraphs if text and not text.startswith("Fecha:")), ""),
            official_link=html.unescape(link.group(1))))
    if other_dates and not by_day:
        # When the form is not understood, the site answers with its newest issue. That must not be read as "nothing was published".
        raise IOError("the answer held %d items, and none of them has a date inside the range that was asked for" % other_dates)
    return by_day


def pe_peruano(reader, day):
    return pe_peruano_range(reader, day, day).get(day, [])


# Sources that can be asked for a whole range of dates in one go. The number is how many months one question covers.
# The walk back uses these and falls back to asking date by date when a range does not work.
RANGES = {
    "eu_official_journal": (eu_official_journal_range, 1),
    "ch_fedlex": (ch_fedlex_range, 1),
    "lu_legilux": (lu_legilux_range, 12),
    "uk_gazette": (uk_gazette_range, 1),
    "ru_pravo": (ru_pravo_range, 1),
    "jp_laws": (jp_laws_range, 12),
    "se_sfs": (se_sfs_range, 12),
    "za_gov_documents": (za_gov_documents_range, 1),
    "hr_narodne_novine": (hr_narodne_novine_range, 1),
    "pe_peruano": (pe_peruano_range, 1),
    "il_laws": (il_laws_range, 12),
    "hu_kozlony": (hu_kozlony_range, 1),
    "bo_gaceta": (bo_gaceta_range, 1),
}

# Months that were collected date by date and are collected once more by range, because the range finds more.
# For the European Union, the question for one date misses a few acts whose date is written in another form:
# for March 2025 the range held 898 acts and the dates held 892.
COLLECT_AGAIN_BY_RANGE_FROM = {"eu_official_journal": "2023-10"}

# Sources whose official service offers one large file or one long list in place of an answer for each date.
# Each entry is taken in once, before the walk back. What was taken in is written down in data/<source>/bulk.json.
BULK = {
    "fr_jorf": (fr_jorf_large_file,),
    "at_bgbl": (at_bgbl_1945_to_2003, at_bgbl_1848_to_1940),
    "de_bgbl": (de_bgbl_by_number,),
}

# Dates that an older version of a reader finished wrongly, and that are asked for once more: source -> (last date, version).
# Mexico's reader before version 0.4.0 could not read the index of issues older than 1999 and wrote "no items found".
# Kenya's reader of version 0.4.0 could not read the addresses of the issues of 2022 to 2024 and of 2003 and wrote "no items found".
# Peru's reader before version 0.4.2 left out about one norm in fourteen, those whose article carries a second class name.
ASK_AGAIN_BEFORE = {"mx_dof": ("1998-12-31", "0.4.0"), "ke_gazette": ("2026-12-11", "0.4.1"), "pe_peruano": ("2026-12-12", "0.4.2")}

# Some services list an act days or weeks after its date. A date of such a source is asked for again on every run
# until this many days have passed, so that acts listed late are not missed.
DAYS_TO_SETTLE = {"eu_official_journal": 14, "ch_fedlex": 7, "lu_legilux": 7, "cn_state_council": 7, "ru_pravo": 3,
                  "hr_narodne_novine": 3, "za_gov_documents": 21, "ke_gazette": 30, "se_sfs": 45, "jp_laws": 60,
                  "tz_gazette": 30, "ug_gazette": 30, "na_gazette": 30, "il_laws": 60, "hu_kozlony": 7, "bo_gaceta": 7}

# How many months in a row without an issue end the walk back, where the usual number does not fit a source.
# Poland's journals did not appear from 1940 to 1943, and one list answers for a whole year, so Poland looks across that gap.
# The European Union's journal and the notice feed of The Gazette have a known first date, so they stop after the usual six.
# Kenya Law's lists have gaps of several years, and one list answers for a whole year, so Kenya looks across twenty years.
# The same holds for the lists of Tanzania, Uganda and Namibia. The Riksdag's list holds nine Swedish statutes older than 1821,
# the oldest of 1800, and the Knesset's list holds laws of the nineteenth century that are decades apart.
EMPTY_MONTHS_THAT_END_THE_WALK_FOR = {"pl_journals": 72, "ke_gazette": 240, "it_gazzetta": 12, "pe_peruano": 12, "hr_narodne_novine": 24,
                                      "eu_official_journal": 6, "uk_gazette": 6, "tz_gazette": 240, "ug_gazette": 240, "na_gazette": 240,
                                      "se_sfs": 300, "il_laws": 600}

# The order here is the order of the output.
SOURCES = {
    "us_federal_register": (us_federal_register, "United States federal government", "Federal Register"),
    "ca_gazette": (ca_gazette, "Canada", "Canada Gazette, Parts I, II and III"),
    "mx_dof": (mx_dof, "Mexico", "Diario Oficial de la Federación"),
    "br_dou": (br_dou, "Brazil", "Diário Oficial da União, Seção 1"),
    "ar_boletin": (ar_boletin, "Argentina", "Boletín Oficial de la República Argentina, Primera Sección"),
    "pe_peruano": (pe_peruano, "Peru", "Diario Oficial El Peruano, Normas Legales"),
    "bo_gaceta": (bo_gaceta, "Bolivia", "Gaceta Oficial del Estado Plurinacional de Bolivia"),
    "eu_official_journal": (eu_official_journal, "European Union", "Official Journal of the European Union"),
    "es_boe": (es_boe, "Spain", "Boletín Oficial del Estado"),
    "fr_jorf": (fr_jorf, "France", "Journal officiel de la République française"),
    "de_bgbl": (de_bgbl, "Germany", "Bundesgesetzblatt, Teil I and Teil II"),
    "it_gazzetta": (it_gazzetta, "Italy", "Gazzetta Ufficiale della Repubblica Italiana, Serie Generale"),
    "ch_fedlex": (ch_fedlex, "Switzerland", "Bundesblatt and Amtliche Sammlung des Bundesrechts"),
    "lu_legilux": (lu_legilux, "Luxembourg", "Journal officiel du Grand-Duché de Luxembourg"),
    "pl_journals": (pl_journals, "Poland", "Dziennik Ustaw and Monitor Polski"),
    "uk_legislation": (uk_legislation, "United Kingdom", "legislation.gov.uk, new legislation"),
    "uk_gazette": (uk_gazette, "United Kingdom", "The Gazette, notices of the state and of public bodies"),
    "au_legislation": (au_legislation, "Australia", "Federal Register of Legislation"),
    "at_bgbl": (at_bgbl, "Austria", "Bundesgesetzblatt für die Republik Österreich"),
    "se_sfs": (se_sfs, "Sweden", "Svensk författningssamling (statutes in the Riksdag's open data)"),
    "lv_vestnesis": (lv_vestnesis, "Latvia", "Latvijas Vēstnesis"),
    "hr_narodne_novine": (hr_narodne_novine, "Croatia", "Narodne novine, službeni dio and međunarodni ugovori"),
    "tr_resmi_gazete": (tr_resmi_gazete, "Türkiye", "Resmî Gazete"),
    "ru_pravo": (ru_pravo, "Russia", "Official internet portal of legal information (publication.pravo.gov.ru)"),
    "cn_state_council": (cn_state_council, "China", "State Council policy releases (gov.cn)"),
    "jp_laws": (jp_laws, "Japan", "e-Gov law database (laws and orders by date of promulgation)"),
    "za_gov_documents": (za_gov_documents, "South Africa", "Government Gazette notices and government documents (gov.za)"),
    "ke_gazette": (ke_gazette, "Kenya", "Kenya Gazette"),
    "tz_gazette": (tz_gazette, "Tanzania", "Gazette of the United Republic of Tanzania"),
    "ug_gazette": (ug_gazette, "Uganda", "The Uganda Gazette"),
    "na_gazette": (na_gazette, "Namibia", "Government Gazette of the Republic of Namibia"),
    "il_laws": (il_laws, "Israel", "Laws of the State of Israel in the Knesset's legislation database (by date of first publication)"),
    "hu_kozlony": (hu_kozlony, "Hungary", "Magyar Közlöny and the journals published with it"),
}
