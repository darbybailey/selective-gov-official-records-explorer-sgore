"""Collect the index of each official gazette.

Collect given dates again:
    python -m sgore.collect --sources es_boe,pl_journals --dates 2026-11-20,2026-11-21
    python -m sgore.collect --from 2026-11-16 --to 2026-11-21

Collect the last days, then walk back month by month, newest first, until the time is used up:
    python -m sgore.collect --sources es_boe --recent 3 --backfill --plan requests/backfill.txt --minutes 300

The walk back skips every date that is already finished, so it can be stopped and started again at
any time. Where the files go is described in sgore/store.py.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone

from .core import VERSION, Busy, NotAvailable, Reader, Refused, now, version_number
from .select import marks
from .sources import (ASK_AGAIN_BEFORE, BULK, COLLECT_AGAIN_BY_RANGE_FROM, DAYS_TO_SETTLE, EMPTY_MONTHS_THAT_END_THE_WALK_FOR,
                      RANGES, SOURCES)
from .store import Month

DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH = re.compile(r"^\d{4}-\d{2}$")
DEFAULT_OLDEST = "2021-01"
EMPTY_MONTHS_THAT_END_THE_WALK = 6           # for a source that is asked date by date
EMPTY_MONTHS_THAT_END_THE_WALK_BY_RANGE = 120  # a source asked once for a whole month or year can look across long gaps
FAILURES_IN_A_ROW_THAT_END_A_RUN = 8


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


def days_of(month, last_day):
    """The dates of a month (YYYY-MM), up to and including last_day."""
    day = date(int(month[:4]), int(month[5:7]), 1)
    days = []
    while day.strftime("%Y-%m") == month and day.isoformat() <= last_day:
        days.append(day.isoformat())
        day += timedelta(days=1)
    return days


def month_before(month):
    year, number = int(month[:4]), int(month[5:7])
    return "%04d-%02d" % ((year, number - 1) if number > 1 else (year - 1, 12))


def read_plan(path):
    """The plan file holds lines such as oldest=2021-01. Lines that start with # are notes."""
    plan = {}
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.split("#")[0].strip()
                if "=" in line:
                    key, value = line.split("=", 1)
                    plan[key.strip()] = value.strip()
    return plan


def attempt(name, day, reader):
    """Ask one source for one date. Returns the outcome that the store keeps."""
    outcome = {"status": "failed", "note": "", "records": None}
    try:
        records = SOURCES[name][0](reader, day)
        for rec in records:
            rec["marks"] = marks(rec)
        outcome.update(status="collected" if records else "no items found", records=records)
    except Refused as refusal:
        outcome.update(status="refused", note=str(refusal))
    except NotAvailable as missing:
        outcome.update(status="not available", note=str(missing))
    except Busy as busy:
        outcome.update(status="postponed", note=str(busy))
    except Exception as error:  # one date that fails must not stop the others
        outcome.update(status="failed", note="%s: %s" % (type(error).__name__, error))
    outcome["requests"], reader.log = list(reader.log), []
    return outcome


def run_hook(hook, name):
    if hook:
        subprocess.run(hook, shell=True, check=False, env=dict(os.environ, SGORE_SOURCE=name))


def open_month(out, name, month):
    return Month(out, name, month, government=SOURCES[name][1], gazette=SOURCES[name][2])


def collect_days(name, days, out, reader, hook=""):
    """Collect the given dates for one source, whether or not they were collected before."""
    for month in sorted({day[:7] for day in days}):
        box = open_month(out, name, month)
        for day in sorted(day for day in days if day[:7] == month):
            outcome = attempt(name, day, reader)
            box.record(day, outcome)
            print("%s  %-22s %-16s %5s items  %s" % (day, name, box.status(day), box.days[day].get("items", "-"), outcome["note"]), flush=True)
        if box.save():
            run_hook(hook, name)


