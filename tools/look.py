"""Shows what official services answer, for whoever writes a reader for a new source.

The collector's computers on GitHub can reach official sites that other computers cannot, so this
tool runs there and prints into the log of the run. It uses the same careful reader as the
collector: it reads each site's robots.txt first and waits between requests. It writes nothing to
the data folder.

    python tools/look.py requests/look.txt

Each line of the file is one address, with options after it, separated by " | ":

    https://example.gov/list?date=2026-12-01 | head=600 | find=<title>[^<]*</title> | links=/notice/
    https://example.gov/api/items | accept=application/json | keys=1

    head=N       print the first N characters of the answer (default 400; 0 prints none)
    find=REGEX   print up to 12 places where the pattern matches, with the text around each
    count=REGEX  print how many times the pattern matches
    distinct=REGEX  print how many different texts the pattern matches, and those that occur more than once
                 (find, count and distinct take several patterns, separated by ;;)
    links=REGEX  print up to 30 links whose address matches the pattern, with their text
    keys=1       read the answer as JSON and print its shape: the names inside it, two levels deep
    accept=TYPE  ask for this kind of answer
    form=A=1&B=2 fill in a search form with these fields and send it to the address

Lines that start with # are notes.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore.core import Reader, Refused, clean, decode  # noqa: E402
from sgore.sources import anchors  # noqa: E402


def shape(value, depth=0):
    """A short description of a JSON value: the names inside it and what each holds."""
    if isinstance(value, dict):
        if depth >= 3:
            return "{%d names}" % len(value)
        return "{" + ", ".join("%s: %s" % (name, shape(inner, depth + 1)) for name, inner in list(value.items())[:40]) + "}"
    if isinstance(value, list):
        return "[%d x %s]" % (len(value), shape(value[0], depth + 1) if value else "nothing")
    return clean(repr(value))[:70]


def look(reader, line):
    parts = [part.strip() for part in line.split(" | ")]
    url, options = parts[0], dict(part.split("=", 1) for part in parts[1:] if "=" in part)
    print("LOOK ==== %s" % url)
    try:
        form = dict(pair.split("=", 1) for pair in options["form"].split("&") if "=" in pair) if options.get("form") else None
        status, body = reader.get(url, {"Accept": options["accept"]} if options.get("accept") else None, form=form)
    except Refused as refusal:
        print("LOOK refused: %s" % refusal)
        return
    except Exception as error:
        print("LOOK not reached: %s" % clean(str(error))[:300])
        return
    text = decode(body)
    print("LOOK status %s, %d bytes" % (status, len(body)))
    head = int(options.get("head", 400))
    if head:
        print("LOOK head: %s" % clean(text[:head]))
    if options.get("keys"):
        try:
            print("LOOK shape: %s" % shape(json.loads(text.lstrip(chr(0xFEFF))))[:3000])
        except ValueError as error:
            print("LOOK the answer is not JSON (%s)" % error)
    for pattern in [one for one in options.get("count", "").split(";;") if one]:
        print("LOOK count %d: %s" % (len(re.findall(pattern, text, re.DOTALL)), pattern))
    for pattern in [one for one in options.get("distinct", "").split(";;") if one]:
        found = [match.group(0) for match in re.finditer(pattern, text, re.DOTALL)]
        more_than_once = sorted({one for one in found if found.count(one) > 1})
        print("LOOK distinct %d of %d: %s | more than once: %s" % (len(set(found)), len(found), pattern, "; ".join(more_than_once[:8]) or "none"))
    for pattern in [one for one in options.get("find", "").split(";;") if one]:
        for number, match in enumerate(re.finditer(pattern, text, re.DOTALL)):
            if number >= 12:
                break
            print("LOOK find %d: %s" % (number + 1, clean(text[max(0, match.start() - 80):match.end() + 220])))
    if options.get("links"):
        shown = 0
        for href, label, heading in anchors(text):
            if re.search(options["links"], href) and shown < 30:
                shown += 1
                print("LOOK link %d: %s || %s || under: %s" % (shown, href[:200], label[:160], heading[:80]))


def main(path):
    reader = Reader(delay=1.0, timeout=45, retries=0)
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line and not line.startswith("#"):
                look(reader, line)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "requests/look.txt")
