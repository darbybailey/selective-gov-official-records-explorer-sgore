"""A one-time look at how far back each official service goes, and at a few services that are not read yet."""
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore import sources  # noqa: E402
from sgore.core import Reader, Refused, decode  # noqa: E402

READER = Reader(delay=1.0, timeout=45, retries=0)


def get(label, url, headers=None):
    try:
        status, body = READER.get(url, headers)
    except Refused as refusal:
        print("== %s | REFUSED %s" % (label, refusal))
        return None
    except Exception as error:
        print("== %s | FAILED %s" % (label, str(error)[:160]))
        return None
    print("== %s | status %s, %d bytes" % (label, status, len(body)))
    return body if status == 200 else None


def count(name, day):
    try:
        found = sources.SOURCES[name][0](READER, day)
        print("DEPTH | %s | %s | %d items | %s" % (name, day, len(found), (found[0]["title"][:70] if found else "")))
    except Refused as refusal:
        print("DEPTH | %s | %s | refused | %s" % (name, day, refusal))
    except Exception as error:
        print("DEPTH | %s | %s | failed | %s" % (name, day, str(error)[:200]))


def links(body, pattern, limit):
    found = [(h, t, s) for h, t, s in sources.anchors(decode(body)) if re.search(pattern, h) and t]
    print("   %d links match %s" % (len(found), pattern))
    for href, text, heading in found[:limit]:
        print("   %s | %s | %s" % (href[:95], text[:90], heading[:50]))


def main():
    depth = {
        "us_federal_register": ("2021-01-04", "2005-01-03", "1994-01-03"),
        "ca_gazette": ("2021-01-02", "2012-01-07", "2005-01-01", "1998-01-03"),
        "mx_dof": ("2021-01-04", "2005-01-03", "1990-01-02", "1950-01-02"),
        "ar_boletin": ("2021-01-04", "2012-01-03", "2000-01-03", "1990-01-02"),
        "eu_official_journal": ("2024-01-10", "2023-10-02", "2023-09-25", "2021-01-04"),
        "es_boe": ("2021-01-04", "2000-01-04", "1975-01-03", "1961-01-03"),
        "ch_fedlex": ("2021-01-05", "2000-01-11", "1970-01-06"),
        "lu_legilux": ("2021-01-05", "2000-01-11", "1970-01-06"),
        "pl_journals": ("2021-01-04", "1990-01-08", "1950-01-10"),
        "uk_legislation": ("2021-01-04", "2010-01-04", "2000-01-04"),
        "au_legislation": ("2021-01-04", "2006-01-03", "1995-01-03"),
    }
    for name, days in depth.items():
        for day in days:
            count(name, day)

    cdm = "PREFIX cdm: <http://publications.europa.eu/ontology/cdm#> PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> "
    for day in ("2022-11-21", "2023-09-25", "2010-03-10"):
        query = cdm + """SELECT DISTINCT ?celex ?journal ?title WHERE {
          ?work cdm:resource_legal_published_in_official-journal ?journal .
          ?journal cdm:publication_general_date_publication "%s"^^xsd:date .
          OPTIONAL { ?work cdm:resource_legal_id_celex ?celex }
          OPTIONAL { ?expression cdm:expression_belongs_to_work ?work ;
                     cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/ENG> ;
                     cdm:expression_title ?title }
        } LIMIT 10000""" % day
        try:
            rows = sources.sparql(READER, "https://publications.europa.eu/webapi/rdf/sparql", query, ("celex", "journal", "title"))
            print("EU-OLD | %s | %d rows, %d acts, journals %s | %s" % (day, len(rows), len({r["celex"] for r in rows}),
                  sorted({r["journal"].rsplit("/", 1)[-1][:28] for r in rows})[:4], rows[0]["title"][:80] if rows else ""))
        except Exception as error:
            print("EU-OLD | %s | failed | %s" % (day, str(error)[:200]))

    base = "https://www.thegazette.co.uk/all-notices/notice/data.json?results-page-size=100&start-publish-date=%s&end-publish-date=%s"
    tries = {"no filter, one day": base % ("2026-11-20", "2026-11-20"),
             "categorycode G105000000, one month": base % ("2026-11-01", "2026-11-21") + "&categorycode=G105000000",
             "categorycode-all, state group": base % ("2026-11-20", "2026-11-20") + "&categorycode=G105000000&categorycode=G106000000&categorycode=G107000000&categorycode=G108000000&categorycode=G109000000&categorycode=G110000000&categorycode=G111000000&categorycode=G112000000&categorycode=G113000000&categorycode=G114000000&categorycode=G115000000&categorycode=G116000000",
             "noticetypes 1501": base % ("2026-11-20", "2026-11-20") + "&noticetypes=1501",
             "one day in 2021": base % ("2021-01-05", "2021-01-05"),
             "one day in 1995": base % ("1995-01-10", "1995-01-10")}
    for label, url in tries.items():
        body = get("gazette " + label, url)
        if body:
            data = json.loads(body)
            codes = {}
            for entry in sources._list(data.get("entry")):
                codes[str(entry.get("f:notice-code"))[:2]] = codes.get(str(entry.get("f:notice-code"))[:2], 0) + 1
            print("   total %s, first two digits of the codes on this page: %s" % (data.get("f:total"), sorted(codes.items())))

    body = get("dk retsinformation", "https://api.retsinformation.dk/v1/Documents?date=2026-11-20")
    if body:
        print("   " + " ".join(decode(body).split())[:700])
    body = get("ru publication", "http://publication.pravo.gov.ru/api/Documents?PeriodType=daily&Date=20.11.2026&PageSize=3&Index=1")
    if body:
        print("   " + " ".join(decode(body).split())[:500])
    body = get("fi finlex", "https://opendata.finlex.fi/finlex/avoindata/v1/akn/fi/act/statute/list?format=json&limit=3&startYear=2026&endYear=2026")
    if body:
        print("   " + " ".join(decode(body).split())[:500])
    body = get("ee riigi teataja search", "https://www.riigiteataja.ee/api/oigusakt_otsing/1/otsi?leht=1&limiit=3&avaldamineAlgus=2026-11-20&avaldamineLopp=2026-11-20")
    if body:
        print("   " + " ".join(decode(body).split())[:500])
    for label, url, pattern, limit in (
            ("jp kanpo", "https://www.kanpo.go.jp/", r"\d{8}", 14),
            ("tr resmi gazete day", "https://www.resmigazete.gov.tr/eskiler/2026/11/20261120.htm", r".", 12),
            ("hk gazette", "https://www.gld.gov.hk/egazette/english/gazette/toc.php", r".", 14),
            ("sg egazette", "https://www.egazette.gov.sg/", r"gazette|egazette|\.pdf", 12),
            ("tw gazette", "https://gazette.nat.gov.tw/egFront/index.do", r".", 14),
            ("hr narodne novine", "https://narodne-novine.nn.hr/", r"clanci|search|sluzbeni", 10),
            ("cn state council", "https://www.gov.cn/zhengce/zuixin/", r".", 14),
            ("nz gazette", "https://gazette.govt.nz/", r"notice", 10),
            ("ie statutory instruments", "https://www.irishstatutebook.ie/eli/2026/si/", r"/si/\d+", 6),
            ("za gazettes", "https://www.gov.za/documents/government-gazettes", r".", 10)):
        body = get(label, url)
        if body:
            links(body, pattern, limit)


if __name__ == "__main__":
    main()
