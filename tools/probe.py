"""A one-time look at how long the Luxembourg and Switzerland query services take."""
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore import sources  # noqa: E402
from sgore.core import Reader  # noqa: E402


def main():
    reader = Reader(delay=1.0, timeout=45, retries=0)
    for name, endpoint in (("lu", "https://data.legilux.public.lu/sparqlendpoint"), ("ch", "https://fedlex.data.admin.ch/sparqlendpoint")):
        for day in ("2026-12-01", "2026-11-25", "2026-10-15", "2026-10-16", "2024-03-05"):
            for kind in ("text/csv", "application/sparql-results+json"):
                started = time.time()
                try:
                    status, body = reader.get(endpoint + "?" + urllib.parse.urlencode({"query": sources.JOLUX_QUERY % day, "format": kind}))
                    print("TIME | %s | %s | %s | status %s, %d bytes, %.1f seconds | %s" % (name, day, kind, status, len(body), time.time() - started,
                                                                                         " ".join(body[:110].decode("utf-8", "replace").split())))
                except Exception as error:
                    print("TIME | %s | %s | %s | failed after %.1f seconds | %s" % (name, day, kind, time.time() - started, str(error)[:150]))


if __name__ == "__main__":
    main()
