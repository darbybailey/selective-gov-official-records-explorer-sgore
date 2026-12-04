"""One reader per official gazette.

Each reader takes the shared Reader and a date (YYYY-MM-DD) and returns the list of records
published in that gazette on that date. A reader opens only the gazette's own official service.
A date with no issue returns an empty list.
"""
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

from .core import decode, record

US, EUROPE, CANADA_MEXICO, SOUTH_AMERICA = "United States", "Europe", "Canada and Mexico", "South America"


def _list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _text(value):
    """Some services give a link as plain text and some as an object that holds the text."""
    if isinstance(value, dict):
        return value.get("texto") or value.get("#text") or value.get("text") or ""
    return value or ""


class Anchors(HTMLParser):
    """Collects every link on a page with its text and the nearest heading above it."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []      # (href, text, heading)
        self.heading = ""
        self._href = None
        self._text = []
        self._heading_text = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self._href, self._text = attrs["href"], []
        css = attrs.get("class") or ""
        if tag in ("h1", "h2", "h3", "h4", "h5") or "subtit" in css.lower():
            self._heading_text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)
        if self._heading_text is not None:
            self._heading_text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, " ".join("".join(self._text).split()), self.heading))
            self._href = None
        if self._heading_text is not None and tag in ("h1", "h2", "h3", "h4", "h5", "td", "div", "p", "span"):
            heading = " ".join("".join(self._heading_text).split())
            if heading:
                self.heading = heading
            self._heading_text = None


def anchors(page):
    parser = Anchors()
    parser.feed(page)
    return parser.links


# ---------------------------------------------------------------- United States: Federal Register

def us_federal_register(reader, day):
    fields = ["document_number", "title", "type", "abstract", "html_url", "pdf_url", "agencies"]
    query = [("per_page", "1000"), ("order", "oldest"), ("conditions[publication_date][is]", day)]
    query += [("fields[]", name) for name in fields]
    url = "https://www.federalregister.gov/api/v1/documents.json?" + urllib.parse.urlencode(query)
    found = []
    while url:
        status, body = reader.get(url)
        if status != 200:
            raise IOError("the service answered with status %d" % status)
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
    if status != 200:
        raise IOError("the service answered with status %d" % status)
    found = []
    _boe_items(json.loads(body), {}, found)
    return [record(
        source="es_boe", government="Spain", region=EUROPE, gazette="Boletín Oficial del Estado", issue_date=day,
        issue=context.get("diario"), section=context.get("seccion"), issuing_body=context.get("departamento"),
        type=context.get("epigrafe"), native_id=item.get("identificador"), title=item.get("titulo"),
        official_link=_text(item.get("url_html")), document_link=_text(item.get("url_pdf")))
        for context, item in found]


# ---------------------------------------------------------------- Poland: Dziennik Ustaw and Monitor Polski

def pl_journals(reader, day):
    journals = (("DU", "Dziennik Ustaw", "https://dziennikustaw.gov.pl/"),
                ("MP", "Monitor Polski", "https://monitorpolski.gov.pl/"))
    found = []
    for publisher, gazette, site in journals:
        status, body = reader.get("https://api.sejm.gov.pl/eli/acts/%s/%s" % (publisher, day[:4]))
        if status != 200:
            raise IOError("the service answered with status %d" % status)
        for item in json.loads(body).get("items") or []:
            if item.get("promulgation") != day:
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
        if status != 200:
            raise IOError("the service answered with status %d" % status)
        root = ET.fromstring(body)
        for entry in root.iter(ATOM + "entry"):
            links = entry.findall(ATOM + "link")
            link = next((l.get("href") for l in links if l.get("rel") in (None, "alternate")), "") or \
                next((l.get("href") for l in links if l.get("href")), "")
            kind = next((child.get("Value") for child in entry.iter() if child.tag.endswith("DocumentMainType")), "")
            found.append(record(
                source="uk_legislation", government="United Kingdom", region=EUROPE, gazette="legislation.gov.uk, new legislation",
                issue_date=day, type=kind, native_id=entry.findtext(ATOM + "id"), title=entry.findtext(ATOM + "title"),
                summary=entry.findtext(ATOM + "summary"), official_link=link))
        url = next((l.get("href") for l in root.findall(ATOM + "link") if l.get("rel") == "next"), None)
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
        if status != 200:
            raise IOError("the service answered with status %d" % status)
        folder = index.rsplit("/", 1)[0] + "/"
        seen = set()
        for href, text, heading in anchors(decode(body)):
            link = urllib.parse.urljoin(index, href)
            name = link[len(folder):] if link.startswith(folder) else ""
            if not name or name.startswith("index-") or not text or link in seen:
                continue
            seen.add(link)
            found.append(record(
                source="ca_gazette", government="Canada", region=CANADA_MEXICO, gazette=gazette, issue_date=day,
                section=heading, native_id=name, title=text, official_link=link))
    return found


# ---------------------------------------------------------------- Mexico: Diario Oficial de la Federación

def mx_dof(reader, day):
    year, month, date = day.split("-")
    found, seen = [], set()
    for page in ("index_111.php", "index.php"):
        index = "https://www.dof.gob.mx/%s?year=%s&month=%s&day=%s" % (page, year, month, date)
        status, body = reader.get(index)
        if status != 200:
            continue
        for href, text, heading in anchors(decode(body)):
            if "nota_detalle.php" not in href or not text:
                continue
            link = urllib.parse.urljoin(index, href)
            code = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query).get("codigo", [""])[0]
            if not code or code in seen:
                continue
            seen.add(code)
            found.append(record(
                source="mx_dof", government="Mexico", region=CANADA_MEXICO, gazette="Diario Oficial de la Federación",
                issue_date=day, issuing_body=heading, native_id=code, title=text, official_link=link))
        if found:
            break
    return found


# ---------------------------------------------------------------- Brazil: Diário Oficial da União, section 1

def br_dou_items(page):
    match = re.search(r'<script[^>]*id="params"[^>]*>(.*?)</script>', page, re.DOTALL)
    if not match:
        raise IOError("the page did not hold the list of acts")
    return json.loads(match.group(1)).get("jsonArray") or []


def br_dou(reader, day):
    year, month, date = day.split("-")
    url = "https://www.in.gov.br/leiturajornal?data=%s-%s-%s&secao=do1" % (date, month, year)
    status, body = reader.get(url)
    if status != 200:
        raise IOError("the service answered with status %d" % status)
    return [record(
        source="br_dou", government="Brazil", region=SOUTH_AMERICA, gazette="Diário Oficial da União, Seção 1",
        issue_date=day, issue=item.get("editionNumber"), section=item.get("pubName"),
        issuing_body=item.get("hierarchyStr"), type=item.get("artType"), native_id=item.get("urlTitle"),
        title=item.get("title"), summary=item.get("content"),
        official_link="https://www.in.gov.br/web/dou/-/%s" % item.get("urlTitle"))
        for item in br_dou_items(decode(body))]


# ---------------------------------------------------------------- European Union: Official Journal

EU_QUERY = """PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?celex ?title WHERE {
  ?work cdm:resource_legal_published_in_official-journal ?journal .
  ?journal cdm:publication_general_date_publication "%s"^^xsd:date .
  ?work cdm:resource_legal_id_celex ?celex .
  ?expression cdm:expression_belongs_to_work ?work ;
              cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/ENG> ;
              cdm:expression_title ?title .
} ORDER BY ?celex LIMIT 3000"""


def eu_official_journal(reader, day):
    query = urllib.parse.urlencode({"query": EU_QUERY % day, "format": "application/sparql-results+json"})
    status, body = reader.get("https://publications.europa.eu/webapi/rdf/sparql?" + query)
    if status != 200:
        raise IOError("the service answered with status %d" % status)
    found, seen = [], set()
    for row in json.loads(body).get("results", {}).get("bindings", []):
        celex = row.get("celex", {}).get("value", "")
        if not celex or celex in seen:
            continue
        seen.add(celex)
        found.append(record(
            source="eu_official_journal", government="European Union", region=EUROPE,
            gazette="Official Journal of the European Union", issue_date=day, native_id=celex,
            title=row.get("title", {}).get("value", ""),
            official_link="https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:" + urllib.parse.quote(celex)))
    return found


# The order here is the order of the output.
SOURCES = {
    "us_federal_register": (us_federal_register, "United States federal government", "Federal Register"),
    "ca_gazette": (ca_gazette, "Canada", "Canada Gazette, Parts I, II and III"),
    "mx_dof": (mx_dof, "Mexico", "Diario Oficial de la Federación"),
    "br_dou": (br_dou, "Brazil", "Diário Oficial da União, Seção 1"),
    "eu_official_journal": (eu_official_journal, "European Union", "Official Journal of the European Union"),
    "es_boe": (es_boe, "Spain", "Boletín Oficial del Estado"),
    "pl_journals": (pl_journals, "Poland", "Dziennik Ustaw and Monitor Polski"),
    "uk_legislation": (uk_legislation, "United Kingdom", "legislation.gov.uk, new legislation"),
}
