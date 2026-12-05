"""A one-time look at range queries for Luxembourg and Switzerland, and at the filters of The Gazette."""
import json
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore import sources  # noqa: E402
from sgore.core import Reader  # noqa: E402

RANGE = """PREFIX jolux: <http://data.legilux.public.lu/resource/ontology/jolux#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT DISTINCT ?act ?date ?lang ?title WHERE {
  ?act jolux:publicationDate ?date ; a jolux:Act .
  FILTER(?date >= "%s"^^xsd:date && ?date <= "%s"^^xsd:date)
  OPTIONAL { ?act jolux:isRealizedBy ?e . ?e jolux:title ?title ; jolux:language ?lang }
} LIMIT 10000"""


def main():
    reader = Reader(delay=2.0, timeout=120, retries=0)
    for name, endpoint, first, last in (("lu", "https://data.legilux.public.lu/sparqlendpoint", "2025-01-01", "2025-06-30"),
                                        ("lu", "https://data.legilux.public.lu/sparqlendpoint", "1975-01-01", "1975-12-31"),
                                        ("ch", "https://fedlex.data.admin.ch/sparqlendpoint", "2025-03-01", "2025-03-31")):
        started = time.time()
        try:
            rows = sources.sparql(reader, endpoint, RANGE % (first, last), ("act", "date", "lang", "title"))
            days = sorted({row["date"][:10] for row in rows})
            print("RANGE | %s | %s to %s | %d rows, %d acts, %d dates (%s..%s), %.1f seconds | %s" % (
                name, first, last, len(rows), len({row["act"] for row in rows}), len(days), days[:1], days[-1:], time.time() - started,
                {row["lang"][-3:] for row in rows}))
        except Exception as error:
            print("RANGE | %s | %s to %s | failed after %.1f seconds | %s" % (name, first, last, time.time() - started, str(error)[:200]))

    base = "https://www.thegazette.co.uk/all-notices/notice/data.json?results-page-size=100&start-publish-date=2026-11-01&end-publish-date=2026-11-21"
    tries = [("no filter", "")]
    tries += [("categorycode G1%02d000000" % n, "&categorycode=G1%02d000000" % n) for n in range(1, 21)]
    tries += [("categorycode G2%02d000000" % n, "&categorycode=G2%02d000000" % n) for n in (1, 5, 6)]
    tries += [("categorycode G3%02d000000" % n, "&categorycode=G3%02d000000" % n) for n in (1, 5, 6, 7, 8)]
    tries += [("noticetypes twice", "&noticetypes=1501&noticetypes=1601"), ("noticetypes with a plus", "&noticetypes=1501+1601"),
              ("noticetypes with a comma", "&noticetypes=1501,1601"), ("noticetypes 1501 alone", "&noticetypes=1501"),
              ("noticetypes 1601 alone", "&noticetypes=1601")]
    for label, extra in tries:
        try:
            status, body = reader.get(base + extra)
            data = json.loads(body) if status == 200 else {}
            codes = {}
            for entry in sources._list(data.get("entry")):
                code = str(entry.get("f:notice-code"))
                codes[code] = codes.get(code, 0) + 1
            print("GAZETTE | %s | status %s, total %s, codes on the first page: %s" % (label, status, data.get("f:total"), sorted(codes.items())[:14]))
        except Exception as error:
            print("GAZETTE | %s | failed | %s" % (label, str(error)[:160]))


if __name__ == "__main__":
    main()
