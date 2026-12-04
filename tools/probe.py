"""Asks official services a few small questions and prints what comes back.

This is a tool for whoever adds or repairs a source. It uses the same careful reader as the
collector, so it honors robots.txt, and it writes nothing to the data folder.

    python tools/probe.py
"""
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore.core import Reader, Refused, decode  # noqa: E402

DAY = "2026-11-20"
PREFIXES = ("PREFIX cdm: <http://publications.europa.eu/ontology/cdm#> PREFIX xsd: <http://www.w3.org/2001/XMLSchema#> "
            "PREFIX owl: <http://www.w3.org/2002/07/owl#> ")
EU = "https://publications.europa.eu/webapi/rdf/sparql?"
EU_QUERIES = {
    "eu: which properties carry the date": 'SELECT ?p (COUNT(?s) AS ?n) WHERE { ?s ?p "%s"^^xsd:date } GROUP BY ?p ORDER BY DESC(?n) LIMIT 40' % DAY,
    "eu: properties of one act published that day": "SELECT ?p ?o WHERE { ?w owl:sameAs <http://publications.europa.eu/resource/celex/32026R2560> . ?w ?p ?o } LIMIT 120",
}
PAGES = {
    "mx www.dof.gob.mx robots": "https://www.dof.gob.mx/robots.txt",
    "mx dof.gob.mx robots": "https://dof.gob.mx/robots.txt",
    "mx dof.gob.mx index": "https://dof.gob.mx/index_111.php?year=2026&month=11&day=20",
    "mx sidof notes": "https://sidofqa.segob.gob.mx/dof/sidof/notas/20-11-2026",
    "uk the gazette notices": "https://www.thegazette.co.uk/all-notices/notice/data.json?start-publish-date=2026-11-20&end-publish-date=2026-11-20&results-page-size=5",
    "fr dila jorf folder": "https://echanges.dila.gouv.fr/OPENDATA/JORF/",
    "de recht.bund.de feed": "https://www.recht.bund.de/rss/feeds/rss_bgbl-1-2.xml",
    "nl official publications": "https://repository.overheid.nl/sru?version=2.0&operation=searchRetrieve&maximumRecords=3&query=" + urllib.parse.quote("c.product-area==officielepublicaties AND dt.available==2026-11-20"),
    "ch fedlex": "https://fedlex.data.admin.ch/sparqlendpoint?format=json&query=" + urllib.parse.quote("SELECT ?s WHERE { ?s ?p ?o } LIMIT 1"),
    "au legislation": "https://api.prod.legislation.gov.au/v1/titles?$top=2",
    "nz gazette": "https://gazette.govt.nz/notice/search?dateStart=2026-11-20&dateEnd=2026-11-20",
    "ar boletin oficial": "https://www.boletinoficial.gob.ar/seccion/primera/20261120",
    "cl diario oficial": "https://www.diariooficial.interior.gob.cl/edicionelectronica/index.php?date=20-11-2026",
    "it gazzetta ufficiale": "https://www.gazzettaufficiale.it/ricerca/serie_generale/3/0/0?anno=2026&mese=11",
    "jp kanpo": "https://www.kanpo.go.jp/",
    "za government printing works": "https://www.gpwonline.co.za/Gazettes/Pages/Published-National-Government-Gazettes.aspx",
    "in egazette": "https://egazette.gov.in/",
    "pe el peruano": "https://diariooficial.elperuano.pe/Normas",
    "co diario oficial": "https://svrpubindc.imprenta.gov.co/diario/",
    "ie iris oifigiuil": "https://www.irisoifigiuil.ie/",
    "kr gwanbo": "https://gwanbo.go.kr/",
    "be moniteur": "https://www.ejustice.just.fgov.be/cgi/summary.pl?language=fr&sum_date=2026-11-20",
    "pt diario da republica": "https://diariodarepublica.pt/dr/home",
    "at ris": "https://data.bka.gv.at/ris/api/v2.6/Bundesrecht?Applikation=BgblAuth&Kundmachung.Periode.Von=2026-11-20&Kundmachung.Periode.Bis=2026-11-20",
    "ee riigi teataja": "https://www.riigiteataja.ee/",
    "lu legilux": "https://legilux.public.lu/",
    "fi finlex": "https://opendata.finlex.fi/finlex/avoindata/v1/akn/fi/act/statute/list?format=json&page=1&limit=2",
    "se svensk forfattningssamling": "https://svenskforfattningssamling.se/",
    "no lovdata": "https://lovdata.no/register/lovtidend",
    "dk lovtidende": "https://www.lovtidende.dk/",
}


def show(label, url, reader):
    try:
        status, body = reader.get(url)
    except Refused as refusal:
        print("%-44s REFUSED  %s" % (label, refusal))
        return
    except Exception as error:
        print("%-44s FAILED   %s" % (label, str(error)[:150]))
        return
    text = " ".join(decode(body).split())
    print("%-44s %s  %7d bytes  %s" % (label, status, len(body), text[:230]))


def main():
    reader = Reader(delay=1.0, timeout=40, retries=0)
    for label, query in EU_QUERIES.items():
        url = EU + urllib.parse.urlencode({"query": PREFIXES + query, "format": "text/csv"})
        try:
            status, body = reader.get(url)
            print("== %s (status %s)" % (label, status))
            print("\n".join(decode(body).splitlines()[:125]))
        except Exception as error:
            print("== %s FAILED %s" % (label, error))
    print("== other official services")
    for label, url in PAGES.items():
        show(label, url, reader)


if __name__ == "__main__":
    main()
