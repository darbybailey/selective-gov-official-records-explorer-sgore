"""Asks official services a few small questions and prints what comes back.

This is a tool for whoever adds or repairs a source. It uses the same careful reader as the
collector, so it honors robots.txt, and it writes nothing to the data folder.

    python tools/probe.py
"""
import io
import json
import os
import re
import sys
import tarfile
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore.core import Reader, Refused, decode  # noqa: E402
from sgore.sources import anchors  # noqa: E402

DAY = "2026-11-20"
READER = Reader(delay=1.0, timeout=45, retries=0)


def get(label, url, headers=None):
    try:
        status, body = READER.get(url, headers)
    except Refused as refusal:
        print("\n== %s\n   REFUSED %s" % (label, refusal))
        return None
    except Exception as error:
        print("\n== %s\n   FAILED %s" % (label, str(error)[:200]))
        return None
    print("\n== %s\n   status %s, %d bytes" % (label, status, len(body)))
    return body


def lines(body, limit):
    text = decode(body).splitlines()
    print("   %d lines" % len(text))
    for line in text[:limit]:
        print("   " + line[:400])


def links(body, pattern, limit, around=None):
    page = decode(body)
    found = [(h, t, s) for h, t, s in anchors(page) if re.search(pattern, h)]
    print("   %d links match %s" % (len(found), pattern))
    for href, text, heading in found[:limit]:
        print("   %s | %s | %s" % (href[:90], text[:110], heading[:70]))
    if around:
        at = page.find(around)
        if at >= 0:
            print("   RAW: " + " ".join(page[max(0, at - 1300):at + 700].split()))


def sparql(label, endpoint, query):
    body = get(label, endpoint + "?" + urllib.parse.urlencode({"query": query, "format": "text/csv"}))
    if body is not None:
        lines(body, 45)


