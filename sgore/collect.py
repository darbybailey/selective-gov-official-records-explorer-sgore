"""Collect the index of each official gazette for the dates given.

    python -m sgore.collect --dates 2026-11-20,2026-11-21
    python -m sgore.collect --from 2026-11-16 --to 2026-11-21 --sources es_boe,pl_journals

For each date this writes, under the output folder:
    <date>/<source>.jsonl   one record per line, each with the SHA-256 hash of its content
    <date>/selected.jsonl   the records that carry at least one mark
    <date>/manifest.json    what was asked of each source, what came back, and the hash of every answer
    summary.csv             one line per date and source, rebuilt from all manifests
"""
import argparse
import csv
import json
import os
import re
import sys
from datetime import date, timedelta

from .core import VERSION, Reader, Refused, now, sha256
from .select import marks
from .sources import SOURCES

DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_days(text):
    days = []
    for part in re.split(r"[,\s]+", text or ""):
        if not part:
            continue
        if not DAY.match(part):
            raise SystemExit("not a date in the form YYYY-MM-DD: %r" % part)
        date.fromisoformat(part)
        days.append(part)
    return days


def days_between(first, last):
    start, end = date.fromisoformat(first), date.fromisoformat(last)
    if end < start:
        raise SystemExit("the last date is before the first date")
    return [(start + timedelta(days=n)).isoformat() for n in range((end - start).days + 1)]


def as_lines(records):
    return "".join(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n" for rec in records).encode("utf-8")


def read_lines(path):
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def collect_source(name, day, folder, earlier, reader):
    """Collect one source for one date and return its entry for the manifest."""
    reader_for_source, government, gazette = SOURCES[name]
    first_request = len(reader.log)
    entry = {"government": government, "gazette": gazette, "collected_at": now(), "collector_version": VERSION}
    records = None
    try:
        records = reader_for_source(reader, day)
    except Refused as refusal:
        entry.update(status="refused", note=str(refusal))
    except Exception as error:  # one source that fails must not stop the others
        entry.update(status="failed", note="%s: %s" % (type(error).__name__, error))
    entry["requests"] = reader.log[first_request:]
    path = os.path.join(folder, name + ".jsonl")
    if records:
        for rec in records:
            rec["marks"] = marks(rec)
        content = as_lines(records)
        if earlier and earlier.get("status") == "collected" and earlier.get("file_sha256") == sha256(content) and os.path.exists(path):
            return earlier  # the issue reads the same as in the earlier collection, so nothing is rewritten
        with open(path, "wb") as handle:
            handle.write(content)
        entry.update(status="collected", items=len(records), marked=sum(1 for rec in records if rec["marks"]),
                     file=name + ".jsonl", file_sha256=sha256(content))
        return entry
    if records is not None:
        entry.update(status="no items found", items=0, marked=0)
    if earlier and earlier.get("status") == "collected":
        # Keep what an earlier collection found, and write down that this attempt did not find it again.
        earlier["last_attempt"] = {key: entry[key] for key in ("status", "note", "collected_at", "requests") if key in entry}
        return earlier
    if earlier and (earlier.get("status"), earlier.get("note")) == (entry["status"], entry.get("note")):
        return earlier  # the same outcome as before, so the earlier entry stands
    return entry


def collect_day(day, names, out, reader):
    folder = os.path.join(out, day)
    os.makedirs(folder, exist_ok=True)
    manifest_path = os.path.join(folder, "manifest.json")
    manifest = {"date": day, "sources": {}}
    if os.path.exists(manifest_path):
        with open(manifest_path, encoding="utf-8") as handle:
            manifest = json.load(handle)
    for name in names:
        shown = manifest["sources"][name] = collect_source(name, day, folder, manifest["sources"].get(name), reader)
        print("%s  %-22s %-16s %5s items  %s" % (day, name, shown["status"], shown.get("items", "-"), shown.get("note", "")))
    selected = []
    for name in SOURCES:
        path = os.path.join(folder, name + ".jsonl")
        if os.path.exists(path):
            selected += [rec for rec in read_lines(path) if rec.get("marks")]
    with open(os.path.join(folder, "selected.jsonl"), "wb") as handle:
        handle.write(as_lines(selected))
    manifest["selected"] = len(selected)
    with open(manifest_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=1, sort_keys=True)
        handle.write("\n")


def write_summary(out):
    rows = []
    for day in sorted(os.listdir(out)):
        path = os.path.join(out, day, "manifest.json")
        if not DAY.match(day) or not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as handle:
            manifest = json.load(handle)
        for name in SOURCES:
            entry = manifest["sources"].get(name)
            if entry:
                rows.append([day, name, entry["government"], entry["gazette"], entry["status"], entry.get("items", ""),
                             entry.get("marked", ""), entry.get("note", "")])
    with open(os.path.join(out, "summary.csv"), "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["date", "source", "government", "gazette", "status", "items", "marked", "note"])
        writer.writerows(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Collect the index of each official gazette for the dates given.")
    parser.add_argument("--dates", default="", help="dates as YYYY-MM-DD, separated by commas")
    parser.add_argument("--from", dest="first", help="first date of a range, YYYY-MM-DD")
    parser.add_argument("--to", dest="last", help="last date of a range, YYYY-MM-DD")
    parser.add_argument("--sources", default="", help="source names separated by commas; blank means all")
    parser.add_argument("--out", default="data", help="output folder (default: data)")
    parser.add_argument("--delay", type=float, default=1.5, help="seconds to wait between requests to one site")
    args = parser.parse_args(argv)

    days = parse_days(args.dates)
    if args.first or args.last:
        if not (args.first and args.last):
            raise SystemExit("give both --from and --to")
        days += days_between(parse_days(args.first)[0], parse_days(args.last)[0])
    days = sorted(set(days))
    if not days:
        raise SystemExit("no dates given; use --dates or --from and --to")
    names = [name for name in re.split(r"[,\s]+", args.sources) if name] or list(SOURCES)
    unknown = [name for name in names if name not in SOURCES]
    if unknown:
        raise SystemExit("unknown sources: %s. Known sources: %s" % (", ".join(unknown), ", ".join(SOURCES)))

    os.makedirs(args.out, exist_ok=True)
    reader = Reader(delay=args.delay)
    for day in days:
        collect_day(day, names, args.out, reader)
    write_summary(args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
