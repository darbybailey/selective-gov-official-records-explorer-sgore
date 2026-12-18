"""Where the collection is kept.

    data/<source>/<year>/<month>/<date>.jsonl.gz   the records of one date, one JSON object per line, compressed
    data/<source>/<year>/<month>/manifest.json     what happened on each date of that month, with every hash
    data/<source>/<year>/<month>/selected.jsonl    the records of that month that carry a mark, as plain text

The file of a date is written once. It changes only when the gazette's issue of that date reads
differently in a later collection. When a later attempt fails or finds nothing, the earlier
collection is kept and the manifest notes the later attempt.
"""
import gzip
import io
import json
import os
from datetime import date, timedelta

from .core import VERSION, now, sha256

# A date with one of these statuses is finished. A failed date is tried again, up to TRIES times in all.
FINISHED = ("collected", "no items found", "not available")
TRIES = 3


def as_lines(records):
    """Records as text, one JSON object per line with sorted keys."""
    return "".join(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n" for rec in records).encode("utf-8")


def pack(content):
    """Compress with gzip so that the same content always gives the same bytes."""
    buffer = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, compresslevel=9, mtime=0) as handle:
        handle.write(content)
    return buffer.getvalue()


def read_records(path):
    with gzip.open(path, "rb") as handle:
        return [json.loads(line) for line in handle.read().decode("utf-8").splitlines() if line.strip()]


class Month:
    """One month of one source: the files of its dates and its manifest."""

    def __init__(self, out, source, month, government="", gazette=""):
        self.folder = os.path.join(out, source, month[:4], month[5:7])
        self.path = os.path.join(self.folder, "manifest.json")
        self.manifest = {"source": source, "government": government, "gazette": gazette, "month": month, "days": {}}
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as handle:
                self.manifest = json.load(handle)
        self.days = self.manifest["days"]
        self.changed = False

    def status(self, day):
        return self.days.get(day, {}).get("status", "")

    def is_finished(self, day):
        entry = self.days.get(day)
        if not entry:
            return False
        if entry["status"] == "failed" and ("status 429" in entry.get("note", "") or "could not read" in entry.get("note", "")):
            return False  # the site turned the collector away or did not answer, which says nothing about the date
        return entry["status"] in FINISHED or (entry["status"] == "failed" and entry.get("attempts", 1) >= TRIES)

    def record(self, day, outcome):
        """Store the outcome of one attempt at one date.

        The outcome holds: status, note, records (a list, or None when the attempt did not work) and requests.
        """
        earlier = self.days.get(day)
        records = outcome.get("records")
        stamp = {"collected_at": outcome.get("collected_at") or now(), "collector_version": outcome.get("collector_version") or VERSION}
        if records:
            content = as_lines(records)
            name = day + ".jsonl.gz"
            path = os.path.join(self.folder, name)
            if earlier and earlier.get("status") == "collected" and earlier.get("content_sha256") == sha256(content) and os.path.exists(path):
                self._asked_again(earlier, stamp)
                if outcome.get("note") and earlier.get("note") != outcome["note"]:
                    earlier["note"] = outcome["note"]  # what is known about the limits of these records
                    self.changed = True
                return  # the issue reads the same as in the earlier collection, so nothing is rewritten
            packed = pack(content)
            os.makedirs(self.folder, exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(packed)
            self.days[day] = dict(stamp, status="collected", items=len(records), marked=sum(1 for rec in records if rec.get("marks")),
                                  file=name, file_sha256=sha256(packed), content_sha256=sha256(content), requests=outcome.get("requests") or [])
            if outcome.get("note"):
                self.days[day]["note"] = outcome["note"]
            self.changed = True
            return
        attempt = dict(stamp, status=outcome["status"])
        if outcome.get("note"):
            attempt["note"] = outcome["note"]
        if earlier and earlier.get("status") == "collected":
            # Keep what an earlier collection found, and write down that this attempt did not find it again.
            last = earlier.get("last_attempt") or {}
            if (last.get("status"), last.get("note")) != (attempt["status"], attempt.get("note")):
                earlier["last_attempt"] = attempt
                self.changed = True
            return
        if attempt["status"] == "failed":
            attempt["attempts"] = (earlier.get("attempts", 1) + 1) if earlier and earlier.get("status") == "failed" else 1
        elif earlier and (earlier.get("status"), earlier.get("note")) == (attempt["status"], attempt.get("note")):
            self._asked_again(earlier, stamp)
            return  # the same outcome as before, so the earlier entry stands
        attempt["requests"] = outcome.get("requests") or []
        self.days[day] = attempt
        self.changed = True

    def _asked_again(self, entry, stamp):
        """Note that a newer version of the collector asked again and found the same."""
        if stamp["collector_version"] not in (entry.get("collector_version"), entry.get("asked_again_with")):
            entry["asked_again_with"] = stamp["collector_version"]
            self.changed = True

    def version(self, day):
        """The newest version of the collector that asked for this date."""
        entry = self.days.get(day) or {}
        return entry.get("asked_again_with") or entry.get("collector_version") or ""

    def is_settled(self, day, days_to_settle):
        """Some services list an act days or weeks after its date. A date is settled once it was asked for
        after that time had passed, so that acts listed late are not missed."""
        entry = self.days.get(day)
        if not days_to_settle or not entry or entry.get("settled_at"):
            return True
        settles_on = (date.fromisoformat(day) + timedelta(days=days_to_settle)).isoformat()
        return entry.get("collected_at", "")[:10] >= settles_on

    def settle(self, day, days_to_settle, today):
        """Write down that this date was asked for after its time to settle had passed."""
        entry = self.days.get(day)
        settles_on = (date.fromisoformat(day) + timedelta(days=days_to_settle)).isoformat()
        if entry and days_to_settle and today >= settles_on and not entry.get("settled_at") and entry.get("collected_at", "")[:10] < settles_on:
            entry["settled_at"] = now()
            self.changed = True

    def records(self, day):
        entry = self.days.get(day) or {}
        if entry.get("status") != "collected":
            return []
        return read_records(os.path.join(self.folder, entry["file"]))

    def save(self):
        """Write the manifest and the list of marked records. Returns True when something changed."""
        if not self.changed:
            return False
        os.makedirs(self.folder, exist_ok=True)
        selected = [rec for day in sorted(self.days) if self.days[day].get("marked") for rec in self.records(day) if rec.get("marks")]
        path = os.path.join(self.folder, "selected.jsonl")
        if selected:
            with open(path, "wb") as handle:
                handle.write(as_lines(selected))
        elif os.path.exists(path):
            os.remove(path)
        with open(self.path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(self.manifest, handle, ensure_ascii=False, indent=1, sort_keys=True)
            handle.write("\n")
        self.changed = False
        return True


def months_on_disk(out):
    """Every (source, month, folder) that has a manifest, in order."""
    found = []
    if not os.path.isdir(out):
        return found
    for source in sorted(os.listdir(out)):
        if not os.path.isdir(os.path.join(out, source)):
            continue
        for year in sorted(os.listdir(os.path.join(out, source))):
            if not (year.isdigit() and os.path.isdir(os.path.join(out, source, year))):
                continue
            for month in sorted(os.listdir(os.path.join(out, source, year))):
                folder = os.path.join(out, source, year, month)
                if os.path.exists(os.path.join(folder, "manifest.json")):
                    found.append((source, "%s-%s" % (year, month), folder))
    return found
