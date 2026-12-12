"""Asks one source for a range of dates in one question and compares the answer with what the collection holds.

A source that can be asked for a whole range (RANGES in sgore/sources.py) must give the same records for each
date as the reader that asks date by date. This tool checks that for dates that are already collected.
It reads the official service with the same careful reader as the collector, and it writes nothing.

    python tools/compare.py requests/compare.txt

Each line of the file names a source, a first date and a last date:

    ru_pravo 2026-11-01 2026-11-30

Lines that start with # are notes.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore.collect import days_between, open_month  # noqa: E402
from sgore.core import Reader  # noqa: E402
from sgore.sources import RANGES  # noqa: E402


def compare(reader, name, first, last, out="data"):
    try:
        by_day = RANGES[name][0](reader, first, last)
    except Exception as error:
        print("COMPARE %s %s to %s: the range did not work (%s: %s)" % (name, first, last, type(error).__name__, str(error)[:300]))
        return
    same = different = 0
    for day in days_between(first, last):
        box = open_month(out, name, day[:7])
        if not box.status(day):
            continue  # this date is not collected yet, so there is nothing to compare with
        held = {rec["record_sha256"]: rec for rec in box.records(day)}
        given = {rec["record_sha256"]: rec for rec in by_day.get(day, [])}
        if set(held) == set(given):
            same += 1
            continue
        different += 1
        print("COMPARE %s %s: the collection holds %d records and the range gave %d" % (name, day, len(held), len(given)))
        for label, only in (("only in the collection", set(held) - set(given)), ("only in the range", set(given) - set(held))):
            for key in sorted(only)[:3]:
                rec = held.get(key) or given.get(key)
                print("COMPARE     %s: %s | %s" % (label, rec.get("native_id"), rec.get("title", "")[:110]))
    print("COMPARE %s %s to %s: %d dates are the same and %d differ; the range gave %d records in %d requests" % (
        name, first, last, same, different, sum(len(found) for found in by_day.values()), len(reader.log)))
    reader.log = []


def main(path):
    reader = Reader()
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            parts = line.split("#")[0].split()
            if len(parts) == 3 and parts[0] in RANGES:
                compare(reader, *parts)
            elif parts:
                print("COMPARE cannot read the line: %s" % line.strip())


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "requests/compare.txt")
