"""Shared parts of the collector: a careful reader for official sites, and records with hashes.

The reader follows three rules:
1. It reads a site's robots.txt first and does not open an address that the file does not allow.
2. It waits between requests to the same site and names itself in every request.
3. It never tries another route when a site refuses it. The refusal is written down instead.
"""
import gzip
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime, timezone

VERSION = "0.1.0"
HOME = "https://github.com/darbybailey/selective-gov-official-records-explorer-sgore"
USER_AGENT = "sgore/%s (+%s)" % (VERSION, HOME)

# The fields that make up a record. The hash of a record covers exactly these fields.
FIELDS = ("source", "government", "region", "gazette", "issue_date", "issue", "section", "issuing_body",
          "type", "native_id", "title", "summary", "official_link", "document_link")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def decode(body):
    """Decode a page to text. Official sites still use several encodings."""
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            return body.decode(encoding)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", "replace")


class Refused(Exception):
    """The site does not allow automated reading of this address, or its robots.txt could not be read."""


class Reader:
    """Opens addresses on official sites, one at a time, and keeps a log of every request."""

    def __init__(self, delay=1.5, timeout=60, retries=2):
        self.delay = delay
        self.timeout = timeout
        self.retries = retries
        self.last = {}    # site -> time of the last request
        self.robots = {}  # site -> rules, or a sentence that says why the site is not read
        self.log = []     # one entry per request, kept for the manifest

    def _open(self, url, headers=None):
        site = urllib.parse.urlsplit(url).netloc
        wait = self.delay - (time.time() - self.last.get(site, 0))
        if wait > 0:
            time.sleep(wait)
        sent = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
        sent.update(headers or {})
        request = urllib.request.Request(url, headers=sent)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status, body = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, body = error.code, error.read()
        finally:
            self.last[site] = time.time()
        if body[:2] == b"\x1f\x8b":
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
        rules = self.robots[site]
        if isinstance(rules, str):
            raise Refused(rules)
        if not rules.can_fetch(USER_AGENT, url):
            raise Refused("robots.txt does not allow %s" % (parts.path or "/"))

    def get(self, url, headers=None):
        """Return (status, body) for an address, after checking robots.txt. Every request is logged."""
        self.check(url)
        problem = ""
        for attempt in range(self.retries + 1):
            try:
                status, body = self._open(url, headers)
            except Exception as error:
                problem = "%s: %s" % (type(error).__name__, error)
                time.sleep(4 * (attempt + 1))
                continue
            if status >= 500 and attempt < self.retries:
                problem = "status %d" % status
                time.sleep(4 * (attempt + 1))
                continue
            self.log.append({"url": url, "status": status, "bytes": len(body), "sha256": sha256(body), "fetched_at": now()})
            return status, body
        self.log.append({"url": url, "status": None, "error": problem, "fetched_at": now()})
        raise IOError("could not read %s (%s)" % (url, problem))
