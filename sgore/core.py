"""Shared parts of the collector: a careful reader for official sites, and records with hashes.

The reader follows three rules:
1. It reads a site's robots.txt first and does not open an address that the file does not allow.
2. It waits between requests to the same site and names itself in every request.
3. It never tries another route when a site refuses it. The refusal is written down instead.
4. Where a site's robots.txt asks for a longer wait between requests, it waits that long.
5. When a site answers that the collector asks too often (status 429), it stands still and then asks that site half as often.
"""
import codecs
import gzip
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime, timezone

VERSION = "0.4.4"
HOME = "https://github.com/darbybailey/selective-gov-official-records-explorer-sgore"
USER_AGENT = "sgore/%s (+%s)" % (VERSION, HOME)

# The fields that make up a record. The hash of a record covers exactly these fields.
FIELDS = ("source", "government", "region", "gazette", "issue_date", "issue", "section", "issuing_body",
          "type", "native_id", "title", "summary", "official_link", "document_link")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def version_number(text):
    """A version such as 0.4.0 as numbers that can be compared: (0, 4, 0)."""
    return tuple(int(part) for part in str(text or "0").split(".") if part.isdigit())


def clean(value):
    """Turn any value into one line of plain text."""
    if value is None:
        return ""
    return " ".join(str(value).split())


