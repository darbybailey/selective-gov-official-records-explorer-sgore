"""Asks official gazette sites whether they let this collector in, and prints one line for each.

This is a tool for whoever adds a source. It uses the same careful reader as the collector, so it
reads each site's robots.txt first, and it writes nothing to the data folder.

    python tools/probe.py

"answered" means that the site allowed the address and sent a page. It does not mean that the page
can be read as a list of items: several of these sites build their pages inside the browser.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore.core import Reader, Refused  # noqa: E402

# Government, gazette, and one address on the gazette's own official site.
SITES = (
    ("Austria", "Bundesgesetzblatt", "https://data.bka.gv.at/ris/api/v2.6/Bundesrecht?Applikation=BgblAuth"),
    ("Belgium", "Moniteur belge", "https://www.ejustice.just.fgov.be/cgi/summary.pl?language=fr"),
    ("Brazil", "Diário Oficial da União", "https://www.in.gov.br/leiturajornal"),
    ("Chile", "Diario Oficial", "https://www.diariooficial.interior.gob.cl/edicionelectronica/"),
    ("China", "Ministry of Commerce policy releases", "https://www.mofcom.gov.cn/zwgk/zcfb/index.html"),
    ("China", "State Council policy releases", "https://www.gov.cn/zhengce/zuixin/"),
    ("Colombia", "Diario Oficial", "https://svrpubindc.imprenta.gov.co/diario/"),
    ("Croatia", "Narodne novine", "https://narodne-novine.nn.hr/"),
    ("Czechia", "Sbírka zákonů", "https://www.e-sbirka.cz/"),
    ("Denmark", "Lovtidende", "https://www.lovtidende.dk/"),
    ("Estonia", "Riigi Teataja", "https://www.riigiteataja.ee/"),
    ("Finland", "Suomen säädöskokoelma", "https://opendata.finlex.fi/finlex/avoindata/v1/akn/fi/act/statute/list?format=json&limit=2"),
    ("Germany", "Bundesgesetzblatt", "https://www.recht.bund.de/rss/feeds/rss_bgbl-1-2.xml"),
    ("Hong Kong", "Government Gazette", "https://www.gld.gov.hk/egazette/english/gazette/toc.php"),
    ("India", "Gazette of India", "https://egazette.gov.in/"),
    ("Ireland", "Iris Oifigiúil", "https://www.irisoifigiuil.ie/"),
    ("Italy", "Gazzetta Ufficiale", "https://www.gazzettaufficiale.it/"),
    ("Japan", "Kanpō", "https://www.kanpo.go.jp/"),
    ("Kenya", "Kenya Gazette", "https://new.kenyalaw.org/gazettes/"),
    ("Netherlands", "Staatsblad and Staatscourant", "https://repository.overheid.nl/sru?version=2.0&operation=searchRetrieve&maximumRecords=1&query=c.product-area%3D%3Dofficielepublicaties"),
    ("New Zealand", "New Zealand Gazette", "https://gazette.govt.nz/"),
    ("Norway", "Norsk Lovtidend", "https://lovdata.no/register/lovtidend"),
    ("Peru", "El Peruano", "https://diariooficial.elperuano.pe/Normas"),
    ("Philippines", "Official Gazette", "https://www.officialgazette.gov.ph/"),
    ("Portugal", "Diário da República", "https://diariodarepublica.pt/dr/home"),
    ("Russia", "Official publication of legal acts", "http://publication.pravo.gov.ru/"),
    ("Saudi Arabia", "Umm Al-Qura", "https://uqn.gov.sa/"),
    ("Singapore", "Government Gazette", "https://www.egazette.gov.sg/"),
    ("South Africa", "Government Gazette", "https://www.gpwonline.co.za/"),
    ("South Korea", "Gwanbo", "https://gwanbo.go.kr/"),
    ("Sweden", "Svensk författningssamling", "https://svenskforfattningssamling.se/"),
    ("Taiwan", "Executive Yuan Gazette", "https://gazette.nat.gov.tw/egFront/index.do"),
    ("Turkey", "Resmî Gazete", "https://www.resmigazete.gov.tr/"),
    ("Uruguay", "Diario Oficial", "https://www.impo.com.uy/diariooficial/"),
)


def main():
    reader = Reader(delay=1.0, timeout=40, retries=0)
    for government, gazette, url in SITES:
        try:
            status, body = reader.get(url)
            outcome = "answered" if status == 200 and b"Request Rejected" not in body[:400] else "did not answer"
            detail = "status %s, %d bytes" % (status, len(body))
        except Refused as refusal:
            outcome, detail = "refused", str(refusal)
        except Exception as error:
            outcome, detail = "not reached", str(error)[:140]
        print("PROBE | %s | %s | %s | %s" % (government, gazette, outcome, detail))


if __name__ == "__main__":
    main()
