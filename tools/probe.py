"""A one-time test of the range readers for the European Union and Switzerland against what was collected date by date,
and a look at two official data sets that could add older years for Argentina and France."""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore import sources  # noqa: E402
from sgore.core import Reader, Refused, decode  # noqa: E402
from sgore.store import Month  # noqa: E402


def compare(name, found, first, last):
    month = Month("data", name, first[:7])
    differences = 0
    for day in sorted(set(found) | {d for d in month.days if first <= d <= last}):
        stored = {rec["native_id"] for rec in month.records(day)}
        ranged = {rec["native_id"] for rec in found.get(day, [])}
        if stored != ranged:
            differences += 1
            if differences <= 4:
                print("COMPARE | %s | %s | stored %d, range %d, only stored %s, only range %s" % (
                    name, day, len(stored), len(ranged), sorted(stored - ranged)[:3], sorted(ranged - stored)[:3]))
    print("COMPARE | %s | %s to %s | stored %d records, range %d records on %d dates, %d dates differ" % (
        name, first, last, sum(len(month.records(d)) for d in month.days if first <= d <= last), sum(len(v) for v in found.values()), len(found), differences))


def main():
    reader = Reader(delay=2.0, timeout=150, retries=0)
    for name, function, first, last in (("eu_official_journal", sources.eu_official_journal_range, "2025-03-01", "2025-03-31"),
                                        ("eu_official_journal", sources.eu_official_journal_range, "2005-03-01", "2005-03-31"),
                                        ("eu_official_journal", sources.eu_official_journal_range, "2003-10-01", "2003-10-31"),
                                        ("eu_official_journal", sources.eu_official_journal_range, "1975-06-01", "1975-06-30"),
                                        ("ch_fedlex", sources.ch_fedlex_range, "2025-03-01", "2025-03-31"),
                                        ("ch_fedlex", sources.ch_fedlex_range, "1960-03-01", "1960-03-31")):
        started = time.time()
        try:
            found = function(reader, first, last)
            print("RANGE | %s | %s | %d requests, %.0f seconds, %d records on %d dates" % (
                name, first[:7], len(reader.log), time.time() - started, sum(len(v) for v in found.values()), len(found)))
            if first >= "2004-05":
                compare(name, found, first, last)
        except Exception as error:
            print("RANGE | %s | %s | failed after %.0f seconds | %s: %s" % (name, first[:7], time.time() - started, type(error).__name__, str(error)[:260]))
        reader.log = []

    for label, url in (("ar infoleg data set", "https://datos.jus.gob.ar/api/3/action/package_show?id=base-de-datos-legislativos-infoleg"),
                       ("ar infoleg search", "https://datos.jus.gob.ar/api/3/action/package_search?q=infoleg&rows=5"),
                       ("fr jorf folder", "https://echanges.dila.gouv.fr/OPENDATA/JORF/")):
        try:
            status, body = reader.get(url)
        except Refused as refusal:
            print("LOOK | %s | refused | %s" % (label, refusal))
            continue
        except Exception as error:
            print("LOOK | %s | failed | %s" % (label, str(error)[:200]))
            continue
        text = decode(body)
        print("LOOK | %s | status %s, %d bytes" % (label, status, len(body)))
        if label.startswith("ar") and status == 200:
            try:
                data = json.loads(text).get("result") or {}
                packages = data.get("results") or [data]
                for package in packages[:5]:
                    print("LOOK |   data set %s | %s" % (package.get("name"), (package.get("title") or "")[:80]))
                    for resource in (package.get("resources") or [])[:12]:
                        print("LOOK |     %s | %s | %s | %s" % ((resource.get("name") or "")[:60], resource.get("format"), resource.get("size"), resource.get("url")))
            except ValueError:
                print("LOOK |   not JSON: " + " ".join(text.split())[:300])
        elif status == 200:
            for name, when, size in re.findall(r'href="((?!JORF_)[^"?/]+)"[^\n]*?(\d{2}-\w{3}-\d{4} \d{2}:\d{2})\s+([\d.]+[KMG]?)', text):
                print("LOOK |   %s | %s | %s" % (name, when, size))
            print("LOOK |   daily files: %d" % len(re.findall(r'href="JORF_\d{8}-\d+\.tar\.gz"', text)))


if __name__ == "__main__":
    main()