def record(**fields):
    """Build one record and add the SHA-256 hash of its content."""
    unknown = set(fields) - set(FIELDS)
    if unknown:
        raise KeyError("unknown record fields: %s" % ", ".join(sorted(unknown)))
    rec = {name: clean(fields.get(name)) for name in FIELDS}
    canonical = json.dumps(rec, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    rec["record_sha256"] = sha256(canonical)
    return rec


def _read_invalid_bytes_as(encoding):
    def handle(error):
        """Read the bytes that are not valid UTF-8 in the other encoding, and carry on after them."""
        return error.object[error.start:error.end].decode(encoding, "replace"), error.end
    return handle


for _encoding in ("cp1252", "cp1254"):
    codecs.register_error("sgore-" + _encoding, _read_invalid_bytes_as(_encoding))


def decode(body, fallback="cp1252"):
    """Decode a page to text.

    Most official pages are UTF-8. Some are in an older Windows encoding, and some are UTF-8 with a
    few stray bytes of one. Reading only the invalid bytes in the older encoding handles all three.
    The fallback is Windows-1252 (Western European) unless a reader names another, such as
    Windows-1254 for Turkish.
    """
    return body.decode("utf-8", "sgore-" + fallback)


class Refused(Exception):
    """The site does not allow automated reading of this address, or its robots.txt could not be read."""


class Busy(Exception):
    """The site asked the collector to slow down (status 429) and kept asking after the collector waited."""


class NotAvailable(Exception):
    """The official service does not offer this date, for example because it is older than what the service keeps."""


# Sites that asked the collector to slow down at the usual pace. The wait is in seconds between requests.
# Argentina's site answers with status 429 after about forty requests in a few minutes. Luxembourg's query service
# stops answering a computer for most of an hour after about twenty-five requests in a few minutes.
SLOWER_SITES = {"www.boletinoficial.gob.ar": 15.0, "data.legilux.public.lu": 150.0}
TIMES_TO_STAND_STILL = 3       # how often one request stands still when a site answers with status 429
LONGEST_STAND_STILL = 1200.0   # seconds


class Reader:
    """Opens addresses on official sites, one at a time, and keeps a log of every request."""

    def __init__(self, delay=1.5, timeout=60, retries=2):
        self.delay = delay
        self.timeout = timeout
        self.retries = retries
        self.last = {}    # site -> time of the last request
        self.usual = dict(SLOWER_SITES)  # site -> seconds between requests, where a site needs more than the usual wait
        self.waits = dict(SLOWER_SITES)  # site -> seconds between requests right now, which grows when a site turns the collector away
        self.streak = {}                 # site -> answers in a row since the site last turned the collector away
        self.pause_when_busy = 60.0      # seconds to stand still when a site answers with status 429
        self.retry_after = ""            # what the last answer said about when to come back
        self.robots = {}  # site -> rules, or a sentence that says why the site is not read
        self.log = []     # one entry per request, kept for the manifest
        self.kept = {}    # address -> answer, for answers that one run may use again
        self.memo = {}    # what a source reader wants to remember during one run, such as where a date sits in a long list

    def _open(self, url, headers=None, form=None):
        site = urllib.parse.urlsplit(url).netloc
        wait = self.waits.get(site, self.delay) - (time.time() - self.last.get(site, 0))
        if wait > 0:
            time.sleep(wait)
        sent = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
        sent.update(headers or {})
        # A search form is filled in and sent the way the site's own page sends it.
        filled_in = urllib.parse.urlencode(form).encode("utf-8") if form else None
        request = urllib.request.Request(url, data=filled_in, headers=sent)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status, body, headers = response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            status, body, headers = error.code, error.read(), error.headers
        finally:
            self.last[site] = time.time()
        packed = (headers.get("Content-Encoding") if headers else "") or ""
        self.retry_after = (headers.get("Retry-After") if headers else "") or ""
        # Some sites compress an answer even when asked not to. A file that is itself a .gz archive is left as served.
        is_archive = urllib.parse.urlsplit(url).path.lower().endswith((".gz", ".tgz"))
        if body[:2] == b"\x1f\x8b" and ("gzip" in packed.lower() or not is_archive):
            body = gzip.decompress(body)
        return status, body

    def check(self, url):
        """Raise Refused unless the site's robots.txt allows this address."""
        parts = urllib.parse.urlsplit(url)
        site = parts.scheme + "://" + parts.netloc
        if site not in self.robots:
            rules = urllib.robotparser.RobotFileParser()
            try:
                status, body = self._open(site + "/robots.txt")
            except Exception as error:
                self.robots[site] = "robots.txt could not be read (%s)" % type(error).__name__
            else:
                if status in (401, 403) or status >= 500:
                    self.robots[site] = "robots.txt answered with status %d" % status
                else:
                    # A site with no robots.txt (status 404) sets no limits.
                    rules.parse(decode(body).splitlines() if status == 200 else [])
                    self.robots[site] = rules
                    asked = rules.crawl_delay(USER_AGENT)
                    if asked:  # the site asks robots to wait this many seconds between requests
                        self.usual[parts.netloc] = max(self.usual.get(parts.netloc, self.delay), min(float(asked), 30.0))
                        self.waits[parts.netloc] = max(self.waits.get(parts.netloc, 0), self.usual[parts.netloc])
        rules = self.robots[site]
        if isinstance(rules, str):
            raise Refused(rules)
        if not rules.can_fetch(USER_AGENT, url):
            raise Refused("robots.txt does not allow %s" % (parts.path or "/"))

    def _slower(self, site, floor, ceiling):
        """Ask a site half as often from now on, within the floor and the ceiling, and never more often than before."""
        current = self.waits.get(site, self.delay)
        self.waits[site] = max(current, min(max(current * 2, floor), ceiling))
        self.streak[site] = 0

    def _settle(self, site):
        """After forty answers in a row, ask a slowed site a little more often again, down to its usual wait."""
        self.streak[site] = self.streak.get(site, 0) + 1
        if self.streak[site] >= 40 and site in self.waits:
            self.waits[site] = max(self.usual.get(site, self.delay), self.waits[site] * 0.85)
            self.streak[site] = 0

    def get(self, url, headers=None, reuse=False, form=None):
        """Return (status, body) for an address, after checking robots.txt. Every request is logged.

        With reuse, an answer that this run already has is used again and not asked for a second time.
        With form, the fields of a search form are sent to the address, as the site's own search page does.
        """
        self.check(url)
        if reuse and not form and url in self.kept:
            status, body, entry = self.kept[url]
            self.log.append(dict(entry, reused=True))
            return status, body
        site = urllib.parse.urlsplit(url).netloc
        problem, attempt, turned_away = "", 0, 0
        while attempt <= self.retries:
            try:
                status, body = self._open(url, headers, form) if form else self._open(url, headers)
            except Exception as error:
                # The site did not answer. Ask it half as often from now on, in case it is turning the collector away.
                problem = "%s: %s" % (type(error).__name__, error)
                self._slower(site, 6.0, 60.0)
                time.sleep(4 * (attempt + 1) if self.pause_when_busy else 0)
                attempt += 1
                continue
            if status == 429:
                # The site says the collector asks too often. Stand still for as long as the site says, then ask it half as often.
                self._slower(site, 10.0, 120.0)
                turned_away += 1
                if turned_away <= TIMES_TO_STAND_STILL:
                    asked = float(self.retry_after) if self.retry_after.isdigit() else self.pause_when_busy
                    time.sleep(min(asked, LONGEST_STAND_STILL) if self.pause_when_busy else 0)
                    continue
                self.log.append({"url": url, "status": status, "bytes": len(body), "sha256": sha256(body), "fetched_at": now(),
                                 "retry_after": self.retry_after})
                raise Busy("the site asked the collector to slow down (status 429%s)"
                           % (", and to come back after %s seconds" % self.retry_after if self.retry_after else ""))
            if status >= 500:
                self._slower(site, 6.0, 60.0)  # the service is in trouble, so it is asked half as often from now on
            if status >= 500 and attempt < self.retries:
                problem = "status %d" % status
                time.sleep(4 * (attempt + 1) if self.pause_when_busy else 0)
                attempt += 1
                continue
            entry = {"url": url, "status": status, "bytes": len(body), "sha256": sha256(body), "fetched_at": now()}
            if form:
                entry["form"] = dict(form)
            self.log.append(entry)
            self._settle(site)
            if reuse and not form and status == 200:
                self.kept[url] = (status, body, entry)
                while len(self.kept) > 6:  # a long run keeps only the few answers it is still using
                    del self.kept[next(iter(self.kept))]
            return status, body
        self.log.append({"url": url, "status": None, "error": problem, "fetched_at": now()})
        raise IOError("could not read %s (%s)" % (url, problem))

    def download(self, url, path):
        """Save a large file to disk without holding it in memory, after checking robots.txt.

        Returns the log entry of the request, which holds the size of the file and its SHA-256 hash.
        """
        self.check(url)
        site = urllib.parse.urlsplit(url).netloc
        wait = self.waits.get(site, self.delay) - (time.time() - self.last.get(site, 0))
        if wait > 0:
            time.sleep(wait)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
        digest, size = hashlib.sha256(), 0
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response, open(path, "wb") as handle:
                status = response.status
                while True:
                    part = response.read(1 << 20)
                    if not part:
                        break
                    handle.write(part)
                    digest.update(part)
                    size += len(part)
        except urllib.error.HTTPError as error:
            self.log.append({"url": url, "status": error.code, "fetched_at": now()})
            raise IOError("the service answered with status %d" % error.code)
        finally:
            self.last[site] = time.time()
        entry = {"url": url, "status": status, "bytes": size, "sha256": digest.hexdigest(), "fetched_at": now()}
        self.log.append(entry)
        return entry
