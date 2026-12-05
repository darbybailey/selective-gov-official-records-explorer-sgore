"""A one-time look at a few official services that are not read yet."""
import json
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore import sources  # noqa: E402
from sgore.core import Reader, Refused, decode  # noqa: E402

READER = Reader(delay=1.0, timeout=45, retries=0)


def get(label, url, headers=None):
    try:
        status, body = READER.get(url, headers)
    except Refused as refusal:
        print("== %s | REFUSED %s" % (label, refusal))
        return None
    except Exception as error:
        print("== %s | FAILED %s" % (label, str(error)[:160]))
        return None
    print("== %s | status %s, %d bytes" % (label, status, len(body)))
    return body if status == 200 else None


def links(body, pattern, limit, around=None, fallback="cp1252"):
    page = decode(body, fallback)
    found = [(h, t, s) for h, t, s in sources.anchors(page) if re.search(pattern, h) and t]
    print("   %d links match %s" % (len(found), pattern))
    for href, text, heading in found[:limit]:
        print("   %s | %s | %s" % (href[:100], text[:110], heading[:60]))
    if around and around in page:
        at = page.find(around)
        print("   RAW: " + " ".join(page[max(0, at - 700):at + 1500].split()))


def main():
    body = get("jp kanpo contents of one day", "https://www.kanpo.go.jp/20261120/20261120.fullcontents.html")
    if body:
        page = decode(body)
        print("   charset: %s" % re.findall(r"charset=[\"']?([\w-]+)", page[:2000]))
        links(body, r".", 40, around="pdf")
    body = get("jp kanpo one issue", "https://www.kanpo.go.jp/20261120/20261120h01833/20261120h018330000f.html")
    if body:
        links(body, r".", 25)
    body = get("hr narodne novine one issue", "https://narodne-novine.nn.hr/search.aspx?sortiraj=4&kategorija=1&godina=2026&broj=130&rpp=200&qtype=1&pretraga=da")
    if body:
        links(body, r"clanci", 12, around="clanci/sluzbeni")
    body = get("hk list of gazette", "https://egazette.gld.gov.hk/en/list-of-gazette")
    if body:
        links(body, r"gazette|volume|issue", 14)
    body = get("sg browse", "https://www.egazette.gov.sg/egazette-browse/")
    if body:
        links(body, r".", 12)
        print("   scripts: %s" % re.findall(r'src="([^"]+)"', decode(body))[:8])
    body = get("dk retsinformation recent date", "https://api.retsinformation.dk/v1/Documents?date=2026-12-03")
    if body:
        print("   " + " ".join(decode(body).split())[:900])
    body = get("at ris one month", "https://data.bka.gv.at/ris/api/v2.6/Bundesrecht?Applikation=BgblAuth&Kundmachung.Von=2026-11-01&Kundmachung.Bis=2026-11-30&DokumenteProSeite=Ten")
    if body:
        print("   " + " ".join(decode(body).split())[:1500])
    body = get("ru publication list", "http://publication.pravo.gov.ru/api/Documents?PublishDateSearchType=0&PublishDateFrom=20.11.2026&PublishDateTo=20.11.2026&PageSize=3&Index=1")
    if body:
        print("   " + " ".join(decode(body).split())[:900])
    body = get("nz gazette search", "https://gazette.govt.nz/notice/search?noticeType=&dateStart=20+Nov+2026&dateEnd=20+Nov+2026")
    if body:
        links(body, r"/notice/id/", 8)
    body = get("cn state council list data", "https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json")
    if body:
        print("   " + " ".join(decode(body).split())[:700])
    body = get("ee riigi teataja new acts", "https://www.riigiteataja.ee/api/oigusakt_otsing/1/otsi?leht=1&limiit=3&avaldatud=2026-11-20")
    if body:
        print("   " + " ".join(decode(body).split())[:400])
    body = get("ie iris oifigiuil", "https://www.irisoifigiuil.ie/")
    if body:
        links(body, r"\.pdf|archive|currentissues", 8)


if __name__ == "__main__":
    main()
