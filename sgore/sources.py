"""One reader per official gazette.

Each reader takes the shared Reader and a date (YYYY-MM-DD) and returns the list of records
published in that gazette on that date. A reader opens only the gazette's own official service.
A date with no issue returns an empty list.
"""
import csv
import html
import io
import json
import re
import tarfile
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from html.parser import HTMLParser

from .core import NotAvailable, clean, decode, record

US, EUROPE, CANADA_MEXICO, SOUTH_AMERICA, OCEANIA = "United States", "Europe", "Canada and Mexico", "South America", "Oceania"
MIDDLE_EAST, EAST_ASIA = "Middle East and North Africa", "East Asia"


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
        for href, text, heading in anchors(decode(body)):
            if "nota_detalle.php" not in href or not text:
                continue
            link = urllib.parse.urljoin(index, href)
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query)
            note = query.get("codigo", [""])[0]
            # The page shows another date when the date asked for has no issue, so the date in each link is checked.
            if not note or note in seen or query.get("fecha", [""])[0] != shown_date:
                continue
            seen.add(note)
            found.append(record(
                source="mx_dof", government="Mexico", region=CANADA_MEXICO, gazette="Diario Oficial de la Federación",
                issue_date=day, issue=edition, issuing_body=heading, native_id=note, title=text, official_link=link))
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

def _jorf_walk(node, path, texts, issue, day, found, seen):
    for child in node:
        if child.tag == "TM":
            _jorf_walk(child, path + [clean(child.findtext("TITRE_TM"))], texts, issue, day, found, seen)
        elif child.tag == "LIEN_TXT" and child.get("idtxt") and child.get("idtxt") not in seen:
            identifier = child.get("idtxt")
            seen.add(identifier)
            headings = [title for title in path if title and not title.lower().startswith("journal officiel")]
            issuing_body = headings[-1] if len(headings) > 1 else ""
            section = " / ".join(headings[:-1] if issuing_body else headings)
            nature, eli = texts.get(identifier, ("", ""))
            found.append(record(
                source="fr_jorf", government="France", region=EUROPE, gazette="Journal officiel de la République française",
                issue_date=day, issue=issue, section=section, issuing_body=issuing_body, type=nature, native_id=identifier,
                title=child.get("titretxt"), official_link="https://www.legifrance.gouv.fr/jorf/id/" + identifier,
                document_link=eli))


def jorf_records(archive, day):
    """Read one file of the French open data folder and return the items of the issue of that day."""
    issues, texts = [], {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as tar:
        for member in tar:
            name = member.name.rsplit("/", 1)[-1]
            if not member.isfile() or not name.endswith(".xml"):
                continue
            if name.startswith("JORFCONT"):
                issues.append(ET.fromstring(tar.extractfile(member).read()))
            elif name.startswith("JORFTEXT") and name[:-4] not in texts:
                head = decode(tar.extractfile(member).read(4000))
                nature = re.search(r"<NATURE>([^<]*)</NATURE>", head)
                eli = re.search(r"<ID_ELI>([^<]*)</ID_ELI>", head)
                texts[name[:-4]] = (nature.group(1) if nature else "", eli.group(1) if eli else "")
    found, seen = [], set()
    for root in issues:
        if clean(root.findtext(".//META_CONTENEUR/DATE_PUBLI")) != day:
            continue
        structure = root.find("STRUCTURE_TXT")
        if structure is not None:
            _jorf_walk(structure, [], texts, clean(root.findtext(".//META_CONTENEUR/TITRE")), day, found, seen)
    return found


def fr_jorf(reader, day):
    folder = "https://echanges.dila.gouv.fr/OPENDATA/JORF/"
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


# Sources that can be asked for a whole range of dates in one go. The number is how many months one question covers.
# The walk back uses these and falls back to asking date by date when a range does not work.
RANGES = {
    "eu_official_journal": (eu_official_journal_range, 1),
    "ch_fedlex": (ch_fedlex_range, 1),
    "lu_legilux": (lu_legilux_range, 12),
    "uk_gazette": (uk_gazette_range, 1),
}

# Months that were collected date by date and are collected once more by range, because the range finds more.
# For the European Union, the question for one date misses a few acts whose date is written in another form:
# for March 2025 the range held 898 acts and the dates held 892.
COLLECT_AGAIN_BY_RANGE_FROM = {"eu_official_journal": "2023-10"}

# The order here is the order of the output.
SOURCES = {
    "us_federal_register": (us_federal_register, "United States federal government", "Federal Register"),
    "ca_gazette": (ca_gazette, "Canada", "Canada Gazette, Parts I, II and III"),
    "mx_dof": (mx_dof, "Mexico", "Diario Oficial de la Federación"),
    "br_dou": (br_dou, "Brazil", "Diário Oficial da União, Seção 1"),
    "ar_boletin": (ar_boletin, "Argentina", "Boletín Oficial de la República Argentina, Primera Sección"),
    "eu_official_journal": (eu_official_journal, "European Union", "Official Journal of the European Union"),
    "es_boe": (es_boe, "Spain", "Boletín Oficial del Estado"),
    "fr_jorf": (fr_jorf, "France", "Journal officiel de la République française"),
    "ch_fedlex": (ch_fedlex, "Switzerland", "Bundesblatt and Amtliche Sammlung des Bundesrechts"),
    "lu_legilux": (lu_legilux, "Luxembourg", "Journal officiel du Grand-Duché de Luxembourg"),
    "pl_journals": (pl_journals, "Poland", "Dziennik Ustaw and Monitor Polski"),
    "uk_legislation": (uk_legislation, "United Kingdom", "legislation.gov.uk, new legislation"),
    "uk_gazette": (uk_gazette, "United Kingdom", "The Gazette, notices of the state and of public bodies"),
    "au_legislation": (au_legislation, "Australia", "Federal Register of Legislation"),
    "at_bgbl": (at_bgbl, "Austria", "Bundesgesetzblatt für die Republik Österreich"),
    "tr_resmi_gazete": (tr_resmi_gazete, "Türkiye", "Resmî Gazete"),
    "cn_state_council": (cn_state_council, "China", "State Council policy releases (gov.cn)"),
}
