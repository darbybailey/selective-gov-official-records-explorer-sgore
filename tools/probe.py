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
    for edition in ("MAT", "VES", "EXT"):
        body = get("mx dof index, edition " + edition, "https://dof.gob.mx/index_111.php?year=2026&month=11&day=20&edicion=" + edition)
        if body:
            links(body, r"nota_detalle\.php", 3)
    body = get("mx sidof notes", "https://sidofqa.segob.gob.mx/dof/sidof/notas/20-11-2026")
    if body:
        data = json.loads(body)
        for entry in (data.get("NotasMatutinas") or [])[:3]:
            print("   morning: %s" % json.dumps(entry, ensure_ascii=False)[:900])

    for name in ("JORF_20261120-004838.tar.gz", "JORF_20261120-222218.tar.gz"):
        archive = get("fr jorf file " + name, "https://echanges.dila.gouv.fr/OPENDATA/JORF/" + name)
        if not archive:
            continue
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as tar:
            members = [m for m in tar.getmembers() if m.isfile()]
            print("   %d files inside" % len(members))
            kinds = {}
            for m in members:
                key = re.sub(r"\d+", "#", "/".join(m.name.split("/")[:7]))
                kinds[key] = kinds.get(key, 0) + 1
            for key, count in sorted(kinds.items())[:20]:
                print("   %5d  %s" % (count, key))
            containers = [m for m in members if "JORFCONT" in m.name.rsplit("/", 1)[-1]]
            for m in containers[:6]:
                text = decode(tar.extractfile(m).read())
                print("   CONTAINER %s (%d chars) dates %s" % (m.name, len(text), re.findall(r"<DATE_PUBLI>([^<]+)", text)))
            for m in containers[:1]:
                text = " ".join(decode(tar.extractfile(m).read()).split())
                print("   HEAD: " + text[:1500])
                at = text.find("<LIEN_TXT")
                print("   AROUND FIRST LINK: " + text[max(0, at - 900):at + 900])
            for m in [m for m in members if "JORFTEXT" in m.name.rsplit("/", 1)[-1]][:1]:
                print("   TEXT FILE %s: %s" % (m.name, " ".join(decode(tar.extractfile(m).read()).split())[:1300]))

    start = urllib.parse.quote("asMadeRegisteredAt ge 2026-11-20T00:00:00 and asMadeRegisteredAt lt 2026-11-21T00:00:00")
    body = get("au titles registered that day", "https://api.prod.legislation.gov.au/v1/titles?$count=true&$top=3&$select=id,name,collection,asMadeRegisteredAt,makingDate&$orderby=asMadeRegisteredAt&$filter=" + start)
    if body:
        print("   " + decode(body)[:1500])

    body = get("ca gazette part 1 index", "https://gazette.gc.ca/rp-pr/p1/2026/2026-11-21/html/index-eng.html")
    if body:
        page = decode(body)
        at = page.find("commis-eng.html#cs1")
        print("   RAW: " + " ".join(page[max(0, at - 700):at + 1900].split()))
        at = page.find("commis-eng.html#cs3")
        print("   RAW 2: " + " ".join(page[max(0, at - 500):at + 500].split()))
        print("   charset marks: %s, bad bytes: %d" % (re.findall(r"charset=[^\"'> ]+", page[:3000]), body.decode("utf-8", "replace").count(chr(0xFFFD))))

    body = get("uk the gazette, 100 a page", "https://www.thegazette.co.uk/all-notices/notice/data.json?start-publish-date=%s&end-publish-date=%s&results-page-size=100" % (DAY, DAY))
    if body:
        data = json.loads(body)
        print("   total %s, page size %s, entries %d" % (data.get("f:total"), data.get("f:page-size"), len(data.get("entry") or [])))
        print("   feed links: %s" % [(l.get("@rel"), l.get("@href")) for l in data.get("link") or []])
        codes = {}
        for entry in data.get("entry") or []:
            key = "%s %s" % (entry.get("f:notice-code"), (entry.get("category") or {}).get("@term") if isinstance(entry.get("category"), dict) else entry.get("category"))
            codes[key] = codes.get(key, 0) + 1
        print("   codes on this page: %s" % sorted(codes.items()))
        for entry in data.get("entry") or []:
            if str(entry.get("f:notice-code", ""))[:2] in ("11", "12", "14", "15", "16", "18", "21", "23"):
                print("   a public notice: %s" % json.dumps({k: v for k, v in entry.items() if k != "link"}, ensure_ascii=False)[:900])
                break

    jolux = "PREFIX jolux: <http://data.legilux.public.lu/resource/ontology/jolux#> PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> "
    for name, endpoint in (("ch fedlex", "https://fedlex.data.admin.ch/sparqlendpoint"), ("lu legilux", "https://data.legilux.public.lu/sparqlendpoint")):
        body = get(name + " acts published that day", endpoint + "?" + urllib.parse.urlencode({"format": "application/sparql-results+json", "query": jolux + """
            SELECT DISTINCT ?act ?lang ?title WHERE {
              ?act jolux:publicationDate "%s"^^xsd:date ; a jolux:Act .
              OPTIONAL { ?act jolux:isRealizedBy ?e . ?e jolux:title ?title ; jolux:language ?lang }
            } ORDER BY ?act LIMIT 5000""" % DAY}))
        if body:
            rows = json.loads(body)["results"]["bindings"]
            acts = sorted({r["act"]["value"] for r in rows})
            print("   %d rows, %d acts, languages %s" % (len(rows), len(acts), sorted({r.get("lang", {}).get("value", "")[-3:] for r in rows})))
            print("   kinds: %s" % sorted({re.sub(r"\d+", "#", a) for a in acts}))

    for label, url in (
            ("jp kanpo", "https://www.kanpo.go.jp/"),
            ("tr resmi gazete", "https://www.resmigazete.gov.tr/eskiler/2026/11/20261120.htm"),
            ("pe el peruano", "https://diariooficial.elperuano.pe/Normas"),
            ("sg egazette", "https://www.egazette.gov.sg/"),
            ("hk gazette", "https://www.gld.gov.hk/egazette/english/gazette/toc.php"),
            ("tw gazette", "https://gazette.nat.gov.tw/egFront/index.do"),
            ("cn mofcom", "https://www.mofcom.gov.cn/zwgk/zcfb/index.html"),
            ("cn state council policy", "https://www.gov.cn/zhengce/zuixin/"),
            ("uy impo", "https://www.impo.com.uy/diariooficial/2026/11/20"),
            ("hr narodne novine", "https://narodne-novine.nn.hr/"),
            ("cz e-sbirka", "https://www.e-sbirka.cz/"),
            ("ie irish statute book", "https://www.irishstatutebook.ie/eli/2026/si/"),
            ("za gov gazettes", "https://www.gov.za/documents/government-gazettes"),
            ("nz legislation", "https://www.legislation.govt.nz/"),
            ("il reshumot", "https://www.gov.il/he/departments/official_gazette"),
            ("ke kenya law gazette", "https://new.kenyalaw.org/gazettes/2026")):
        body = get(label, url)
        if body:
            links(body, r".", 7)

    print("\n== why some robots.txt files could not be read")
    for site in ("https://www.dof.gob.mx", "https://www.recht.bund.de", "https://egazette.gov.in", "https://gwanbo.go.kr"):
        try:
            status, body = READER._open(site + "/robots.txt")
            print("   %s: status %s, %d bytes" % (site, status, len(body)))
        except Exception as error:
            print("   %s: %s: %s" % (site, type(error).__name__, str(error)[:160]))


if __name__ == "__main__":
    main()
