"""A one-time test of the range readers for The Gazette and Luxembourg against what was collected date by date."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore import sources  # noqa: E402
from sgore.core import Reader  # noqa: E402
from sgore.store import Month  # noqa: E402


def compare(name, found, first, last):
    month = Month("data", name, first[:7])
    for day in sorted(set(found) | {d for d in month.days if first <= d <= last}):
        stored = {rec["native_id"] for rec in month.records(day)}
        ranged = {rec["native_id"] for rec in found.get(day, [])}
        if stored != ranged:
            print("COMPARE | %s | %s | stored %d, range %d, only stored %s, only range %s" % (
                name, day, len(stored), len(ranged), sorted(stored - ranged)[:3], sorted(ranged - stored)[:3]))
    print("COMPARE | %s | %s to %s | stored %d records, range %d records on %d dates" % (
        name, first, last, sum(len(month.records(d)) for d in month.days if first <= d <= last), sum(len(v) for v in found.values()), len(found)))


def main():
    reader = Reader(delay=2.0, timeout=120, retries=0)
    reader.waits.clear()
    for name, function, first, last in (("uk_gazette", sources.uk_gazette_range, "2026-11-01", "2026-11-30"),
                                        ("lu_legilux", sources.lu_legilux_range, "2026-11-01", "2026-11-30")):
        started = time.time()
        try:
            found = function(reader, first, last)
            print("RANGE | %s | %d requests, %.0f seconds" % (name, len(reader.log), time.time() - started))
            compare(name, found, first, last)
        except Exception as error:
            print("RANGE | %s | failed after %.0f seconds | %s: %s" % (name, time.time() - started, type(error).__name__, str(error)[:300]))
        reader.log = []


if __name__ == "__main__":
    main()
