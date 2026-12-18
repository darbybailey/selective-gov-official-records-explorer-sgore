"""Build the files that describe the whole collection, and check every hash.

    python -m sgore.index            write data/coverage.csv, data/STATUS.md and data/SHA256SUMS
    python -m sgore.index --check    also recompute every hash and compare it with the manifests

    data/coverage.csv   one line per source and month: how many dates were collected and how many records they hold
    data/STATUS.md      the same, added up per source, as a table that reads easily
    data/SHA256SUMS     the SHA-256 hash of every data file, in the form that the sha256sum tool checks:
                            sha256sum -c data/SHA256SUMS
"""
import argparse
import csv
import json
import os
import sys

from .core import FIELDS, sha256
from .store import months_on_disk, read_records

STATUSES = ("collected", "no items found", "not available", "refused", "failed", "postponed")


def load(out):
    """One dictionary per source and month, read from the manifests."""
    months = []
    for source, month, folder in months_on_disk(out):
        with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as handle:
            manifest = json.load(handle)
        days = manifest.get("days", {})
        collected = sorted(day for day, entry in days.items() if entry.get("status") == "collected")
        row = {"source": source, "government": manifest.get("government", ""), "gazette": manifest.get("gazette", ""), "month": month,
               "folder": folder, "days": days, "first_date": collected[0] if collected else "", "last_date": collected[-1] if collected else "",
               "items": sum(days[day].get("items", 0) for day in collected), "marked": sum(days[day].get("marked", 0) for day in collected)}
        for status in STATUSES:
            row[status] = sum(1 for entry in days.values() if entry.get("status") == status)
        months.append(row)
    return months


def write_coverage(out, months):
    with open(os.path.join(out, "coverage.csv"), "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["source", "government", "gazette", "month", "dates_collected", "dates_without_an_issue", "dates_not_available",
                         "dates_refused", "dates_failed", "dates_postponed", "records", "marked_records"])
        for row in months:
            writer.writerow([row["source"], row["government"], row["gazette"], row["month"]] + [row[status] for status in STATUSES]
                            + [row["items"], row["marked"]])


def write_status(out, months):
    sources = {}
    for row in months:
        total = sources.setdefault(row["source"], {"government": row["government"], "gazette": row["gazette"], "first": "", "last": "",
                                                   "dates": 0, "items": 0, "marked": 0, "refused": 0, "failed": 0})
        if row["first_date"]:
            total["first"] = min(filter(None, [total["first"], row["first_date"]]))
            total["last"] = max(total["last"], row["last_date"])
        total["dates"] += row["collected"]
        total["items"] += row["items"]
        total["marked"] += row["marked"]
        total["refused"] += row["refused"]
        total["failed"] += row["failed"]
    with_records = [total for total in sources.values() if total["items"]]
    lines = ["# What the collection holds", "",
             "This file is written by `python -m sgore.index`. `coverage.csv` holds the same counts for each month.", "",
             "**%s records** from %d governments, on %s collected dates, of which %s records carry a mark." % (
                 format(sum(t["items"] for t in sources.values()), ","), len({t["government"] for t in with_records}),
                 format(sum(t["dates"] for t in sources.values()), ","), format(sum(t["marked"] for t in sources.values()), ",")), "",
             "| Source | Government | Gazette | First date | Last date | Dates with an issue | Records | Marked records | Note |",
             "|---|---|---|---|---|---|---|---|---|"]
    for name in sorted(sources):
        total = sources[name]
        notes = []
        if total["refused"] and not total["items"]:
            notes.append("the site refuses automated readers")
        if total["failed"]:
            notes.append("%d dates failed" % total["failed"])
        lines.append("| `%s` | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            name, total["government"], total["gazette"], total["first"], total["last"], format(total["dates"], ","),
            format(total["items"], ","), format(total["marked"], ","), "; ".join(notes)))
    with open(os.path.join(out, "STATUS.md"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


def write_sums(out, months):
    """Hash every data file as it is on disk. Returns the number of files."""
    lines = []
    for row in months:
        for name in sorted(os.listdir(row["folder"])):
            if name.endswith(".jsonl.gz"):
                path = os.path.join(row["folder"], name)
                with open(path, "rb") as handle:
                    lines.append("%s  %s" % (sha256(handle.read()), path.replace(os.sep, "/")))
    with open(os.path.join(out, "SHA256SUMS"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + ("\n" if lines else ""))
    return len(lines)


def check(months):
    """Recompute the hash of every file and of every record. Returns (files, records, list of problems)."""
    files = records = 0
    problems = []
    for row in months:
        for day, entry in sorted(row["days"].items()):
            if entry.get("status") != "collected":
                continue
            path = os.path.join(row["folder"], entry["file"])
            files += 1
            if not os.path.exists(path):
                problems.append("%s: the file is missing" % path)
                continue
            with open(path, "rb") as handle:
                if sha256(handle.read()) != entry["file_sha256"]:
                    problems.append("%s: the file does not match its hash in the manifest" % path)
            found = read_records(path)
            if len(found) != entry["items"]:
                problems.append("%s: the manifest says %d records and the file holds %d" % (path, entry["items"], len(found)))
            for rec in found:
                records += 1
                canonical = json.dumps({name: rec.get(name, "") for name in FIELDS}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                if sha256(canonical.encode("utf-8")) != rec.get("record_sha256") or rec.get("issue_date") != day:
                    problems.append("%s: record %s does not match its hash or its date" % (path, rec.get("native_id")))
    return files, records, problems


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build the files that describe the whole collection.")
    parser.add_argument("--out", default="data", help="the data folder (default: data)")
    parser.add_argument("--check", action="store_true", help="recompute every hash and compare it with the manifests")
    args = parser.parse_args(argv)
    months = load(args.out)
    write_coverage(args.out, months)
    write_status(args.out, months)
    hashed = write_sums(args.out, months)
    print("%d months of %d sources, %s records in %d files." % (len(months), len({row["source"] for row in months}),
                                                              format(sum(row["items"] for row in months), ","), hashed))
    if args.check:
        files, records, problems = check(months)
        print("Checked %d files and %s records: %s." % (files, format(records, ","), "every hash matches" if not problems else "%d problems" % len(problems)))
        for problem in problems[:50]:
            print("  " + problem)
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