def block_of(month, months, last_day):
    """The first and last date of the block of whole months that holds this month, cut off at last_day."""
    year, number = int(month[:4]), int(month[5:7])
    first_month = (number - 1) // months * months + 1
    after = date(year + (first_month + months - 1) // 12, (first_month + months - 1) % 12 + 1, 1)
    return "%04d-%02d-01" % (year, first_month), min((after - timedelta(days=1)).isoformat(), last_day)


def ask_for_range(name, first, last, reader):
    """Ask one source for every date from first to last in one go.

    Returns a block: the range, the records of each date, and the requests that were made. A block
    that did not work holds the status and the note in place of the records.
    """
    block = {"first": first, "last": last, "collected_at": now(), "by_day": None, "status": "failed", "note": ""}
    try:
        by_day = RANGES[name][0](reader, first, last)
        for records in by_day.values():
            for rec in records:
                rec["marks"] = marks(rec)
        block["by_day"] = by_day
    except Busy as busy:
        block.update(status="postponed", note=str(busy))
    except Exception as error:  # a range that does not work is asked for date by date
        block["note"] = "%s: %s" % (type(error).__name__, error)
    block["requests"], reader.log = list(reader.log), []
    return block


def needs_asking(name, box, day):
    """Whether a date still has to be asked for: it is not finished, or it was finished too early or by an older reader."""
    if not box.is_finished(day):
        return True
    if not box.is_settled(day, DAYS_TO_SETTLE.get(name, 0)):
        return True  # the service lists some acts late, and this date was last asked for before that time had passed
    until, version = ASK_AGAIN_BEFORE.get(name, ("", ""))
    return bool(until) and day <= until and version_number(box.version(day)) < version_number(version)


def months_from(first, last):
    """Every month (YYYY-MM) from the month of the first date to the month of the last date."""
    months, month = [], last[:7]
    while month >= first[:7]:
        months.append(month)
        month = month_before(month)
    return months[::-1]


def bulk_fill(name, out, reader, hook=""):
    """Take in what an official service offers as one large file or one long list, in place of an answer for each date.

    What was taken in is written down in data/<source>/bulk.json, and is not taken in a second time.
    """
    path = os.path.join(out, name, "bulk.json")
    done = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            done = json.load(handle)
    for fill in BULK.get(name, ()):
        reader.log = []
        try:
            answer = fill(reader, {entry["what"] for entry in done})
            if not answer:
                continue
            what, parts = answer
            taken = {"what": what, "first": "", "last": "", "dates_with_an_issue": 0, "records": 0}
            for part in parts:
                # A part is (first date, last date, {date: records}). It says that the file or list holds every issue
                # from the first date to the last, so a date without records had no issue. A fourth value says in words
                # that the file holds less than that for this time, for example "some of the issues before 1950".
                # Then a date without records is not available, and a date with records carries that as a note.
                first, last, by_day = part[:3]
                holds_only = part[3] if len(part) > 3 else ""
                note = ("what was taken in holds only " + holds_only) if holds_only else ""
                for month in months_from(first, last):
                    box = open_month(out, name, month)
                    for day in days_of(month, last):
                        if day < first:
                            continue
                        found = by_day.get(day) or []
                        for rec in found:
                            rec["marks"] = marks(rec)
                        if found:
                            outcome = {"status": "collected", "note": note}
                        elif holds_only:
                            outcome = {"status": "not available", "note": note + ", and nothing of this date"}
                        else:
                            outcome = {"status": "no items found", "note": ""}
                        box.record(day, dict(outcome, records=found or None, requests=[{"taken_in_from": what, "described_in": "bulk.json"}]))
                        taken["dates_with_an_issue"] += 1 if found else 0
                        taken["records"] += len(found)
                    if box.save():
                        run_hook(hook, name)
                taken["first"] = min(filter(None, [taken["first"], first]))
                taken["last"] = max(taken["last"], last)
            taken.update(collected_at=now(), collector_version=VERSION, requests=list(reader.log))
            done.append(taken)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(done, handle, ensure_ascii=False, indent=1, sort_keys=True)
                handle.write("\n")
            print("%s: took in %s, which holds %s records on %s dates from %s to %s." % (
                name, what, format(taken["records"], ","), format(taken["dates_with_an_issue"], ","), taken["first"], taken["last"]), flush=True)
        except Exception as error:  # what could not be taken in now is tried again on the next run
            print("%s: could not take in the large file or long list (%s: %s). The next run tries again." % (
                name, type(error).__name__, str(error)[:300]), flush=True)
        reader.log = []
    run_hook(hook, name)


def backfill(name, out, reader, oldest, last_day, deadline=None, hook=""):
    """Walk back month by month from last_day to the month named oldest. Returns the reason the walk ended."""
    month, empty_months, failures, block = last_day[:7], 0, 0, None
    patience = EMPTY_MONTHS_THAT_END_THE_WALK_FOR.get(
        name, EMPTY_MONTHS_THAT_END_THE_WALK_BY_RANGE if name in RANGES else EMPTY_MONTHS_THAT_END_THE_WALK)
    today = (date.fromisoformat(last_day) + timedelta(days=1)).isoformat()
    while month >= oldest:
        box = open_month(out, name, month)
        days = days_of(month, last_day)
        todo = unfinished = [day for day in days if needs_asking(name, box, day)]
        if name in RANGES and month >= COLLECT_AGAIN_BY_RANGE_FROM.get(name, "9999") and not box.manifest.get("range_requests"):
            todo = list(days)  # this month was collected date by date, and the range may hold more
        worked = bool(todo)
        if name in RANGES and len(todo) > 3:
            if deadline and time.time() > deadline:
                return "the time for this run was used up in %s" % month
            first, last = block_of(month, RANGES[name][1], last_day)
            if not block or (block["first"], block["last"]) != (first, last):
                block = ask_for_range(name, first, last, reader)
            if block["status"] == "postponed":
                box.record(todo[0], {"status": "postponed", "note": block["note"], "records": None, "requests": block["requests"]})
                if box.save():
                    run_hook(hook, name)
                return "the site asked the collector to slow down in %s, so this run stopped there" % month
            if block["by_day"] is None:
                print("%s  %-22s the range %s to %s did not work (%s), so each date is asked for" % (month, name, first, last, block["note"][:200]), flush=True)
                todo = unfinished
            else:
                for day in todo:
                    records = block["by_day"].get(day, [])
                    box.record(day, {"status": "collected" if records else "no items found", "note": "", "records": records, "requests": []})
                    box.settle(day, DAYS_TO_SETTLE.get(name, 0), today)
                asked = {"first": first, "last": last, "collected_at": block["collected_at"], "requests": block["requests"]}
                if asked not in box.manifest.setdefault("range_requests", []):
                    box.manifest["range_requests"].append(asked)
                    box.changed = True
                todo = []
        for day in todo:
            if deadline and time.time() > deadline:
                if box.save():
                    run_hook(hook, name)
                return "the time for this run was used up in %s" % month
            failed_before = box.status(day) == "failed"
            box.record(day, attempt(name, day, reader))
            if box.is_finished(day):
                box.settle(day, DAYS_TO_SETTLE.get(name, 0), today)
            if box.status(day) == "postponed":
                if box.save():
                    run_hook(hook, name)
                return "the site asked the collector to slow down in %s, so this run stopped there" % month
            # A date that failed in an earlier run and fails again says nothing new about the service, so it is
            # not counted. Only dates that fail for the first time, one after another, end the run.
            if box.status(day) != "failed":
                failures = 0
            elif not failed_before:
                failures += 1
            if failures >= FAILURES_IN_A_ROW_THAT_END_A_RUN:
                break
        if box.save():
            run_hook(hook, name)
        statuses = [box.status(day) for day in days]
        if worked:
            print("%s  %-22s %s" % (month, name, ", ".join("%d %s" % (statuses.count(s), s) for s in sorted(set(statuses)) if s)), flush=True)
        if failures >= FAILURES_IN_A_ROW_THAT_END_A_RUN:
            return "the service failed %d times in a row in %s, so this run stopped" % (failures, month)
        if todo and all(box.status(day) == "refused" for day in todo):
            return "the site refuses automated readers, so nothing older was tried in this run"
        if days and all(status == "not available" for status in statuses):
            return "the service does not offer %s or anything older" % month
        if all(box.is_finished(day) for day in days):
            empty_months = 0 if "collected" in statuses else empty_months + 1
            if empty_months >= patience:
                return "%d months in a row had no issue, ending with %s, so the walk back stops there" % (empty_months, month)
        month = month_before(month)
    return "every month back to %s is finished" % oldest


def main(argv=None):
    parser = argparse.ArgumentParser(description="Collect the index of each official gazette.")
    parser.add_argument("--sources", default="", help="source names separated by commas; blank means all")
    parser.add_argument("--dates", default="", help="dates to collect again, as YYYY-MM-DD separated by commas")
    parser.add_argument("--from", dest="first", help="first date of a range to collect again, YYYY-MM-DD")
    parser.add_argument("--to", dest="last", help="last date of that range, YYYY-MM-DD")
    parser.add_argument("--recent", type=int, default=0, help="collect again this many days before today")
    parser.add_argument("--backfill", action="store_true", help="walk back month by month, newest first, skipping finished dates")
    parser.add_argument("--oldest", default="", help="the oldest month of the walk back, YYYY-MM (default: from the plan, or %s)" % DEFAULT_OLDEST)
    parser.add_argument("--plan", default="", help="a file with a line such as oldest=2021-01")
    parser.add_argument("--minutes", type=float, default=0, help="stop starting new dates after this many minutes")
    parser.add_argument("--after-each-month", default="", help="a command to run each time a month was written")
    parser.add_argument("--out", default="data", help="output folder (default: data)")
    parser.add_argument("--delay", type=float, default=1.5, help="seconds to wait between requests to one site")
    parser.add_argument("--list-sources", action="store_true", help="print the chosen source names as a JSON list and stop")
    args = parser.parse_args(argv)

    names = [name for name in re.split(r"[,\s]+", args.sources) if name] or list(SOURCES)
    unknown = [name for name in names if name not in SOURCES]
    if unknown:
        raise SystemExit("unknown sources: %s. Known sources: %s" % (", ".join(unknown), ", ".join(SOURCES)))
    if args.list_sources:
        print("sources=" + json.dumps(names))
        return 0

    days = parse_days(args.dates)
    if args.first or args.last:
        if not (args.first and args.last):
            raise SystemExit("give both --from and --to")
        days += days_between(parse_days(args.first)[0], parse_days(args.last)[0])
    today = datetime.now(timezone.utc).date()
    last_day = (today - timedelta(days=1)).isoformat()
    days += [(today - timedelta(days=n)).isoformat() for n in range(args.recent, 0, -1)]
    days = sorted(set(days))
    if not days and not args.backfill:
        print("Nothing was asked for. Use --dates, --from and --to, --recent or --backfill.")
        return 0

    plan = read_plan(args.plan)
    deadline = time.time() + args.minutes * 60 if args.minutes else None
    os.makedirs(args.out, exist_ok=True)
    reader = Reader(delay=args.delay)
    for name in names:
        # The plan may name an older or a younger month for one source, on a line such as oldest.pl_journals=1918-01.
        oldest = args.oldest or plan.get("oldest." + name) or plan.get("oldest") or DEFAULT_OLDEST
        if not MONTH.match(oldest):
            raise SystemExit("not a month in the form YYYY-MM: %r" % oldest)
        if days:
            collect_days(name, days, args.out, reader, args.after_each_month)
        if args.backfill:
            if name in BULK:
                bulk_fill(name, args.out, reader, args.after_each_month)
            reason = backfill(name, args.out, reader, oldest, last_day, deadline, args.after_each_month)
            print("%s: %s." % (name, reason), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