def main():
    cdm = ("PREFIX cdm: <http://publications.europa.eu/ontology/cdm#> PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> ")
    sparql("eu acts published that day", "https://publications.europa.eu/webapi/rdf/sparql", cdm + """
        SELECT DISTINCT ?celex ?eli ?collection ?title ?worktitle WHERE {
          ?work cdm:official-journal-act_date_publication "%s"^^xsd:date .
          OPTIONAL { ?work cdm:resource_legal_id_celex ?celex }
          OPTIONAL { ?work cdm:resource_legal_eli ?eli }
          OPTIONAL { ?work cdm:official-journal-act_part_of_collection_document ?collection }
          OPTIONAL { ?expression cdm:expression_belongs_to_work ?work ;
                     cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/ENG> ;
                     cdm:expression_title ?title }
          OPTIONAL { ?work cdm:work_title ?worktitle }
        } ORDER BY ?celex LIMIT 400""" % DAY)

    jolux = "PREFIX jolux: <http://data.legilux.public.lu/resource/ontology/jolux#> PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> "
    for name, endpoint in (("ch fedlex", "https://fedlex.data.admin.ch/sparqlendpoint"),
                           ("lu legilux", "https://data.legilux.public.lu/sparqlendpoint")):
        sparql(name + " properties that carry the date", endpoint,
               'PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> SELECT ?p (COUNT(?s) AS ?n) WHERE { ?s ?p "%s"^^xsd:date } GROUP BY ?p ORDER BY DESC(?n) LIMIT 25' % DAY)
        sparql(name + " things published that day", endpoint, jolux + """
            SELECT DISTINCT ?s ?type ?lang ?title WHERE {
              ?s jolux:publicationDate "%s"^^xsd:date .
              OPTIONAL { ?s a ?type }
              OPTIONAL { ?s jolux:isRealizedBy ?e . ?e jolux:title ?title ; jolux:language ?lang }
            } LIMIT 40""" % DAY)

    body = get("mx dof index", "https://dof.gob.mx/index_111.php?year=2026&month=11&day=20")
    if body:
        links(body, r"nota_detalle\.php", 14, around="nota_detalle.php")
    body = get("mx sidof notes", "https://sidofqa.segob.gob.mx/dof/sidof/notas/20-11-2026")
    if body:
        data = json.loads(body)
        print("   keys: %s" % {k: (len(v) if isinstance(v, list) else v) for k, v in data.items()})
        for key, value in data.items():
            if isinstance(value, list) and value and isinstance(value[0], dict) and "codNota" in value[0]:
                print("   first of %s: %s" % (key, json.dumps(value[0], ensure_ascii=False)[:1500]))
                break

    body = get("uk the gazette", "https://www.thegazette.co.uk/all-notices/notice/data.json?start-publish-date=%s&end-publish-date=%s&results-page-size=3" % (DAY, DAY))
    if body:
        data = json.loads(body)
        print("   keys: %s" % {k: (len(v) if isinstance(v, list) else str(v)[:120]) for k, v in data.items()})
        print("   first entry: %s" % json.dumps((data.get("entry") or [{}])[0], ensure_ascii=False)[:2600])

    body = get("au titles", "https://api.prod.legislation.gov.au/v1/titles?$top=1&$orderby=makingDate%20desc")
    if body:
        print("   " + decode(body)[:1700])
    body = get("au metadata", "https://api.prod.legislation.gov.au/v1/$metadata")
    if body:
        text = decode(body)
        for name in re.findall(r'<EntitySet Name="([^"]+)"', text):
            print("   entity set: " + name)
        for kind in ("Version", "Title", "Registration"):
            match = re.search(r'<EntityType Name="%s">(.*?)</EntityType>' % kind, text, re.DOTALL)
            if match:
                print("   %s: %s" % (kind, ", ".join(re.findall(r'<Property Name="([^"]+)" Type="([^"]+)"', match.group(1))[i][0] + ":" + re.findall(r'<Property Name="([^"]+)" Type="([^"]+)"', match.group(1))[i][1].replace("Edm.", "") for i in range(len(re.findall(r'<Property Name="([^"]+)" Type="([^"]+)"', match.group(1)))))))
    body = get("au versions by start date", "https://api.prod.legislation.gov.au/v1/versions?$top=2&$filter=" + urllib.parse.quote("registeredAt ge %sT00:00:00Z and registeredAt lt 2026-11-21T00:00:00Z" % DAY))
    if body:
        print("   " + decode(body)[:1500])

    body = get("ar boletin oficial", "https://www.boletinoficial.gob.ar/seccion/primera/20261120")
    if body:
        links(body, r"detalleAviso", 10, around="detalleAviso")

    body = get("at ris", "https://data.bka.gv.at/ris/api/v2.6/Bundesrecht?Applikation=BgblAuth&Kundmachung.Von=%s&Kundmachung.Bis=%s" % (DAY, DAY))
    if body:
        print("   " + decode(body)[:1800])

    body = get("fr jorf folder", "https://echanges.dila.gouv.fr/OPENDATA/JORF/")
    if body:
        names = re.findall(r'href="(JORF_2026(?:1119|1120|1121|1122)[^"]+)"', decode(body))
        print("   files: %s" % names)
        for name in [n for n in names if "20261120" in n][:1]:
            archive = get("fr jorf file " + name, "https://echanges.dila.gouv.fr/OPENDATA/JORF/" + name)
            if archive:
                with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
                    members = [m for m in tar.getmembers() if m.isfile()]
                    print("   %d files inside" % len(members))
                    kinds = {}
                    for m in members:
                        key = re.sub(r"\d+", "#", "/".join(m.name.split("/")[:6]))
                        kinds[key] = kinds.get(key, 0) + 1
                    for key, count in sorted(kinds.items())[:25]:
                        print("   %5d  %s" % (count, key))
                    for m in [m for m in members if "/conteneur/" in m.name or "CONT" in m.name.rsplit("/", 1)[-1]][:2]:
                        print("   CONTAINER %s: %s" % (m.name, " ".join(decode(tar.extractfile(m).read()).split())[:3000]))

    body = get("ca gazette part 1 index", "https://gazette.gc.ca/rp-pr/p1/2026/2026-11-21/html/index-eng.html")
    if body:
        page = decode(body)
        at = page.find("commis-eng.html#cs1")
        print("   RAW: " + " ".join(page[max(0, at - 900):at + 2600].split()))

    for label, url, pattern in (
            ("jp kanpo", "https://www.kanpo.go.jp/", r"."),
            ("tr resmi gazete", "https://www.resmigazete.gov.tr/eskiler/2026/11/20261120.htm", r"."),
            ("pe el peruano", "https://diariooficial.elperuano.pe/Normas", r"."),
            ("sg egazette", "https://www.egazette.gov.sg/", r"."),
            ("hk gazette", "https://www.gld.gov.hk/egazette/english/gazette/toc.php", r"."),
            ("tw gazette", "https://gazette.nat.gov.tw/egFront/index.do", r"."),
            ("cn mofcom", "https://www.mofcom.gov.cn/zwgk/zcfb/index.html", r"."),
            ("cn state council policy", "https://www.gov.cn/zhengce/zuixin/", r"."),
            ("uy impo", "https://www.impo.com.uy/diariooficial/2026/11/20", r"."),
            ("hr narodne novine", "https://narodne-novine.nn.hr/", r"."),
            ("cz e-sbirka", "https://www.e-sbirka.cz/", r".")):
        body = get(label, url)
        if body:
            links(body, pattern, 9)

    print("\n== why some robots.txt files could not be read")
    for site in ("https://www.dof.gob.mx", "https://www.recht.bund.de", "https://egazette.gov.in", "https://gwanbo.go.kr"):
        try:
            status, body = READER._open(site + "/robots.txt")
            print("   %s: status %s, %d bytes" % (site, status, len(body)))
        except Exception as error:
            print("   %s: %s: %s" % (site, type(error).__name__, str(error)[:160]))


if __name__ == "__main__":
    main()
