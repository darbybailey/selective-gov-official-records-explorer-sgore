"""Checks that run without the internet. Each source reader is given a small made-up answer."""
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore import collect, core, index, sources, store  # noqa: E402
from sgore.select import marks  # noqa: E402


class FakeReader:
    """Answers each address from a table instead of the internet."""

    def __init__(self, answers):
        self.answers = answers
        self.log = []
        self.memo = {}
        self.forms = []

    def get(self, url, headers=None, reuse=False, form=None):
        if form:
            self.forms.append(dict(form))
        for start, answer in self.answers.items():
            if url.startswith(start):
                status, body = answer(url, form) if callable(answer) else answer
                body = body if isinstance(body, bytes) else body.encode("utf-8")
                self.log.append({"url": url, "status": status, "bytes": len(body), "sha256": core.sha256(body), "fetched_at": "t"})
                return status, body
        self.log.append({"url": url, "status": 404, "bytes": 0, "sha256": core.sha256(b""), "fetched_at": "t"})
        return 404, b""

    def download(self, url, path):
        status, body = self.get(url)
        with open(path, "wb") as handle:
            handle.write(body)
        return self.log[-1]


def tar_of(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class Records(unittest.TestCase):
    def test_hash_covers_the_content_fields_only(self):
        one = core.record(source="x", title="A  title\nwith space")
        two = core.record(source="x", title="A title with space")
        self.assertEqual(one["record_sha256"], two["record_sha256"])
        self.assertNotEqual(one["record_sha256"], core.record(source="x", title="Another")["record_sha256"])
        with self.assertRaises(KeyError):
            core.record(nonsense="x")

    def test_pages_in_three_encodings_are_read(self):
        self.assertEqual(core.decode("Diário Oficial da União".encode("utf-8")), "Diário Oficial da União")
        self.assertEqual(core.decode("Secretaría de Economía".encode("cp1252")), "Secretaría de Economía")
        mixed = "Health Canada’s fee".encode("utf-8") + b" and a stray \x92 byte"
        self.assertEqual(core.decode(mixed), "Health Canada’s fee and a stray ’ byte")


class Robots(unittest.TestCase):
    def reader(self, status, text):
        reader = core.Reader(delay=0)
        reader._open = lambda url, headers=None: (status, text.encode()) if url.endswith("/robots.txt") else (200, b"ok")
        return reader

    def test_disallowed_address_is_refused(self):
        reader = self.reader(200, "User-agent: *\nDisallow: /private/\n")
        self.assertEqual(reader.get("https://example.gov/open/1")[0], 200)
        with self.assertRaises(core.Refused):
            reader.get("https://example.gov/private/1")

    def test_a_wait_that_the_site_asks_for_is_kept(self):
        reader = self.reader(200, "User-agent: *\nCrawl-delay: 7\n")
        reader.check("https://example.gov/open/1")
        self.assertEqual(reader.waits["example.gov"], 7.0)

    def test_a_site_that_says_too_many_requests_is_asked_half_as_often(self):
        reader = core.Reader(delay=0, retries=2)
        reader.pause_when_busy = 0
        answers = [(429, b"slow down"), (200, b"ok")]
        reader._open = lambda url, headers=None: (200, b"") if url.endswith("/robots.txt") else answers.pop(0)
        self.assertEqual(reader.get("https://example.gov/x"), (200, b"ok"))
        self.assertEqual(reader.waits["example.gov"], 10.0)
        reader._open = lambda url, headers=None: (429, b"slow down")
        with self.assertRaises(core.Busy):
            reader.get("https://example.gov/y")
        self.assertEqual(reader.waits["example.gov"], 120.0)
        self.assertEqual(reader.log[-1]["status"], 429)
        reader._open = lambda url, headers=None: (200, b"ok")
        for _ in range(40):  # after forty answers in a row the site is asked a little more often again
            reader.get("https://example.gov/z")
        self.assertEqual(reader.waits["example.gov"], 102.0)

    def test_a_site_that_stops_answering_is_asked_half_as_often(self):
        reader = core.Reader(delay=0, retries=1)
        reader.pause_when_busy = 0

        def no_answer(url, headers=None):
            if url.endswith("/robots.txt"):
                return 200, b""
            raise TimeoutError("timed out")

        reader._open = no_answer
        with self.assertRaises(IOError):
            reader.get("https://example.gov/x")
        self.assertEqual(reader.waits["example.gov"], 12.0)
        self.assertEqual(reader.log[-1]["status"], None)

    def test_missing_robots_file_sets_no_limit(self):
        self.assertEqual(self.reader(404, "").get("https://example.gov/x")[0], 200)

    def test_forbidden_or_broken_robots_file_refuses_the_site(self):
        for status in (403, 503):
            with self.assertRaises(core.Refused):
                self.reader(status, "").get("https://example.gov/x")

    def test_an_answer_can_be_used_again_within_one_run(self):
        reader = core.Reader(delay=0)
        asked = []
        reader._open = lambda url, headers=None: (asked.append(url), (200, b"" if url.endswith("/robots.txt") else b"a yearly list"))[1]
        for _ in range(3):
            self.assertEqual(reader.get("https://example.gov/year/2026", reuse=True), (200, b"a yearly list"))
        self.assertEqual(asked.count("https://example.gov/year/2026"), 1)
        self.assertEqual([entry.get("reused", False) for entry in reader.log], [False, True, True])


class Sources(unittest.TestCase):
    def test_federal_register_follows_pages(self):
        page_two = "https://www.federalregister.gov/api/v1/documents.json?page=2"
        reader = FakeReader({
            page_two: (200, json.dumps({"results": [{"document_number": "2", "title": "Second"}]})),
            "https://www.federalregister.gov/api/v1/documents.json?per_page": (200, json.dumps({
                "next_page_url": page_two,
                "results": [{"document_number": "1", "title": "First", "type": "Rule", "agencies": [{"name": "Commerce Department"}],
                             "html_url": "https://www.federalregister.gov/d/1"}]})),
        })
        found = sources.us_federal_register(reader, "2026-11-20")
        self.assertEqual([r["native_id"] for r in found], ["1", "2"])
        self.assertEqual(found[0]["issuing_body"], "Commerce Department")

    def test_boe_reads_single_objects_and_lists(self):
        answer = {"data": {"sumario": {"diario": [{"numero": "280", "sumario_diario": {"identificador": "BOE-S-2026-280"}, "seccion": [
            {"nombre": "I. Disposiciones generales", "departamento": {"nombre": "MINISTERIO DE HACIENDA", "epigrafe": {
                "nombre": "Aranceles", "item": {"identificador": "BOE-A-2026-1", "titulo": "Orden sobre aranceles.",
                                                "url_pdf": {"texto": "https://www.boe.es/a.pdf"}, "url_html": "https://www.boe.es/a"}}}},
            {"nombre": "III. Otras disposiciones", "departamento": [{"nombre": "MINISTERIO DE INDUSTRIA", "item": [
                {"identificador": "BOE-A-2026-2", "titulo": "Resolución dos.", "url_html": "https://www.boe.es/b"}]}]}]}]}}}
        found = sources.es_boe(FakeReader({"https://www.boe.es/": (200, json.dumps(answer))}), "2026-11-20")
        self.assertEqual([r["native_id"] for r in found], ["BOE-A-2026-1", "BOE-A-2026-2"])
        self.assertEqual(found[0]["issue"], "280")
        self.assertEqual(found[0]["issuing_body"], "MINISTERIO DE HACIENDA")
        self.assertEqual(found[0]["type"], "Aranceles")
        self.assertEqual(found[0]["document_link"], "https://www.boe.es/a.pdf")
        self.assertEqual(sources.es_boe(FakeReader({}), "2026-11-22"), [])

    def test_poland_keeps_only_the_day_asked_for(self):
        items = {"items": [{"ELI": "DU/2026/10", "promulgation": "2026-11-20", "title": "Ustawa", "type": "Ustawa", "displayAddress": "Dz.U. 2026 poz. 10"},
                           {"ELI": "DU/2026/11", "promulgation": "2026-11-23", "title": "Inna"},
                           {"ELI": "DU/2026/12", "announcementDate": "2026-11-24", "title": "An act with a date of announcement only"}]}
        found = sources.pl_journals(FakeReader({"https://api.sejm.gov.pl/eli/acts/": (200, json.dumps(items))}), "2026-11-20")
        self.assertEqual([r["native_id"] for r in found], ["DU/2026/10", "DU/2026/10"])  # once for each journal in this made-up answer
        self.assertEqual(found[0]["official_link"], "https://dziennikustaw.gov.pl/DU/2026/10")

    def test_united_kingdom_feed(self):
        feed = ('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:ukm="http://www.legislation.gov.uk/namespaces/metadata">'
                '<entry><id>http://www.legislation.gov.uk/id/uksi/2026/1200</id><title>The Example Regulations 2026</title>'
                '<link rel="self" href="http://www.legislation.gov.uk/id/uksi/2026/1200"/>'
                '<link href="http://www.legislation.gov.uk/uksi/2026/1200/made"/>'
                '<ukm:DocumentMainType Value="UnitedKingdomStatutoryInstrument"/><summary>About steel.</summary></entry>'
                '<entry><id>http://www.legislation.gov.uk/id/wsi/2026/137</id>'
                '<title type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml"><span>The Example (Wales) Order 2026</span> / <span>Gorchymyn Enghraifft 2026</span></div></title>'
                '<link href="http://www.legislation.gov.uk/wsi/2026/137/made"/></entry></feed>')
        found = sources.uk_legislation(FakeReader({"https://www.legislation.gov.uk/new/": (200, feed)}), "2026-11-20")
        self.assertEqual(len(found), 2)
        self.assertEqual(found[0]["official_link"], "http://www.legislation.gov.uk/uksi/2026/1200/made")
        self.assertEqual(found[0]["type"], "UnitedKingdomStatutoryInstrument")
        self.assertEqual(found[1]["title"], "The Example (Wales) Order 2026 / Gorchymyn Enghraifft 2026")

    def test_the_gazette_leaves_out_insolvency_and_private_persons(self):
        def page(entries, total):
            return json.dumps({"f:total": str(total), "entry": entries})

        def notice(number, code, term, title):
            words = "private words that are not stored" if int(code) >= 2300 else "The opening words of notice %d &amp; more" % number
            return {"id": "https://www.thegazette.co.uk/id/notice/%d" % number, "f:notice-code": code, "title": title,
                    "category": {"@term": term}, "content": "<div><p>%s</p></div>" % words}

        base = "https://www.thegazette.co.uk/all-notices/notice/data.json?start-publish-date=2026-11-20&end-publish-date=2026-11-20&results-page-size=100&results-page="
        first = [notice(1, "1104", "Honours and Awards", "Central Chancery of the Orders of Knighthood"),
                 notice(2, "2503", "Bankruptcy Orders", "A private person"), notice(102, "2301", "Other Notices", "Other Notices")] + [notice(n, "2903", "Deceased Estates", "A private person") for n in range(3, 100)]
        reader = FakeReader({base + "1": (200, page(first, 101)), base + "2": (200, page(notice(101, "1501", "Road Traffic Acts", "A road order"), 101))})
        found = sources.uk_gazette(reader, "2026-11-20")
        self.assertEqual([(r["native_id"], r["type"]) for r in found], [("1", "Honours and Awards"), ("101", "Road Traffic Acts")])
        self.assertEqual(found[0]["official_link"], "https://www.thegazette.co.uk/notice/1")
        self.assertEqual(found[0]["summary"], "The opening words of notice 1 & more")
        self.assertNotIn("private", json.dumps(found))
        self.assertEqual(len(reader.log), 2)

    def test_canada_reads_the_headings_above_each_notice(self):
        page = ('<h1>Canada Gazette, Part I, Volume 160, Number 47:&nbsp;Index</h1>'
                '<h2><a href="./commis-eng.html">Commissions</a></h2><h3>Canada Border Services Agency</h3><h4>Special&nbsp;Import Measures Act</h4>'
                '<ul><li><a href="./commis-eng.html#cs1">Paperboard cups &mdash; Decision</a></li></ul>'
                '<h3>Canadian International Trade Tribunal</h3><h4>Expiry review RR-2025-007</h4>'
                '<ul><li><a href="./commis-eng.html#cs3">Heavy plate</a></li><li><a href="./commis-eng.html#cs3">Heavy plate</a></li></ul>'
                '<h2>Supplements</h2><h3>Environment, Dept. of the</h3><a href="./sup1-eng.html">Notice with respect to guidelines</a>'
                '<a href="index-fra.html">Français</a><a href="https://www.canada.ca/">Canada.ca</a>')
        found = sources.ca_gazette(FakeReader({"https://gazette.gc.ca/rp-pr/p1/": (200, page)}), "2026-11-21")
        self.assertEqual([r["native_id"] for r in found], ["commis-eng.html#cs1", "commis-eng.html#cs3", "sup1-eng.html"])
        self.assertEqual((found[0]["section"], found[0]["issuing_body"], found[0]["type"]),
                         ("Commissions", "Canada Border Services Agency", "Special Import Measures Act"))
        self.assertEqual(found[0]["issue"], "Canada Gazette, Part I, Volume 160, Number 47")
        self.assertEqual(found[1]["issuing_body"], "Canadian International Trade Tribunal")
        self.assertEqual((found[2]["section"], found[2]["type"]), ("Supplements", ""))

    def test_mexico_reads_each_edition_and_checks_the_date(self):
        morning = ('<td class="subtitle_azul">&nbsp;SECRETARIA DE ECONOMIA <a href="/nota_to_doc.php?codnota=1"><img/></a></td>'
                   '<a href="/nota_detalle.php?codigo=5804508&amp;fecha=20/11/2026">Acuerdo por el que se da a conocer la Decisión No. 11</a>'
                   '<a href="/nota_detalle.php?codigo=5804508&amp;fecha=20/11/2026">Acuerdo repetido</a><a href="/index.php">Inicio</a>'
                   '<a href="/nota_detalle.php?codigo=5804400&amp;fecha=19/11/2026">Nota de otro día</a>')
        evening = ('<td class="subtitle_azul">SECRETARIA DE HACIENDA Y CREDITO PUBLICO</td>'
                   '<a href="/nota_detalle.php?codigo=5804577&amp;fecha=20/11/2026">Acuerdo de la tarde</a>')
        start = "https://dof.gob.mx/index_111.php?year=2026&month=11&day=20&edicion="
        found = sources.mx_dof(FakeReader({start + "MAT": (200, morning), start + "VES": (200, evening)}), "2026-11-20")
        self.assertEqual([(r["native_id"], r["issue"], r["issuing_body"]) for r in found],
                         [("5804508", "Edición matutina", "SECRETARIA DE ECONOMIA"),
                          ("5804577", "Edición vespertina", "SECRETARIA DE HACIENDA Y CREDITO PUBLICO")])
        self.assertEqual(found[0]["official_link"], "https://dof.gob.mx/nota_detalle.php?codigo=5804508&fecha=20/11/2026")
        with self.assertRaises(IOError):
            sources.mx_dof(FakeReader({}), "2026-11-20")

    def test_brazil_reads_the_list_inside_the_page(self):
        page = '<html><script id="params" type="application/json">%s</script></html>' % json.dumps({"jsonArray": [
            {"title": "RESOLUÇÃO GECEX Nº 983", "urlTitle": "resolucao-gecex-n-983", "artType": "Resolução", "pubName": "DO1",
             "hierarchyStr": "Ministério do Desenvolvimento/Câmara de Comércio Exterior", "editionNumber": "220", "content": "dióxido de titânio"}]})
        found = sources.br_dou(FakeReader({"https://www.in.gov.br/leiturajornal": (200, page)}), "2026-11-13")
        self.assertEqual(found[0]["official_link"], "https://www.in.gov.br/web/dou/-/resolucao-gecex-n-983")
        with self.assertRaises(IOError):
            sources.br_dou(FakeReader({"https://www.in.gov.br/leiturajornal": (200, "<html></html>")}), "2026-11-13")

    def test_argentina_reads_the_first_section(self):
        page = ('<h5 class="seccion-rubro text-white">DECRETOS </h5>'
                '<a href="/detalleAviso/primera/350606/20261120" onclick="x()"> <div class="linea-aviso"> <p class="item">MINISTERIO DE ECONOM&Iacute;A </p>'
                '<p class="item-detalle"><small>Decreto 1403/2026</small></p></div></a>'
                '<h5 class="seccion-rubro">RESOLUCIONES </h5><a href="/detalleAviso/primera/350613/20261120?anexos=1"></a>'
                '<a href="/detalleAviso/primera/350613/20261120"><div><p class="item">CORTE SUPREMA </p><p>Resolución 2989/2026</p></div></a>'
                '<a href="/detalleAviso/primera/350000/20261119"><div><p class="item">OTRO DÍA</p></div></a>')
        found = sources.ar_boletin(FakeReader({"https://www.boletinoficial.gob.ar/seccion/primera/20261120": (200, page)}), "2026-11-20")
        self.assertEqual([(r["native_id"], r["section"], r["issuing_body"]) for r in found],
                         [("350606", "DECRETOS", "MINISTERIO DE ECONOMÍA"), ("350613", "RESOLUCIONES", "CORTE SUPREMA")])
        self.assertEqual(found[0]["title"], "MINISTERIO DE ECONOMÍA Decreto 1403/2026")
        self.assertEqual(found[1]["official_link"], "https://www.boletinoficial.gob.ar/detalleAviso/primera/350613/20261120")

    def test_european_union_rows(self):
        table = ('"celex","eli","collection","title","worktitle"\n'
                 '"32026R2560","http://data.europa.eu/eli/reg_impl/2026/2560/oj","http://publications.europa.eu/resource/authority/document-collection/OJ-L",'
                 '"Commission Implementing Regulation (EU) 2026/2560 on tariff quotas, for rice","COMMISSION IMPLEMENTING REGULATION"\n'
                 '"32026R2560","http://data.europa.eu/eli/reg_impl/2026/2560/oj","http://publications.europa.eu/resource/authority/document-collection/OJ-L",'
                 '"Commission Implementing Regulation (EU) 2026/2560 on tariff quotas, for rice","Another work title"\n'
                 '"32023R1230R(06)","http://data.europa.eu/eli/reg/2023/1230/corrigendum/2026-11-20/oj","http://publications.europa.eu/resource/authority/document-collection/OJ-L",,"Regulation on machinery"\n'
                 ',"http://data.europa.eu/eli/C/2026/6155/oj","http://publications.europa.eu/resource/authority/document-collection/OJ-C","A notice",\n')
        found = sources.eu_official_journal(FakeReader({"https://publications.europa.eu/": (200, table)}), "2026-11-20")
        self.assertEqual([r["native_id"] for r in found], ["32023R1230R(06)", "32026R2560", "http://data.europa.eu/eli/C/2026/6155/oj"])
        self.assertEqual(found[0]["title"], "Regulation on machinery")
        self.assertEqual(found[1]["title"], "Commission Implementing Regulation (EU) 2026/2560 on tariff quotas, for rice")
        self.assertTrue(found[1]["official_link"].endswith("CELEX:32026R2560"))
        self.assertEqual(found[1]["document_link"], "http://data.europa.eu/eli/reg_impl/2026/2560/oj")
        self.assertEqual((found[1]["section"], found[2]["section"]), ("L series (legislation)", "C series (information and notices)"))
        self.assertEqual(found[2]["official_link"], "http://data.europa.eu/eli/C/2026/6155/oj")
        with self.assertRaises(IOError):
            sources.eu_official_journal(FakeReader({"https://publications.europa.eu/": (200, "<html>an error page</html>")}), "2026-11-20")
        as_json = json.dumps({"results": {"bindings": [{"celex": {"value": "32026R2560"}, "title": {"value": "A regulation"}}]}})
        endpoint = "https://publications.europa.eu/webapi/rdf/sparql?"
        reader = FakeReader({endpoint: (500, "Virtuoso 22023 Error")})
        reader.get = lambda url, headers=None, reuse=False: (200, as_json.encode()) if "sparql-results%2Bjson" in url else (500, b"Virtuoso 22023 Error")
        self.assertEqual([r["title"] for r in sources.eu_official_journal(reader, "2026-11-20")], ["A regulation"])

    def test_france_reads_the_issue_inside_the_archive(self):
        issue = ('<?xml version="1.0" encoding="UTF-8"?><JO><META><META_COMMUN><ID>JORFCONT000055111379</ID></META_COMMUN><META_SPEC><META_CONTENEUR>'
                 '<TITRE>JORF n°0271 du 20 novembre 2026</TITRE><NUM>0271</NUM><DATE_PUBLI>2026-11-20</DATE_PUBLI></META_CONTENEUR></META_SPEC></META>'
                 '<STRUCTURE_TXT><TM niv="1"><TITRE_TM>Journal officiel "Lois et Décrets"</TITRE_TM><TM niv="2"><TITRE_TM>Décrets, arrêtés, circulaires</TITRE_TM>'
                 '<TM niv="3"><TITRE_TM>Textes généraux</TITRE_TM><TM niv="4"><TITRE_TM>Ministère de l\'intérieur</TITRE_TM>'
                 '<LIEN_TXT idtxt="JORFTEXT000055111384" titretxt="Décret n° 2026-1060 du 17 novembre 2026 relatif aux échanges"/></TM></TM></TM>'
                 '<TM niv="2"><TITRE_TM>LOIS</TITRE_TM><LIEN_TXT idtxt="JORFTEXT000055111001" titretxt="LOI n° 2026-900"/></TM></TM></STRUCTURE_TXT></JO>')
        older = issue.replace("2026-11-20", "2026-10-25").replace("JORFTEXT000055111384", "JORFTEXT000050000001")
        text = ('<TEXTELR><META><META_COMMUN><ID>JORFTEXT000055111384</ID><ID_ELI>https://www.legifrance.gouv.fr/eli/decret/2026/11/17/INTV2618062D/jo/texte</ID_ELI>'
                '<NATURE>DECRET</NATURE></META_COMMUN></META></TEXTELR>')
        archive = tar_of({"20261120-004838/jorf/global/conteneur/JORF/CONT/00/JORFCONT000055111379.xml": issue,
                          "20261120-004838/jorf/global/conteneur/JORF/CONT/00/JORFCONT000055013169.xml": older,
                          "20261120-004838/jorf/global/texte/struct/JORF/TEXT/00/JORFTEXT000055111384.xml": text})
        folder = "https://echanges.dila.gouv.fr/OPENDATA/JORF/"
        listing = '<a href="JORF_20261119-214726.tar.gz">x</a><a href="JORF_20261120-004838.tar.gz">x</a><a href="JORF_20261120-222218.tar.gz">x</a>'
        reader = FakeReader({folder + "JORF_20261120-004838.tar.gz": (200, archive), folder + "JORF_": (500, ""), folder: (200, listing)})
        found = sources.fr_jorf(reader, "2026-11-20")
        self.assertEqual([r["native_id"] for r in found], ["JORFTEXT000055111384", "JORFTEXT000055111001"])
        self.assertEqual((found[0]["section"], found[0]["issuing_body"], found[0]["type"]),
                         ("Décrets, arrêtés, circulaires / Textes généraux", "Ministère de l'intérieur", "DECRET"))
        self.assertEqual(found[0]["issue"], "JORF n°0271 du 20 novembre 2026")
        self.assertEqual(found[0]["official_link"], "https://www.legifrance.gouv.fr/jorf/id/JORFTEXT000055111384")
        self.assertTrue(found[0]["document_link"].endswith("INTV2618062D/jo/texte"))
        self.assertEqual((found[1]["section"], found[1]["issuing_body"]), ("LOIS", ""))
        self.assertEqual(len(reader.log), 2)  # the second file of the day is not opened
        self.assertEqual(sources.fr_jorf(FakeReader({folder: (200, listing)}), "2026-11-23"), [])
        with self.assertRaises(core.NotAvailable):  # the folder no longer holds a daily file for a date this old
            sources.fr_jorf(FakeReader({folder: (200, listing)}), "2026-06-01")

    def test_switzerland_and_luxembourg_acts(self):
        swiss = ('"act","lang","title"\n'
                 '"https://fedlex.data.admin.ch/eli/fga/2026/3035","http://publications.europa.eu/resource/authority/language/FRA","Arrêté fédéral"\n'
                 '"https://fedlex.data.admin.ch/eli/fga/2026/3035","http://publications.europa.eu/resource/authority/language/DEU","Bundesbeschluss über Stahl"\n'
                 '"https://fedlex.data.admin.ch/eli/oc/2026/701","http://publications.europa.eu/resource/authority/language/ITA","Ordinanza"\n')
        found = sources.ch_fedlex(FakeReader({"https://fedlex.data.admin.ch/sparqlendpoint": (200, swiss)}), "2026-11-20")
        self.assertEqual([(r["native_id"], r["title"]) for r in found], [("fga/2026/3035", "Bundesbeschluss über Stahl"), ("oc/2026/701", "Ordinanza")])
        self.assertEqual(found[0]["official_link"], "https://www.fedlex.admin.ch/eli/fga/2026/3035/de")
        self.assertTrue(found[0]["gazette"].startswith("Bundesblatt"))
        self.assertTrue(found[1]["gazette"].startswith("Amtliche Sammlung"))
        luxembourg = ('"act","lang","title"\n'
                      '"http://data.legilux.public.lu/eli/etat/leg/loi/2026/11/12/a559/jo","http://publications.europa.eu/resource/authority/language/FRA","Loi du 12 novembre 2026.\\n"\n'
                      '"http://data.legilux.public.lu/eli/etat/adm/pa/2026/11/17/b5117/jo",,\n')
        found = sources.lu_legilux(FakeReader({"https://data.legilux.public.lu/sparqlendpoint": (200, luxembourg)}), "2026-11-20")
        self.assertEqual([(r["gazette"][-10:], r["title"]) for r in found], [("Mémorial B", ""), ("Mémorial A", "Loi du 12 novembre 2026.")])
        self.assertEqual(found[1]["official_link"], "https://legilux.public.lu/eli/etat/leg/loi/2026/11/12/a559/jo")

    def test_european_union_before_october_2023_asks_by_issue(self):
        table = '"celex","eli","collection","title","worktitle"\n"32022R2260",,,"Commission Regulation (EU) 2022/2260",\n'
        reader = FakeReader({"https://publications.europa.eu/": (200, table)})
        found = sources.eu_official_journal(reader, "2022-11-21")
        self.assertEqual([r["native_id"] for r in found], ["32022R2260"])
        self.assertIn("published_in_official-journal", reader.log[0]["url"])
        sources.eu_official_journal(reader, "2023-10-02")
        self.assertIn("official-journal-act_date_publication", reader.log[1]["url"])

    def test_turkiye_reads_the_items_of_the_day(self):
        page = ('<html><body><a href="20261120-1.htm">\u2013\u2013 Belediye Meclisi \u00c7al\u0131\u015fma Y\u00f6netmeli\u011finde De\u011fi\u015fiklik</a>'
                '<a href="20261120-2.pdf">\u2013\u2013 Enerji Piyasas\u0131 D\u00fczenleme Kurulunun Karar\u0131</a>'
                '<a href="20261120-2.pdf">again</a><a href="http://www.resmigazete.gov.tr/main.aspx?home=x">a</a></body></html>').encode("cp1254")
        found = sources.tr_resmi_gazete(FakeReader({"https://www.resmigazete.gov.tr/eskiler/2026/11/20261120.htm": (200, page)}), "2026-11-20")
        self.assertEqual([r["native_id"] for r in found], ["20261120-1.htm", "20261120-2.pdf"])
        self.assertEqual(found[0]["title"], "Belediye Meclisi \u00c7al\u0131\u015fma Y\u00f6netmeli\u011finde De\u011fi\u015fiklik")
        self.assertEqual(found[1]["official_link"], "https://www.resmigazete.gov.tr/eskiler/2026/11/20261120-2.pdf")
        self.assertEqual(sources.tr_resmi_gazete(FakeReader({}), "2026-11-22"), [])

    def test_austria_reads_the_federal_law_gazette(self):
        def answer(total, references):
            return json.dumps({"OgdSearchResult": {"OgdDocumentResults": {"Hits": {"@pageNumber": "1", "@pageSize": "100", "#text": str(total)},
                                                                         "OgdDocumentReference": references}}})

        one = {"Data": {"Metadaten": {"Technisch": {"ID": "BGBLA_2026_II_334", "Organ": "BMF (Bundesministerium für Finanzen)"},
                                      "Allgemein": {"DokumentUrl": "https://ogd.ris.bka.gv.at/eli/bgbl/II/2026/334/20261130"},
                                      "Bundesrecht": {"Kurztitel": "Treibstoffpreisabfederungsverordnung Dezember 2026", "Titel": "Verordnung über Treibstoffe",
                                                      "Eli": "https://www.ris.bka.gv.at/eli/bgbl/II/2026/334/20261130",
                                                      "BgblAuth": {"Bgblnummer": "BGBl. II Nr. 334/2026", "Teil": "Teil2", "Ausgabedatum": "2026-11-30", "Typ": "Verordnung"}}}}}
        reader = FakeReader({"https://data.bka.gv.at/ris/api/v2.6/Bundesrecht": (200, answer(1, one))})  # a single result is not a list
        found = sources.at_bgbl(reader, "2026-11-30")
        self.assertEqual([(r["native_id"], r["issue"], r["type"], r["title"]) for r in found],
                         [("BGBLA_2026_II_334", "BGBl. II Nr. 334/2026", "Verordnung", "Verordnung über Treibstoffe")])
        self.assertEqual(found[0]["official_link"], "https://www.ris.bka.gv.at/eli/bgbl/II/2026/334/20261130")
        self.assertIn("Kundmachung.Von=2026-11-30&Kundmachung.Bis=2026-11-30", reader.log[0]["url"])
        self.assertEqual(sources.at_bgbl(FakeReader({"https://data.bka.gv.at/": (200, answer(0, None))}), "2026-11-20"), [])
        with self.assertRaises(IOError):
            sources.at_bgbl(FakeReader({"https://data.bka.gv.at/": (200, json.dumps({"OgdSearchResult": {"Error": {"Message": "Schema Validation Error"}}}))}), "2026-11-20")

    def test_china_reads_the_state_council_list(self):
        listing = json.dumps([{"TITLE": "稀土管理条例实施办法", "SUB_TITLE": "", "URL": "https://www.gov.cn/zhengce/content/202611/content_7087643.htm", "DOCRELPUBTIME": "2026-11-30"},
                              {"TITLE": "基金会管理条例", "SUB_TITLE": "", "URL": "https://www.gov.cn/zhengce/content/202611/content_7085661.htm", "DOCRELPUBTIME": "2026-11-10"}],
                             ensure_ascii=False)
        reader = FakeReader({"https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json": (200, listing)})
        found = sources.cn_state_council(reader, "2026-11-30")
        self.assertEqual([(r["native_id"], r["title"]) for r in found], [("7087643", "稀土管理条例实施办法")])
        self.assertEqual(marks(found[0]), ["materials_or_structures"])
        self.assertEqual(sources.cn_state_council(reader, "2026-11-20"), [])
        with self.assertRaises(core.NotAvailable):
            sources.cn_state_council(reader, "2026-11-09")

    def test_luxembourg_and_the_gazette_can_be_asked_for_a_range(self):
        table = ('"act","date","lang","title"\n'
                 '"http://data.legilux.public.lu/eli/etat/leg/loi/2025/03/04/a80/jo","2025-03-07","http://publications.europa.eu/resource/authority/language/FRA","Loi du 4 mars 2025"\n'
                 '"http://data.legilux.public.lu/eli/etat/adm/pa/2025/03/10/b900/jo","2025-03-12","http://publications.europa.eu/resource/authority/language/FRA","Arrêté"\n'
                 '"http://data.legilux.public.lu/eli/etat/adm/pa/2025/03/10/b901/jo","2025-03-12",,\n')
        found = sources.lu_legilux_range(FakeReader({"https://data.legilux.public.lu/sparqlendpoint": (200, table)}), "2025-01-01", "2025-12-31")
        self.assertEqual({day: [r["native_id"] for r in records] for day, records in found.items()},
                         {"2025-03-07": ["etat/leg/loi/2025/03/04/a80/jo"],
                          "2025-03-12": ["etat/adm/pa/2025/03/10/b900/jo", "etat/adm/pa/2025/03/10/b901/jo"]})
        self.assertEqual(found["2025-03-07"][0]["issue_date"], "2025-03-07")
        self.assertTrue(found["2025-03-07"][0]["gazette"].endswith("Mémorial A"))

        def notice(number, code, published):
            return {"id": "https://www.thegazette.co.uk/id/notice/%d" % number, "f:notice-code": code, "title": "Road Traffic Acts",
                    "category": {"@term": "Road Traffic Acts"}, "content": "<p>A road order</p>", "published": published}

        reader = FakeReader({"https://www.thegazette.co.uk/all-notices/notice/data.json": (200, json.dumps(
            {"f:total": "3", "entry": [notice(1, "1501", "2026-10-05T09:00:00"), notice(2, "1601", "2026-10-06T09:00:00"), notice(3, "2503", "2026-10-06T10:00:00")]}))})
        found = sources.uk_gazette_range(reader, "2026-10-01", "2026-10-31")
        self.assertEqual({day: [r["native_id"] for r in records] for day, records in found.items()}, {"2026-10-05": ["1"], "2026-10-06": ["2"]})
        self.assertIn("noticetypes=1101,1102", reader.log[0]["url"])
        self.assertIn("start-publish-date=2026-10-01&end-publish-date=2026-10-31", reader.log[0]["url"])

    def test_australia_reads_titles_registered_on_the_day(self):
        first = {"@odata.count": 3, "value": [
            {"id": "F2026N00849", "name": "Health Insurance Notifiable Instrument 2026", "collection": "NotifiableInstrument"},
            {"id": "C2026G00738", "name": "Declaration of Security Regulated Port", "collection": "Gazette"}]}
        second = {"@odata.count": 3, "value": [{"id": "F2026L01500", "name": "Customs Tariff Amendment", "collection": "LegislativeInstrument"}]}
        start = "https://api.prod.legislation.gov.au/v1/titles?$count=true&$top=200&$"
        reader = FakeReader({start + "skip=2": (200, json.dumps(second)), start + "select": (200, json.dumps(first))})
        found = sources.au_legislation(reader, "2026-11-20")
        self.assertEqual([r["native_id"] for r in found], ["F2026N00849", "C2026G00738", "F2026L01500"])
        self.assertEqual(found[1]["official_link"], "https://www.legislation.gov.au/C2026G00738/asmade/text")
        self.assertIn("asMadeRegisteredAt%20ge%202026-11-20T00%3A00%3A00%20and%20asMadeRegisteredAt%20lt%202026-11-21T00%3A00%3A00", reader.log[0]["url"])


class MoreSources(unittest.TestCase):
    """The readers added in version 0.4.0. Each made-up answer follows what the official service sent in December 2026."""

    def test_mexico_reads_the_index_of_an_issue_kept_as_pictures(self):
        row = ('<tr><td><a target="_blank" href="nota_to_imagen_fs.php?codnota=%s&amp;fecha=%s&amp;cod_diario=209802">'
               '<img src="css/imagenes/icon_jpg.png" alt="Ver Imagen" /></a> </td> <td>&nbsp;&nbsp;</td> <td><p class="enlaces"> %s </p> </td></tr>')
        page = ('<a href="nota_to_imagen_fs.php?cod_diario=209802&amp;pagina=0&amp;fecha=15/12/1998"><img/></a>'
                '<td class="subtitle_azul">SECRETARIA DE HACIENDA Y CREDITO PUBLICO</td>'
                + row % ("4903359", "15/12/1998", "ACUERDO mediante el cual se revoca la autorizaci&oacute;n otorgada a Uni&oacute;n de Cr&eacute;dito")
                + row % ("4903360", "15/12/1998", "RESOLUCION por la que se revoca la concesi&oacute;n")
                + '<td class="subtitle_azul">BANCO DE MEXICO</td>' + row % ("4903381", "15/12/1998", "TIPO de cambio")
                + row % ("4903000", "14/12/1998", "NOTA de otro d&iacute;a"))
        start = "https://dof.gob.mx/index_111.php?year=1998&month=12&day=15&edicion="
        found = sources.mx_dof(FakeReader({start + "MAT": (200, page)}), "1998-12-15")
        self.assertEqual([(r["native_id"], r["issuing_body"]) for r in found],
                         [("4903359", "SECRETARIA DE HACIENDA Y CREDITO PUBLICO"), ("4903360", "SECRETARIA DE HACIENDA Y CREDITO PUBLICO"),
                          ("4903381", "BANCO DE MEXICO")])
        self.assertEqual(found[0]["title"], "ACUERDO mediante el cual se revoca la autorización otorgada a Unión de Crédito")
        self.assertEqual(found[0]["official_link"], "https://dof.gob.mx/nota_to_imagen_fs.php?codnota=4903359&fecha=15/12/1998&cod_diario=209802")
        # From 1999 a page offers each note as text and as a picture. The note is then taken once, from the text.
        both = ('<td class="subtitle_azul">SECRETARIA DE ECONOMIA</td><a href="/nota_detalle.php?codigo=4945001&amp;fecha=15/03/1999">Acuerdo</a>'
                + row % ("4945001", "15/03/1999", "Acuerdo"))
        start = "https://dof.gob.mx/index_111.php?year=1999&month=03&day=15&edicion="
        self.assertEqual(len(sources.mx_dof(FakeReader({start + "MAT": (200, both)}), "1999-03-15")), 1)

    def test_italy_reads_the_contents_page_of_the_issue_of_the_day(self):
        year = ('<a href="/gazzetta/serie_generale/caricaDettaglio?dataPubblicazioneGazzetta=2026-11-12&numeroGazzetta=264">n° 264 del 12-11-2026</a>'
                '<a href="/gazzetta/serie_generale/caricaDettaglio?dataPubblicazioneGazzetta=2026-11-13&amp;numeroGazzetta=265">n° 265 del 13-11-2026</a>')
        act = ('<span class="risultato"> <a href="/atto/serie_generale/caricaDettaglioAtto/originario?atto.dataPubblicazioneGazzetta=2026-11-13'
               '&atto.codiceRedazionale=%s&elenco30giorni=false"> <span class="data"> %s </span> </a> <a href="/atto/x"> %s (%s) '
               '<span class="riferimento"> </span> <span class="pagina">Pag. 1</span> </a> </span>')
        issue = ('<h2>Sommario</h2> <span class="rubrica"> LEGGI ED ALTRI ATTI NORMATIVI</span>'
                 + act % ("26G00227", "DECRETO-LEGGE 13 novembre 2026, n. 207", "Disposizioni urgenti per la riduzione del costo dell'energia.", "26G00227")
                 + '<span class="rubrica"> DECRETI, DELIBERE E ORDINANZE MINISTERIALI</span>'
                 '<span class="emettitore">MINISTERO DELLE IMPRESE E DEL MADE IN ITALY</span>'
                 + act % ("26A05899", "DECRETO 28 ottobre 2026", "Misure per le materie prime critiche.", "26A05899")
                 + act % ("26A05899", "DECRETO 28 ottobre 2026", "Ripetuto.", "26A05899"))
        site = "https://www.gazzettaufficiale.it/"
        reader = FakeReader({site + "ricercaArchivioCompleto/serie_generale/2026": (200, year),
                             site + "gazzetta/serie_generale/caricaDettaglio?dataPubblicazioneGazzetta=2026-11-13&numeroGazzetta=265": (200, issue)})
        found = sources.it_gazzetta(reader, "2026-11-13")
        self.assertEqual([(r["native_id"], r["type"], r["section"], r["issuing_body"]) for r in found],
                         [("26G00227", "DECRETO-LEGGE", "LEGGI ED ALTRI ATTI NORMATIVI", ""),
                          ("26A05899", "DECRETO", "DECRETI, DELIBERE E ORDINANZE MINISTERIALI", "MINISTERO DELLE IMPRESE E DEL MADE IN ITALY")])
        self.assertEqual(found[0]["title"], "Disposizioni urgenti per la riduzione del costo dell'energia.")
        self.assertEqual((found[0]["summary"], found[0]["issue"]), ("DECRETO-LEGGE 13 novembre 2026, n. 207", "n. 265"))
        self.assertEqual(found[0]["official_link"], "https://www.gazzettaufficiale.it/eli/id/2026/11/13/26G00227/sg")
        self.assertEqual(sources.it_gazzetta(reader, "2026-11-15"), [])  # a date without an issue asks for no issue page
        self.assertEqual(len(reader.log), 3)

    def test_russia_reads_the_federal_parts_and_checks_the_dates(self):
        def document(number, day, name):
            return {"eoNumber": number, "publishDateShort": day + "T00:00:00", "complexName": name, "number": "906",
                    "signatoryAuthorityId": "a1", "documentTypeId": "t1"}

        def documents(url, form):
            part = url.split("block=")[1].split("&")[0]
            if part == "president" and "Index=1" in url:
                return 200, json.dumps({"items": [document("0001202612010003", "2026-12-01", "Указ Президента Российской Федерации от 01.12.2026 № 906")],
                                        "pagesTotalCount": 2})
            if part == "president":
                return 200, json.dumps({"items": [document("0001202612020001", "2026-12-02", "Распоряжение"),
                                                  document("0001202612010003", "2026-12-01", "repeated")], "pagesTotalCount": 2})
            return 200, json.dumps({"items": [], "pagesTotalCount": 0})

        site = "http://publication.pravo.gov.ru/api/"
        reader = FakeReader({site + "SignatoryAuthorities": (200, json.dumps([{"id": "a1", "name": "Президент Российской Федерации"}])),
                             site + "DocumentTypes": (200, json.dumps([{"id": "t1", "name": "Указ"}])), site + "Documents": documents})
        found = sources.ru_pravo_range(reader, "2026-12-01", "2026-12-31")
        self.assertEqual({day: [r["native_id"] for r in records] for day, records in found.items()},
                         {"2026-12-01": ["0001202612010003"], "2026-12-02": ["0001202612020001"]})
        first = found["2026-12-01"][0]
        self.assertEqual((first["issuing_body"], first["type"], first["section"]),
                         ("Президент Российской Федерации", "Указ", "President of the Russian Federation"))
        self.assertEqual(first["official_link"], "http://publication.pravo.gov.ru/document/0001202612010003")
        self.assertTrue(any("PublishDateFrom=01.12.2026&PublishDateTo=31.12.2026&DocumentDateSearchType=1" in entry["url"] for entry in reader.log))
        # The portal answers with its newest acts when it does not understand a range. Those must not be filed under other dates.
        newest = FakeReader({site + "Documents": (200, json.dumps({"items": [document("1", "2026-12-11", "x")], "pagesTotalCount": 1}))})
        with self.assertRaises(IOError):
            sources.ru_pravo_range(newest, "2026-11-01", "2026-11-30")

    def test_japan_and_sweden_are_asked_for_a_range(self):
        def laws(url, form):
            if "offset=0" in url:
                return 200, json.dumps({"total_count": 2, "next_offset": 1, "laws": [
                    {"law_info": {"law_type": "Act", "law_id": "508AC0000000083", "law_num": "令和八年法律第八十三号", "promulgation_date": "2026-11-18"},
                     "revision_info": {"law_title": "半導体の安定供給に関する法律", "category": "産業通則"}}]})
            return 200, json.dumps({"total_count": 2, "laws": [
                {"law_info": {"law_type": "CabinetOrder", "law_id": "508CO0000000351", "law_num": "令和八年政令第三百五十一号", "promulgation_date": "2026-11-18"},
                 "current_revision_info": {"law_title": "政令"}}]})

        reader = FakeReader({"https://laws.e-gov.go.jp/api/2/laws": laws})
        found = sources.jp_laws_range(reader, "2026-01-01", "2026-12-31")
        self.assertEqual([(r["native_id"], r["type"]) for r in found["2026-11-18"]], [("508AC0000000083", "Act"), ("508CO0000000351", "Cabinet Order")])
        self.assertEqual(found["2026-11-18"][0]["official_link"], "https://laws.e-gov.go.jp/law/508AC0000000083")
        self.assertIn("materials_or_structures", marks(found["2026-11-18"][0]))
        self.assertEqual(sources.jp_laws(reader, "2026-11-18")[0]["issue"], "令和八年法律第八十三号")

        listing = {"dokumentlista": {"@sidor": "1", "dokument": [
            {"datum": "2026-11-12", "dok_id": "sfs-2026-1865", "titel": "Förordning (2026:1865) om urbant avloppsvatten", "beteckning": "2026:1865",
             "organ": "Klimat- och näringslivsdepartementet", "undertitel": ""}]}}
        reader = FakeReader({"https://data.riksdagen.se/dokumentlista/": (200, json.dumps(listing))})
        found = sources.se_sfs_range(reader, "2026-01-01", "2026-12-31")
        self.assertEqual((found["2026-11-12"][0]["native_id"], found["2026-11-12"][0]["issuing_body"]),
                         ("sfs-2026-1865", "Klimat- och näringslivsdepartementet"))
        self.assertEqual(found["2026-11-12"][0]["official_link"], "https://data.riksdagen.se/dokument/sfs-2026-1865.html")
        empty = FakeReader({"https://data.riksdagen.se/dokumentlista/": (200, json.dumps({"dokumentlista": {"@sidor": "0", "dokument": None}}))})
        self.assertEqual(sources.se_sfs_range(empty, "1801-01-01", "1801-12-31"), {})

    GERMAN_FEED = ('<rss xmlns:meta="http://recht.bund.de/rss/meta"><channel>'
                   '<item><title>Gesetz zum Markthochlauf nachhaltiger Flugkraftstoffe</title><link>https://www.recht.bund.de/eli/bund/bgbl-1/2026/368</link>'
                   '<pubDate>2026-12-08</pubDate><meta:typ>Gesetz</meta:typ><meta:initiant>Bundesministerium für Verkehr</meta:initiant>'
                   '<meta:fundstelle>BGBl. 2026 I Nr. 368 vom 08.12.2026</meta:fundstelle><meta:bgbl>I</meta:bgbl><meta:sachgebiet>Luftverkehr</meta:sachgebiet></item>'
                   '<item><title>Bekanntmachung</title><link>https://www.recht.bund.de/eli/bund/bgbl-2/2026/110</link><pubDate>2026-04-28</pubDate>'
                   '<meta:bgbl>II</meta:bgbl></item>'
                   '<item><title>Verordnung</title><link>https://www.recht.bund.de/eli/bund/bgbl-1/2026/110</link><pubDate>2026-04-27</pubDate>'
                   '<meta:bgbl>I</meta:bgbl></item></channel></rss>')

    def test_germany_reads_the_feed_and_leaves_its_oldest_date_alone(self):
        reader = FakeReader({"https://www.recht.bund.de/rss/feeds/rss_bgbl-1-2.xml": (200, self.GERMAN_FEED)})
        found = sources.de_bgbl(reader, "2026-12-08")
        self.assertEqual((found[0]["native_id"], found[0]["gazette"], found[0]["type"], found[0]["issuing_body"], found[0]["section"]),
                         ("bgbl-1/2026/368", "Bundesgesetzblatt Teil I", "Gesetz", "Bundesministerium für Verkehr", "Luftverkehr"))
        self.assertEqual(sources.de_bgbl(reader, "2026-12-09"), [])
        self.assertEqual(sources.de_bgbl(reader, "2026-04-28")[0]["gazette"], "Bundesgesetzblatt Teil II")
        for too_old in ("2026-04-27", "2025-06-01"):
            with self.assertRaises(core.NotAvailable):
                sources.de_bgbl(reader, too_old)

    def test_germany_reads_older_acts_by_their_numbers(self):
        def act(url, form):
            part, year, number = [int(piece) for piece in url.split("/bgbl-")[1].split("/")]
            dates = {(1, 2025): {1: "03.01.2025", 2: "07.01.2025", 4: "09.01.2025"}, (1, 2026): {1: "05.01.2026", 2: "30.04.2026", 3: "02.05.2026"},
                     (2, 2024): {1: "29.07.2024"}}
            day = dates.get((part, year), {}).get(number)
            if not day:
                return 404, "<title>HTTP Status 404</title>"
            return 200, ('<h1 id="headerhead">Navigation</h1><h1 id="introH"> <span>Verordnung Nummer %d</span> </h1>'
                         '<h2 class="h3"> BGBl. %d %s Nr. %d vom %s</h2>' % (number, year, "I" * part, number, day))

        reader = FakeReader({"https://www.recht.bund.de/rss/feeds/rss_bgbl-1-2.xml": (200, self.GERMAN_FEED),
                             "https://www.recht.bund.de/eli/bund/bgbl-": act})
        self.assertIsNone(sources.de_bgbl_by_number(reader, {"acts by number, before the feed"}))
        what, parts = sources.de_bgbl_by_number(reader, set())
        (first, last, by_day), = list(parts)
        self.assertEqual((first, last), ("2023-01-01", "2026-04-27"))
        self.assertEqual(sorted(by_day), ["2024-07-29", "2025-01-03", "2025-01-07", "2025-01-09", "2026-01-05"])  # the acts of the feed's time are left to the feed
        self.assertEqual((by_day["2025-01-09"][0]["native_id"], by_day["2025-01-09"][0]["title"], by_day["2024-07-29"][0]["gazette"]),
                         ("bgbl-1/2025/4", "Verordnung Nummer 4", "Bundesgesetzblatt Teil II"))

    @staticmethod
    def south_african_page(rows, last_page=7):
        row = ('<tr class="odd"> <td headers="view-title-1-table-column" class="views-field views-field-title-1"><div class="gazettetitle link-blue">'
               '<a href="/documents/notices/%s" hreflang="en">%s</a></div> <div class="gazetteheader"> <div class="gazette-result"> </div> </div>'
               '<div class="gazetteheader"> <div class="gazette-result">G 55895</div> </div> <div class="gazetteheader"> <div class="gazette-result">'
               '<h2> General Notice </h2> GeN 4319</div> </div> <div class="gazetteheader"> <div class="gazette-result">- Comment by '
               '<time datetime="2026-12-30T12:00:00Z">30 Dec 2026</time> </div> </div> </td> <td headers="view-field-gcisdoc-document-date-table-column" '
               'class="views-field views-field-field-gcisdoc-document-date"><time datetime="%sT12:00:00Z">x</time> </td> <td headers="x" '
               'class="views-field views-field-field-gcisdoc-doctype"><a href="/taxonomy/term/545" hreflang="en">Notices</a> </td> </tr>')
        return ("<table><tbody>" + "".join(row % (name, "Steel tariff: " + name, day) for name, day in rows) + "</tbody></table>"
                + '<a href="?page=%d" title="Go to last page">Last</a>' % last_page)

    def test_south_africa_finds_its_place_in_a_long_list(self):
        # Eight pages, newest first, two documents on each. Page 5 holds October 3 and October 2, 2026.
        days = ["2026-12-10", "2026-12-09", "2026-11-20", "2026-11-19", "2026-11-05", "2026-11-04", "2026-10-21", "2026-10-20",
                "2026-10-08", "2026-10-07", "2026-10-03", "2026-10-02", "2026-09-15", "2026-09-14", "2026-08-01", "2026-07-31"]

        def page(url, form):
            number = int(url.split("page=")[1])
            return 200, self.south_african_page([("n%02d" % at, days[at]) for at in (2 * number, 2 * number + 1)] if number < 8 else [])

        reader = FakeReader({"https://www.gov.za/documents/latest?page=": page})
        found = sources.za_gov_documents_range(reader, "2026-10-01", "2026-10-31")
        self.assertEqual(sorted(found), ["2026-10-02", "2026-10-03", "2026-10-07", "2026-10-08", "2026-10-20", "2026-10-21"])
        rec = found["2026-10-21"][0]
        self.assertEqual((rec["issue"], rec["section"], rec["type"], rec["summary"]), ("G 55895", "General Notice GeN 4319", "Notices", "Comment by 30 Dec 2026"))
        self.assertEqual(rec["official_link"], "https://www.gov.za/documents/notices/n06")
        self.assertLess(len(reader.log), 8)   # the place was found without reading every page
        asked = len(reader.log)
        self.assertEqual(sorted(sources.za_gov_documents_range(reader, "2026-09-01", "2026-09-30")), ["2026-09-14", "2026-09-15"])
        self.assertLessEqual(len(reader.log) - asked, 1)  # the month before starts from the pages that are already known
        self.assertEqual(sources.za_gov_documents_range(reader, "1980-01-01", "1980-01-31"), {})

    def test_kenya_lists_the_issues_of_the_day(self):
        page = ('<a href="/gazettes/2025">2025</a><a href="/akn/ke/officialGazette/2026-12-01/216/eng@2026-12-01">Kenya Gazette Vol. CXXVIII-No. 216</a>'
                '<a href="/akn/ke/officialGazette/2026-12-01/215/eng@2026-12-01">Kenya Gazette Vol. CXXVIII-No. 215</a>'
                '<a href="/akn/ke/officialGazette/2026-11-27/213/eng@2026-11-27">Kenya Gazette Vol. CXXVIII-No. 213</a>')
        older = ('<a href="/akn/ke/officialGazette/gazette/2023-12-29/271/eng@2023-12-29" data-key-link="document">Kenya Gazette Vol. CXXV-No. 271</a>'
                 '<a href="/akn/ke/officialGazette/government-gazette/2003-12-24/129/eng@2003-12-24">Kenya Gazette dated 2003-12-24 No. 129</a>')
        reader = FakeReader({"https://new.kenyalaw.org/gazettes/2026": (200, page), "https://new.kenyalaw.org/gazettes/20": (200, older)})
        self.assertEqual(sources.ke_gazette(reader, "2023-12-29")[0]["native_id"], "gazette/2023-12-29/271/eng@2023-12-29")
        self.assertEqual(sources.ke_gazette(reader, "2003-12-24")[0]["title"], "Kenya Gazette dated 2003-12-24 No. 129")
        found = sources.ke_gazette(reader, "2026-12-01")
        self.assertEqual([(r["title"], r["type"]) for r in found], [("Kenya Gazette Vol. CXXVIII-No. 216", "Whole issue"), ("Kenya Gazette Vol. CXXVIII-No. 215", "Whole issue")])
        self.assertEqual(found[0]["official_link"], "https://new.kenyalaw.org/akn/ke/officialGazette/2026-12-01/216/eng@2026-12-01")
        self.assertEqual(sources.ke_gazette(reader, "2026-12-02"), [])

    def test_tanzania_uganda_and_namibia_are_read_like_kenya(self):
        row = '<td class="cell-title"> <div class="d-flex"> <a href="%s" data-key-link="document">%s</a> <span class="saved-document-star--1"></span> </div>'
        tanzania = (row % ("/en/akn/tz/officialGazette/government-gazette/2025-11-07/655/eng@2025-11-07", "Tanzania Government Gazette dated 2025-11-07 number 655")
                    + row % ("/en/akn/tz/officialGazette/government-gazette-subsidiary-legislation/2025-11-07/44/eng@2025-11-07",
                             "Tanzania Government Gazette Subsidiary Legislation dated 2025-11-07 number 44")
                    + row % ("/en/akn/tz/officialGazette/government-gazette/2025-10-24/43/eng@2025-10-24", "Tanzania Government Gazette dated 2025-10-24 number 43")
                    + row % ("/en/akn/ke/officialGazette/2025-11-07/1/eng@2025-11-07", "An issue of another country"))
        uganda = row % ("/en/akn/ug/officialGazette/government-gazette-acts-supplement/2025-07-04/9/eng@2025-07-04", "Uganda Government Gazette Acts Supplement dated 2025-07-04 number 9")
        namibia = row % ("/akn/na/officialGazette/government-gazette/1990-12-31/133/eng@1990-12-31", "Namibia Government Gazette dated 1990-12-31 number 133")
        reader = FakeReader({"https://tanzlii.org/gazettes/2025": (200, tanzania), "https://ulii.org/gazettes/2025": (200, uganda),
                             "https://namiblii.org/gazettes/1990": (200, namibia)})
        found = sources.tz_gazette(reader, "2025-11-07")
        self.assertEqual([(r["title"], r["type"], r["government"], r["region"]) for r in found],
                         [("Tanzania Government Gazette dated 2025-11-07 number 655", "Whole issue", "Tanzania", "Sub-Saharan Africa"),
                          ("Tanzania Government Gazette Subsidiary Legislation dated 2025-11-07 number 44", "Whole issue", "Tanzania", "Sub-Saharan Africa")])
        self.assertEqual((found[0]["native_id"], found[0]["official_link"]),
                         ("government-gazette/2025-11-07/655/eng@2025-11-07", "https://tanzlii.org/en/akn/tz/officialGazette/government-gazette/2025-11-07/655/eng@2025-11-07"))
        self.assertEqual(sources.tz_gazette(reader, "2025-11-08"), [])
        self.assertEqual(sources.ug_gazette(reader, "2025-07-04")[0]["gazette"], "The Uganda Gazette")
        self.assertEqual(sources.na_gazette(reader, "1990-12-31")[0]["official_link"],
                         "https://namiblii.org/akn/na/officialGazette/government-gazette/1990-12-31/133/eng@1990-12-31")
        self.assertEqual(sources.na_gazette(reader, "1989-12-31"), [])   # a year without a list

    def test_israel_is_asked_for_a_range_of_dates_of_first_publication(self):
        def laws(url, form):
            self.assertIn("datetime'2026-01-01T00:00:00'", url)
            self.assertIn("datetime'2026-12-31T23:59:59'", url)
            if "$skip=0" in url:
                return 200, json.dumps({"odata.count": "3", "value": [
                    {"IsraelLawID": 2239473, "Name": "חוק יום הוקרה", "IsBasicLaw": False, "IsBudgetLaw": False, "PublicationDate": "2026-01-18T00:00:00", "LawValidityDesc": "תקף"},
                    {"IsraelLawID": 2239474, "Name": "חוק-יסוד", "IsBasicLaw": True, "IsBudgetLaw": False, "PublicationDate": "2026-01-18T00:00:00"}]})
            return 200, json.dumps({"odata.count": "3", "value": [
                {"IsraelLawID": 2245315, "Name": "חוק התקציב", "IsBasicLaw": False, "IsBudgetLaw": True, "PublicationDate": "2026-07-28T00:00:00"}]})

        reader = FakeReader({"https://knesset.gov.il/Odata/ParliamentInfo.svc/KNS_IsraelLaw": laws})
        found = sources.il_laws_range(reader, "2026-01-01", "2026-12-31")
        self.assertEqual(sorted(found), ["2026-01-18", "2026-07-28"])
        self.assertEqual([(r["native_id"], r["type"], r["summary"]) for r in found["2026-01-18"]], [("2239473", "Law", "תקף"), ("2239474", "Basic law", "")])
        self.assertEqual(found["2026-07-28"][0]["type"], "Budget law")
        self.assertEqual(found["2026-01-18"][0]["official_link"], "https://knesset.gov.il/Odata/ParliamentInfo.svc/KNS_IsraelLaw(2239473)")
        self.assertEqual(len(reader.log), 2)

        def other_dates(url, form):
            return 200, json.dumps({"odata.count": "1", "value": [{"IsraelLawID": 1, "Name": "x", "PublicationDate": "2026-07-28T00:00:00"}]})
        with self.assertRaises(IOError):   # a law of another date must not be filed under the range that was asked for
            sources.il_laws_range(FakeReader({"https://knesset.gov.il/": other_dates}), "1990-01-01", "1990-12-31")

    def test_hungary_lists_the_issues_of_a_month_page_by_page(self):
        row = ('<div class="journal-row"> <i class="fa fa-eye hidden-xs"></i> <a href="https://magyarkozlony.hu/dokumentumok/%s/megtekintes" title="" class="text-success hidden-xs"> '
               '<b itemprop="name">%s</b> </a> <a title="" class="text-success hidden visible-xs" href="https://magyarkozlony.hu/hivatalos-lapok/x/dokumentumok/%s/letoltes" > '
               '<b itemprop="name">%s</b> </a> </div> <div class="col-xs-3 text-lowercase text-sm"> <meta itemprop="datePublished" content="%s"> x </div>')
        first = (row % ("aa11", "Magyar Közlöny 2026. évi 183. szám", "aa11", "Magyar Közlöny 2026. évi 183. szám", "2026-11-30")
                 + row % ("bb22", "Hivatalos Értesítő 2026. évi 59. szám", "bb22", "Hivatalos Értesítő 2026. évi 59. szám", "2026-11-30")
                 + '<a href="https://magyarkozlony.hu?query=%2A&amp;year=2026&amp;month=11&amp;page=2" rel="next">x</a>')
        second = row % ("cc33", "Magyar Közlöny 2026. évi 174. szám", "cc33", "Magyar Közlöny 2026. évi 174. szám", "2026-11-20")
        reader = FakeReader({"https://magyarkozlony.hu/?query=%2A&year=2026&month=11&page=1": (200, first),
                             "https://magyarkozlony.hu/?query=%2A&year=2026&month=11&page=2": (200, second),
                             "https://magyarkozlony.hu/?query=%2A&year=2026&month=3&page=1": (200, first)})
        found = sources.hu_kozlony_range(reader, "2026-11-01", "2026-11-30")
        self.assertEqual(sorted(found), ["2026-11-20", "2026-11-30"])
        self.assertEqual([(r["gazette"], r["issue"], r["type"], r["native_id"]) for r in found["2026-11-30"]],
                         [("Magyar Közlöny", "Magyar Közlöny 2026. évi 183. szám", "Whole issue", "aa11"),
                          ("Hivatalos Értesítő", "Hivatalos Értesítő 2026. évi 59. szám", "Whole issue", "bb22")])
        self.assertEqual(found["2026-11-30"][0]["official_link"], "https://magyarkozlony.hu/dokumentumok/aa11/megtekintes")
        self.assertEqual([r["native_id"] for r in sources.hu_kozlony(reader, "2026-11-20")], ["cc33"])
        with self.assertRaises(IOError):   # the site answered with the issues of another month
            sources.hu_kozlony_range(reader, "2026-03-01", "2026-03-31")

    def test_bolivia_finds_the_issues_of_a_range_and_reads_the_laws_and_decrees_in_each(self):
        def row(issue, day):
            return ('<p class="titulo "><a href="/edicions/view/%s">Edición: %s</a></p> <div class="anuncio">Nº de Edición : <strong>%s</strong> <br /> '
                    'Tipo de Edición : <strong>Normal</strong> <br /> Fecha de Publicación : <strong>%s</strong> <br /> Gobierno : '
                    '<a href="/edicions/view/%s">X</a> </div> <a class="btn" href="/edicions/view/%s">Ir a la Edición </a>' % (issue, issue, issue, day, issue, issue))

        def norm(issue, day, heading, account, number):
            return ('<p>Publicado en edición: <strong><a href="/edicions/view/%s">%s</a></strong> | Fecha de Publicación: %s </b> | <i> Visitas: ( 1 ) </i> </p> '
                    '<h6><b> %s </b></h6> <div class="contentpaneopen"> <p align="justify"><strong>08 DE DICIEMBRE DE 2026 .- </strong>%s </div> <p></p> '
                    '<div class="card-footer"> <a href="/normas/verGratis_gob/%s">Ver Norma</a> | <a href="/normas/verGratis_gob1/%s">Descargar Word</a></div>'
                    % (issue, issue, day, heading, account, number, number))

        pages = {1: row("2141NEC", "11-12-2026") + row("2140NEC", "09-12-2026"), 2: row("2139NEC", "04-12-2026") + row("2130NEC", "19-11-2026"),
                 3: row("2100NEC", "02-09-2026") + '<span class="current">3</span>'}

        def listing(url, form):
            number = int(url.rsplit("page:", 1)[1])
            return 200, pages[min(number, 3)]

        reader = FakeReader({
            "https://www.gacetaoficialdebolivia.gob.bo/edicions/buscarEspeciales/13/page:": listing,
            "https://www.gacetaoficialdebolivia.gob.bo/edicions/view/2140NEC": (200, norm(
                "2140NEC", "2026-12-09", "Ley N° 1803", "Declara de interés nacional la construcción del Corredor Central Sur, con estructuras de acero.", "405069")
                + norm("2140NEC", "2026-12-09", "Decreto Supremo N° 5790", "Modifica el arancel de importación.", "405070")),
            "https://www.gacetaoficialdebolivia.gob.bo/edicions/view/2139NEC": (200, '<a href="/edicions/view/2139NEC">2139NEC</a> sin normas'),
            "https://www.gacetaoficialdebolivia.gob.bo/edicions/view/2141NEC": (200, "the page of another issue")})
        found = sources.bo_gaceta_range(reader, "2026-12-01", "2026-12-09")
        self.assertEqual(sorted(found), ["2026-12-04", "2026-12-09"])
        self.assertEqual([(r["title"], r["type"], r["native_id"], r["issue"]) for r in found["2026-12-09"]],
                         [("Ley N° 1803", "Ley", "405069", "Edición 2140NEC"), ("Decreto Supremo N° 5790", "Decreto Supremo", "405070", "Edición 2140NEC")])
        self.assertEqual(found["2026-12-09"][0]["official_link"], "https://www.gacetaoficialdebolivia.gob.bo/normas/verGratis_gob/405069")
        self.assertTrue(found["2026-12-09"][0]["summary"].startswith("08 DE DICIEMBRE DE 2026 .- Declara de interés nacional"))
        self.assertIn("materials_or_structures", marks(found["2026-12-09"][0]))
        self.assertIn("trade_measure", marks(found["2026-12-09"][1]))
        # An issue whose page names no law or decree is kept as a whole issue.
        self.assertEqual([(r["title"], r["type"], r["official_link"]) for r in found["2026-12-04"]],
                         [("Edición 2139NEC", "Whole issue", "https://www.gacetaoficialdebolivia.gob.bo/edicions/view/2139NEC")])
        with self.assertRaises(IOError):   # the page that came back is not the page of the issue that was asked for
            sources.bo_gaceta_range(reader, "2026-12-11", "2026-12-11")

    def test_latvia_reads_the_official_publications_of_an_issue(self):
        year = ('<a href="https://www.vestnesis.lv/laidiens/2026/1">Janvāris</a><a href="https://www.vestnesis.lv/laidiens/2026/01/05/nr/1">05.01.2026., Nr.1 (8675)</a>'
                '<a href="https://www.vestnesis.lv/laidiens/2026/01/14/nr/8">14.01.2026., Nr.8</a><a href="https://www.vestnesis.lv/laidiens/2026/01/14/nr/8A">14.01.2026., Nr.8A</a>')
        issue = ('<a href="https://www.vestnesis.lv/op/2026/238.3">10.12.2026.OP 2026/238.3Grozījumi</a>'
                 '<a href="https://www.vestnesis.lv/op/2026/1.4">OP 2026/1.4 Par alumīnija ievedmuitu <h4>Ministru kabineta rīkojums Nr. 404</h4></a>'
                 '<a href="https://www.vestnesis.lv/op/2026/1.6">OP 2026/1.6 Par tirgus dalībnieku apvienošanos <h4>Konkurences padomes lēmums Nr. 33</h4></a>'
                 '<h3>Oficiālie paziņojumi</h3><a href="https://www.vestnesis.lv/op/2026/1.IZ">Izsoles29</a><a href="https://www.vestnesis.lv/op/2026/1.MZ">Mantojumu ziņas25</a>')
        site = "https://www.vestnesis.lv/laidiens/2026"
        reader = FakeReader({site + "/01/05/nr/1": (200, issue), site + "/01/14/nr/8A": (200, ""), site + "/01/14/nr/8": (200, ""), site: (200, year)})
        found = sources.lv_vestnesis(reader, "2026-01-05")
        self.assertEqual([(r["native_id"], r["title"], r["type"]) for r in found],
                         [("2026/1.4", "Par alumīnija ievedmuitu", "Ministru kabineta rīkojums Nr. 404"),
                          ("2026/1.6", "Par tirgus dalībnieku apvienošanos", "Konkurences padomes lēmums Nr. 33")])
        self.assertEqual((found[0]["issue"], found[0]["official_link"]), ("Nr. 1", "https://www.vestnesis.lv/op/2026/1.4"))
        sources.lv_vestnesis(reader, "2026-01-14")
        self.assertEqual([entry["url"][len(site):] for entry in reader.log[-2:]], ["/01/14/nr/8", "/01/14/nr/8A"])

    def test_croatia_reads_the_list_of_a_year(self):
        item = ('<div class="searchListItem"><table><tr><td><div><!--a href="article.aspx?id=1" target="_self"--> <a href="/clanci/%s/%s.html" target="_self"> %s '
                '<span class="score" style="display:none;">0</span> </a> </div> </td><td><div class="articleLink"><a target=\'_blank\' href=\'/eli/x/pdf\'></a></div></td>'
                '<td><a href="/clanci/%s/%s.html" target="_self"> <div class="icon"></div> </a></td></tr><tr><td>'
                '<div class="official-number-and-date">%s</div></td></tr></table></div>')
        official = (item % ("sluzbeni", "2026_12_143_1798", "Odluka o davanju suglasnosti za osnivanje Slobodne zone Luka Rijeka – Škrljevo",
                            "sluzbeni", "2026_12_143_1798", "NN 143/2026, (1798), odluka, 11.12.2026.")
                    + item % ("sluzbeni", "2026_11_130_1500", "Uredba", "sluzbeni", "2026_11_130_1500", "NN 130/2026, (1500), uredba, 20.11.2026.")
                    + '<span class="page-number"><a href="/search.aspx?kategorija=1&rpp=200&str=0&qtype=3">1</a></span>')
        treaties = item % ("medunarodni", "2026_07_5_15", "Zakon o potvrđivanju Ugovora", "medunarodni", "2026_07_5_15",
                           "NN 5/2026, (15), međunarodni ugovori, zakon, 31.7.2026.")
        start = "https://narodne-novine.nn.hr/search.aspx?sortiraj=1&kategorija="
        reader = FakeReader({start + "1&godina=2026": (200, official), start + "2&godina=2026": (200, treaties)})
        found = sources.hr_narodne_novine_range(reader, "2026-12-01", "2026-12-31")
        rec = found["2026-12-11"][0]
        self.assertEqual(list(found), ["2026-12-11"])
        self.assertEqual((rec["native_id"], rec["issue"], rec["type"]), ("sluzbeni/2026_12_143_1798", "NN 143/2026", "odluka"))
        self.assertEqual((rec["official_link"], rec["document_link"]), ("https://narodne-novine.nn.hr/clanci/sluzbeni/2026_12_143_1798.html",
                                                                        "https://narodne-novine.nn.hr/eli/sluzbeni/2026/143/1798"))
        treaty = sources.hr_narodne_novine_range(reader, "2026-07-01", "2026-07-31")["2026-07-31"][0]
        self.assertEqual((treaty["gazette"], treaty["type"]), ("Narodne novine, međunarodni ugovori", "međunarodni ugovori, zakon"))

    def test_peru_fills_in_the_search_form_of_the_gazette(self):
        article = ('<article class="edicionesoficiales_articulos"> <div class="ediciones_texto"> <h4>COMERCIO EXTERIOR Y TURISMO</h4> <h5>'
                   '<a href="https://busquedas.elperuano.pe/dispositivo/NL/%s" target="_blank">DECRETO SUPREMO N&#176; 013-2026-MINCETUR</a></h5> <p> <b>Fecha: %s </b>%s </p>'
                   '<p>Decreto Supremo que aprueba derechos antidumping sobre aceros</p> </div> <div class="ediciones_botones"><a href="x/pdf">Descarga individual</a></div> </article>')

        def search(url, form):
            if form["cddesde"] == "01/12/2026":
                return 200, (article % ("2582737-3", "01/12/2026", "")
                             + article % ("2582879-1", "02/12/2026", ' <strong class="extraordinaria"> Edici&#243;n Extraordinaria </strong>')
                             + article.replace('edicionesoficiales_articulos"', 'edicionesoficiales_articulos_dig"') % ("2582900-1", "02/12/2026", ""))
            return 200, article % ("2590000-1", "11/12/2026", "")  # the newest issue, which the site sends when it does not understand the form

        reader = FakeReader({"https://diariooficial.elperuano.pe/Normas/Filtro?dateparam=": search})
        found = sources.pe_peruano_range(reader, "2026-12-01", "2026-12-31")
        self.assertEqual(reader.forms, [{"cddesde": "01/12/2026", "cdhasta": "31/12/2026"}])
        first, second = found["2026-12-01"][0], found["2026-12-02"][0]
        self.assertEqual([rec["native_id"] for rec in found["2026-12-02"]], ["NL/2582879-1", "NL/2582900-1"])  # an article with a second class name is a norm too
        self.assertEqual((first["native_id"], first["issuing_body"], first["type"], first["title"]),
                         ("NL/2582737-3", "COMERCIO EXTERIOR Y TURISMO", "DECRETO SUPREMO", "DECRETO SUPREMO N° 013-2026-MINCETUR"))
        self.assertEqual(sources.pe_peruano_range(FakeReader({"https://diariooficial.elperuano.pe/Normas/Filtro": (200, article.replace(
            "DECRETO SUPREMO N&#176; 013-2026-MINCETUR", "CONVENIO Acuerdo Confederación Suiza - República del Perú") % ("2582526-1", "01/12/2026", ""))}),
            "2026-12-01", "2026-12-01")["2026-12-01"][0]["type"], "CONVENIO")
        self.assertEqual((first["summary"], first["issue"], second["issue"]),
                         ("Decreto Supremo que aprueba derechos antidumping sobre aceros", "", "Edición extraordinaria"))
        self.assertEqual(marks(first), ["trade_measure", "materials_or_structures"])
        with self.assertRaises(IOError):
            sources.pe_peruano_range(reader, "2026-11-01", "2026-11-30")

    def test_austria_reads_its_older_gazettes_page_by_page(self):
        def reference(identifier, day, extra):
            return {"Data": {"Metadaten": {"Technisch": {"ID": identifier, "Organ": "BKA (Bundeskanzleramt)"},
                                           "Allgemein": {"DokumentUrl": "https://ogd.ris.bka.gv.at/Dokument.wxe?Dokumentnummer=" + identifier.strip()},
                                           "Bundesrecht": dict({"Titel": "Bundesgesetz über Stahl"}, **extra(day))},
                             "Dokumentliste": {"ContentReference": {"Urls": {"ContentUrl": [{"DataType": "Pdf", "Url": "https://ogd.ris.bka.gv.at/x.pdf"}]}}}
                             if identifier.startswith("2003") else ""}}

        def modern(day):
            return {"Kurztitel": "146. Bundesgesetz", "BgblPdf": {"Kundmachungsdatum": day, "Bgblnummer": "146/2003", "Teil": "Teil1", "Typ": "Bundesgesetz"}}

        def old(day):
            return {"BgblAlt": {"Kundmachungsdatum": day, "Fundstelle": "92/1892", "Stueck": "33", "Typ": "Verordnung ",
                                "Kundmachungsorgan": "Reichsgesetzblatt für die im Reichsrate vertretenen Königreiche und Länder",
                                "AlexUrl": "http://alex.onb.ac.at/cgi-content/alex?aid=rgb&datum=18920004&seite=00000522"}}

        def pages(url, form):
            part, page = url.split("Applikation=")[1].split("&")[0], int(url.split("Seitennummer=")[1])
            found = {("BgblPdf", 1): [reference("2003_146_1", "2003-12-30", modern)], ("BgblPdf", 2): [reference("1945_1_0", "1945-05-01", modern)],
                     ("BgblAlt", 1): [reference("rgb1892_0092_00522 ", "1892-06-28", old)]}.get((part, page), [])
            return 200, json.dumps({"OgdSearchResult": {"OgdDocumentResults": {"Hits": {"@pageSize": "100", "#text": "150" if part == "BgblPdf" else "1"},
                                                                               "OgdDocumentReference": found}}})

        reader = FakeReader({"https://data.bka.gv.at/ris/api/v2.6/Bundesrecht": pages})
        what, parts = sources.at_bgbl_1945_to_2003(reader, set())
        (first, last, by_day), = list(parts)
        self.assertEqual((what, first, last, len(reader.log)), ("BgblPdf", "1945-05-01", "2003-12-30", 2))
        rec = by_day["2003-12-30"][0]
        self.assertEqual((rec["issue"], rec["section"], rec["type"], rec["document_link"]), ("146/2003", "Teil1", "Bundesgesetz", "https://ogd.ris.bka.gv.at/x.pdf"))
        self.assertIn("materials_or_structures", marks(rec))
        self.assertIsNone(sources.at_bgbl_1945_to_2003(reader, {"BgblPdf"}))
        what, parts = sources.at_bgbl_1848_to_1940(reader, {"BgblPdf"})
        rec = list(parts)[0][2]["1892-06-28"][0]
        self.assertEqual((rec["native_id"], rec["gazette"][:17], rec["section"], rec["type"]), ("rgb1892_0092_00522", "Reichsgesetzblatt", "Stück 33", "Verordnung"))
        self.assertTrue(rec["document_link"].startswith("http://alex.onb.ac.at/"))

    def test_france_reads_every_issue_from_the_one_large_file(self):
        def issue(day, text):
            return ('<JO><META><META_SPEC><META_CONTENEUR><TITRE>JORF du %s</TITRE><DATE_PUBLI>%s</DATE_PUBLI></META_CONTENEUR></META_SPEC></META>'
                    '<STRUCTURE_TXT><TM><TITRE_TM>Décrets, arrêtés, circulaires</TITRE_TM><TM><TITRE_TM>Ministère de l\'économie</TITRE_TM>'
                    '<LIEN_TXT idtxt="%s" titretxt="Arrêté relatif aux semi-conducteurs"/></TM></TM></STRUCTURE_TXT></JO>' % (day, day, text))

        files = {"jorf/global/conteneur/JORFCONT000000000001.xml": issue("1869-01-01", "JORFTEXT000000000011"),
                 "jorf/global/conteneur/JORFCONT000000000002.xml": issue("1989-07-14", "JORFTEXT000000000012"),
                 "jorf/global/texte/version/JORFTEXT000000000011.xml": "<TEXTE_VERSION><META><NATURE>ARRETE</NATURE></META></TEXTE_VERSION>",
                 "jorf/global/article/JORFARTI000000000099.xml": "<ARTICLE/>"}
        for number, day in enumerate(["1990-01-%02d" % date for date in range(2, 5)] + ["1991-01-%02d" % date for date in range(2, 6)] + ["1992-03-01"]):
            files["jorf/global/conteneur/JORFCONT0000000001%02d.xml" % number] = issue(day, "JORFTEXT0000000001%02d" % number)
        folder = '<a href="Freemium_jorf_global_20261108-140000.tar.gz">x</a> <a href="JORF_20261108-210452.tar.gz">y</a>'
        reader = FakeReader({sources.JORF_FOLDER + "Freemium": (200, tar_of(files)), sources.JORF_FOLDER: (200, folder)})
        what, parts = sources.fr_jorf_large_file(reader, {"Freemium_jorf_global_20261108-140000.tar.gz"})  # an earlier reading is done again
        parts = list(parts)
        self.assertEqual(what, "Freemium_jorf_global_20261108-140000.tar.gz, read as whole issues since 1990 and as some of the texts before 1990")
        self.assertIsNone(sources.fr_jorf_large_file(reader, {what}))  # the large file is taken in once
        # Before 1990 the file holds only some texts, and a part of that time says so. From 1990 it holds whole issues.
        older = "some of the texts that were published before 1990"
        self.assertEqual([(part[0], part[1], len(part[2])) + tuple(part[3:]) for part in parts],
                         [("1869-01-01", "1869-12-31", 1, older), ("1989-01-01", "1989-12-31", 1, older), ("1990-01-01", "1990-12-31", 3),
                          ("1991-01-01", "1991-12-31", 4), ("1992-01-01", "1992-03-01", 1)])
        rec = parts[0][2]["1869-01-01"][0]
        self.assertEqual((rec["type"], rec["issuing_body"], rec["issue"]), ("ARRETE", "Ministère de l'économie", "JORF du 1869-01-01"))


class Marks(unittest.TestCase):
    def mark(self, title, region="Europe", kind=""):
        return marks({"title": title, "summary": "", "type": kind, "region": region})

    def test_marks(self):
        self.assertIn("materials_or_structures", self.mark("Derecho antidumping sobre aceros planos"))
        self.assertIn("trade_measure", self.mark("Derecho antidumping sobre aceros planos"))
        self.assertIn("names_the_united_states", self.mark("Acuerdo con los Estados Unidos de América"))
        self.assertNotIn("names_the_united_states", self.mark("Tratado entre la República de Colombia y los Estados Unidos Mexicanos"))
        self.assertIn("names_a_us_state", self.mark("Importación de aves de Texas"))
        self.assertNotIn("names_a_us_state", self.mark("Gobierno del Estado de Baja California"))
        self.assertNotIn("materials_or_structures", self.mark("Zarządzenie w sprawie instalacji"))
        self.assertEqual(self.mark("United States tariff on steel", region="United States"), ["trade_measure", "materials_or_structures"])
        self.assertEqual(self.mark("Nombramiento de un notario"), [])

    def test_new_york_is_not_counted_where_an_agreement_was_made(self):
        self.assertEqual(self.mark("Acuerdo con la Entidad de las Naciones Unidas, hecho en Nueva York el 3 de mayo"), [])
        self.assertEqual(self.mark("Convention done at New York on 3 May"), [])
        self.assertEqual(self.mark("Convenio con la Universidad de Nueva York"), ["names_a_us_state"])

    def test_the_type_line_is_read_too(self):
        self.assertEqual(self.mark("Independent Electricity System Operator", kind="Application to export electricity to the United States"),
                         ["names_the_united_states"])
        self.assertEqual(self.mark("Paperboard cups — Decision", kind="Special Import Measures Act"), ["trade_measure"])

    def test_italian_russian_japanese_and_swedish_words(self):
        self.assertEqual(self.mark("Misure per le materie prime critiche e i dazi sull'acciaio"), ["trade_measure", "materials_or_structures"])
        self.assertEqual(self.mark("Об утверждении ставок вывозных таможенных пошлин на алюминий и о космической деятельности"),
                         ["trade_measure", "materials_or_structures", "aerospace"])
        self.assertIn("names_the_united_states", self.mark("О Соглашении между Правительством Российской Федерации и Правительством США"))
        self.assertNotIn("materials_or_structures", self.mark("О Чрезвычайном и Полномочном После Российской Федерации в Германия"))
        self.assertEqual(self.mark("半導体及び人工衛星に係る輸出貿易管理令の一部を改正する政令"), ["trade_measure", "materials_or_structures", "aerospace"])
        self.assertEqual(self.mark("Förordning om exportkontroll av halvledare och rymdverksamhet"), ["trade_measure", "materials_or_structures", "aerospace"])
        self.assertNotIn("aerospace", self.mark("Förordning om urbant avloppsvatten"))

    def test_german_and_french_words(self):
        self.assertEqual(self.mark("Verordnung über Halbleiter und Raumfahrt"), ["materials_or_structures", "aerospace"])
        self.assertEqual(self.mark("Décret relatif aux semi-conducteurs et aux contingents tarifaires"), ["trade_measure", "materials_or_structures"])


class Collecting(unittest.TestCase):
    """The collector is given made-up sources and writes into a folder that is thrown away."""

    def setUp(self):
        self.saved = dict(collect.SOURCES)
        self.folder = tempfile.TemporaryDirectory()
        self.out = self.folder.name

    def tearDown(self):
        collect.SOURCES.clear()
        collect.SOURCES.update(self.saved)
        self.folder.cleanup()

    def use(self, **readers):
        collect.SOURCES.clear()
        collect.SOURCES.update({name: (function, name.upper(), "Gazette of " + name) for name, function in readers.items()})

    def manifest(self, source, month):
        with open(os.path.join(self.out, source, month[:4], month[5:7], "manifest.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def test_dates_are_written_by_source_year_and_month_with_hashes(self):
        def works(reader, day):
            return [core.record(source="works", title="Steel tariff", region="Europe", issue_date=day),
                    core.record(source="works", title="A notary is named", region="Europe", issue_date=day)]

        def breaks(reader, day):
            raise IOError("no answer")

        def refuses(reader, day):
            raise core.Refused("robots.txt does not allow /x")

        def is_too_old(reader, day):
            raise core.NotAvailable("the service starts later")

        self.use(works=works, breaks=breaks, refuses=refuses, is_too_old=is_too_old)
        collect.main(["--dates", "2026-11-20,2026-12-01", "--out", self.out, "--delay", "0"])
        day = self.manifest("works", "2026-11")["days"]["2026-11-20"]
        path = os.path.join(self.out, "works", "2026", "11", "2026-11-20.jsonl.gz")
        with open(path, "rb") as handle:
            self.assertEqual(day["file_sha256"], core.sha256(handle.read()))
        records = store.read_records(path)
        self.assertEqual(day["content_sha256"], core.sha256(store.as_lines(records)))
        self.assertEqual((day["status"], day["items"], day["marked"]), ("collected", 2, 1))
        self.assertEqual(records[0]["marks"], ["trade_measure", "materials_or_structures"])
        self.assertTrue(os.path.exists(os.path.join(self.out, "works", "2026", "12", "2026-12-01.jsonl.gz")))
        with open(os.path.join(self.out, "works", "2026", "11", "selected.jsonl"), encoding="utf-8") as handle:
            self.assertEqual([json.loads(line)["title"] for line in handle], ["Steel tariff"])
        self.assertEqual(self.manifest("breaks", "2026-11")["days"]["2026-11-20"]["status"], "failed")
        self.assertEqual(self.manifest("refuses", "2026-11")["days"]["2026-11-20"]["status"], "refused")
        self.assertEqual(self.manifest("is_too_old", "2026-11")["days"]["2026-11-20"]["status"], "not available")

    def test_the_same_content_always_packs_to_the_same_bytes(self):
        content = store.as_lines([core.record(source="x", title="A title")])
        self.assertEqual(store.pack(content), store.pack(content))

    def test_a_repeated_collection_rewrites_nothing_and_never_loses_an_earlier_one(self):
        answers = {"titles": ["Steel tariff"]}

        def one(reader, day):
            if answers["titles"] is None:
                raise IOError("no answer")
            return [core.record(source="one", title=title, region="Europe", issue_date=day) for title in answers["titles"]]

        self.use(one=one)
        arguments = ["--dates", "2026-11-20", "--out", self.out, "--delay", "0"]
        collect.main(arguments)
        path = os.path.join(self.out, "one", "2026", "11", "manifest.json")
        with open(path, "rb") as handle:
            first_bytes = handle.read()
        first = self.manifest("one", "2026-11")["days"]["2026-11-20"]
        collect.main(arguments)
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), first_bytes)  # the same issue again changes no file
        for missing in ([], None):  # no items found, then a failure
            answers["titles"] = missing
            collect.main(arguments)
            kept = self.manifest("one", "2026-11")["days"]["2026-11-20"]
            self.assertEqual((kept["status"], kept["items"], kept["file_sha256"]), ("collected", 1, first["file_sha256"]))
            self.assertEqual(kept["last_attempt"]["status"], "no items found" if missing == [] else "failed")
        answers["titles"] = ["Steel tariff", "A second notice"]
        collect.main(arguments)
        self.assertEqual(self.manifest("one", "2026-11")["days"]["2026-11-20"]["items"], 2)

    def test_the_walk_back_goes_newest_first_skips_finished_dates_and_stops_at_the_plan(self):
        asked = []

        def daily(reader, day):
            asked.append(day)
            return [core.record(source="daily", title="Notice of " + day, issue_date=day)] if day[8:] in ("01", "15") else []

        self.use(daily=daily)
        reader = FakeReader({})
        reason = collect.backfill("daily", self.out, reader, "2026-09", "2026-11-03")
        self.assertEqual(reason, "every month back to 2026-09 is finished")
        self.assertEqual(asked[:4], ["2026-11-01", "2026-11-02", "2026-11-03", "2026-10-01"])
        self.assertEqual(len(asked), 3 + 31 + 30)
        self.assertEqual(self.manifest("daily", "2026-10")["days"]["2026-10-15"]["items"], 1)
        self.assertEqual(self.manifest("daily", "2026-10")["days"]["2026-10-16"]["status"], "no items found")
        del asked[:]
        collect.backfill("daily", self.out, reader, "2026-09", "2026-11-04")  # one day later, only the new date is asked for
        self.assertEqual(asked, ["2026-11-04"])

    def test_the_walk_back_stops_when_time_is_used_up_and_carries_on_later(self):
        def daily(reader, day):
            return [core.record(source="daily", title="Notice", issue_date=day)]

        self.use(daily=daily)
        reason = collect.backfill("daily", self.out, FakeReader({}), "2026-01", "2026-11-03", deadline=1)
        self.assertEqual(reason, "the time for this run was used up in 2026-11")
        self.assertFalse(os.path.exists(os.path.join(self.out, "daily")))
        collect.backfill("daily", self.out, FakeReader({}), "2026-10", "2026-11-03")
        self.assertEqual(len(self.manifest("daily", "2026-10")["days"]), 31)

    def test_dates_that_failed_before_do_not_end_a_run(self):
        """Spain's service answers a few dates with an error every time. Tried again, they must not stop the walk."""
        broken = {"2026-%02d-05" % month for month in range(2, 11)}  # one date in each of nine months

        def daily(reader, day):
            if day in broken:
                raise IOError("the service answered with status 500")
            return [core.record(source="daily", title="Notice", issue_date=day)]

        self.use(daily=daily)
        reason = collect.backfill("daily", self.out, FakeReader({}), "2026-01", "2026-11-03")
        self.assertEqual(reason, "every month back to 2026-01 is finished")  # failures with good dates between them
        reason = collect.backfill("daily", self.out, FakeReader({}), "2026-01", "2026-11-03")
        self.assertEqual(reason, "every month back to 2026-01 is finished")  # nine failures and nothing between them
        self.assertEqual(self.manifest("daily", "2026-02")["days"]["2026-02-05"]["attempts"], 2)

        def down(reader, day):
            raise IOError("the service answered with status 503")

        self.use(down=down)
        reason = collect.backfill("down", self.out, FakeReader({}), "2026-01", "2026-11-03")
        self.assertEqual(reason, "the service failed 8 times in a row in 2026-10, so this run stopped")

    def test_the_walk_back_stops_by_itself_where_the_service_has_nothing_older(self):
        def began_in_june(reader, day):
            return [core.record(source="began_in_june", title="Notice", issue_date=day)] if day >= "2026-06-01" else []

        def keeps_three_weeks(reader, day):
            if day < "2026-11-08":
                raise core.NotAvailable("the folder holds daily files from 2026-11-08 onwards")
            return [core.record(source="keeps_three_weeks", title="Notice", issue_date=day)]

        def refuses(reader, day):
            raise core.Refused("robots.txt answered with status 403")

        def is_down(reader, day):
            raise IOError("no answer")

        def is_busy(reader, day):
            raise core.Busy("the site asked the collector to slow down (status 429)")

        self.use(began_in_june=began_in_june, keeps_three_weeks=keeps_three_weeks, refuses=refuses, is_down=is_down, is_busy=is_busy)
        self.assertIn("asked the collector to slow down in 2026-11", collect.backfill("is_busy", self.out, FakeReader({}), "2000-01", "2026-11-20"))
        self.assertEqual(list(self.manifest("is_busy", "2026-11")["days"].values())[0]["status"], "postponed")
        self.assertFalse(store.Month(self.out, "is_busy", "2026-11").is_finished("2026-11-01"))
        reader = FakeReader({})
        self.assertIn("6 months in a row had no issue, ending with 2025-12", collect.backfill("began_in_june", self.out, reader, "2000-01", "2026-11-20"))
        self.assertEqual(collect.backfill("keeps_three_weeks", self.out, reader, "2000-01", "2026-11-20"),
                         "the service does not offer 2026-10 or anything older")
        self.assertEqual(self.manifest("keeps_three_weeks", "2026-11")["days"]["2026-11-07"]["status"], "not available")
        self.assertIn("refuses automated readers", collect.backfill("refuses", self.out, reader, "2000-01", "2026-11-20"))
        self.assertFalse(os.path.exists(os.path.join(self.out, "refuses", "2026", "10")))
        self.assertIn("failed 8 times in a row", collect.backfill("is_down", self.out, reader, "2000-01", "2026-11-20"))
        for _ in range(2):  # a failed date is tried three times in all, and then it counts as finished
            collect.backfill("is_down", self.out, reader, "2000-01", "2026-11-20")
        self.assertEqual(self.manifest("is_down", "2026-11")["days"]["2026-11-01"]["attempts"], 3)
        self.assertTrue(store.Month(self.out, "is_down", "2026-11").is_finished("2026-11-01"))
        box = store.Month(self.out, "is_down", "2026-11")
        box.days["2026-11-01"]["note"] = "OSError: could not read https://example.gov/x (TimeoutError: timed out)"
        self.assertFalse(box.is_finished("2026-11-01"))  # a site that did not answer says nothing about the date

    def test_the_walk_back_asks_for_a_range_where_a_source_offers_one(self):
        asked = {"ranges": [], "days": []}

        def by_range(reader, first, last):
            asked["ranges"].append((first, last))
            if first < "2026-07-01":
                raise IOError("the answer was not the table that was asked for")
            return {"2026-10-05": [core.record(source="ranged", title="Steel tariff", region="Europe", issue_date="2026-10-05")],
                    "2026-11-02": [core.record(source="ranged", title="A notice", issue_date="2026-11-02")]}

        def by_day(reader, day):
            asked["days"].append(day)
            return [core.record(source="ranged", title="Notice of " + day, issue_date=day)] if day.endswith("-01") else []

        self.use(ranged=by_day)
        saved = dict(collect.RANGES)
        collect.RANGES.clear()
        collect.RANGES["ranged"] = (by_range, 6)
        try:
            reason = collect.backfill("ranged", self.out, FakeReader({}), "2026-06", "2026-11-20")
        finally:
            collect.RANGES.clear()
            collect.RANGES.update(saved)
        self.assertEqual(reason, "every month back to 2026-06 is finished")
        self.assertEqual(asked["ranges"], [("2026-07-01", "2026-11-20"), ("2026-01-01", "2026-06-30")])  # one question for five months
        self.assertEqual(len(asked["days"]), 30)  # the range for June did not work, so each date of June was asked for
        october = self.manifest("ranged", "2026-10")
        self.assertEqual((october["days"]["2026-10-05"]["items"], october["days"]["2026-10-05"]["marked"]), (1, 1))
        self.assertEqual(october["days"]["2026-10-06"]["status"], "no items found")
        self.assertEqual([(r["first"], r["last"]) for r in october["range_requests"]], [("2026-07-01", "2026-11-20")])
        self.assertEqual(self.manifest("ranged", "2026-06")["days"]["2026-06-01"]["items"], 1)
        self.assertEqual(collect.block_of("2026-11", 12, "2026-12-04"), ("2026-01-01", "2026-12-04"))
        self.assertEqual(collect.block_of("2025-02", 1, "2026-12-04"), ("2025-02-01", "2025-02-28"))
        self.assertEqual(collect.block_of("2025-12", 6, "2026-12-04"), ("2025-07-01", "2025-12-31"))

    def test_a_month_collected_date_by_date_is_collected_once_more_where_the_range_finds_more(self):
        def by_day(reader, day):
            return [core.record(source="more", title="First act", issue_date=day)] if day == "2026-11-02" else []

        def by_range(reader, first, last):
            return {"2026-11-02": [core.record(source="more", title="First act", issue_date="2026-11-02"),
                                   core.record(source="more", title="An act the date missed", issue_date="2026-11-02")],
                    "2026-11-03": [core.record(source="more", title="Another act", issue_date="2026-11-03")]}

        self.use(more=by_day)
        collect.backfill("more", self.out, FakeReader({}), "2026-11", "2026-11-20")
        self.assertEqual(self.manifest("more", "2026-11")["days"]["2026-11-02"]["items"], 1)
        saved, saved_again = dict(collect.RANGES), dict(collect.COLLECT_AGAIN_BY_RANGE_FROM)
        collect.RANGES["more"] = (by_range, 1)
        collect.COLLECT_AGAIN_BY_RANGE_FROM["more"] = "2026-11"
        try:
            collect.backfill("more", self.out, FakeReader({}), "2026-11", "2026-11-20")
            month = self.manifest("more", "2026-11")
            self.assertEqual((month["days"]["2026-11-02"]["items"], month["days"]["2026-11-03"]["items"]), (2, 1))
            self.assertEqual(len(month["range_requests"]), 1)
            path = os.path.join(self.out, "more", "2026", "11", "manifest.json")
            with open(path, "rb") as handle:
                before = handle.read()
            collect.backfill("more", self.out, FakeReader({}), "2026-11", "2026-11-20")  # it is done once, not on every run
            with open(path, "rb") as handle:
                self.assertEqual(handle.read(), before)
        finally:
            for target, values in ((collect.RANGES, saved), (collect.COLLECT_AGAIN_BY_RANGE_FROM, saved_again)):
                target.clear()
                target.update(values)

    def test_the_index_counts_the_collection_and_checks_every_hash(self):
        def works(reader, day):
            return [core.record(source="works", title="Steel tariff", region="Europe", issue_date=day)]

        self.use(works=works)
        collect.main(["--dates", "2026-11-20,2026-11-21", "--out", self.out, "--delay", "0"])
        self.assertEqual(index.main(["--out", self.out, "--check"]), 0)
        with open(os.path.join(self.out, "coverage.csv"), encoding="utf-8") as handle:
            self.assertEqual(handle.read().splitlines()[1], "works,WORKS,Gazette of works,2026-11,2,0,0,0,0,0,2,2")
        with open(os.path.join(self.out, "SHA256SUMS"), encoding="utf-8") as handle:
            sums = handle.read().splitlines()
        path = os.path.join(self.out, "works", "2026", "11", "2026-11-20.jsonl.gz")
        with open(path, "rb") as handle:
            self.assertEqual(sums[0], "%s  %s" % (core.sha256(handle.read()), path.replace(os.sep, "/")))
        with open(os.path.join(self.out, "STATUS.md"), encoding="utf-8") as handle:
            self.assertIn("**2 records** from 1 governments, on 2 collected dates", handle.read())
        with open(path, "wb") as handle:  # a file that was changed after it was collected is found
            handle.write(store.pack(b'{"title": "changed"}\n'))
        self.assertEqual(index.main(["--out", self.out, "--check"]), 1)

    def test_the_plan_file_and_bad_dates(self):
        path = os.path.join(self.out, "plan.txt")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("# a note\noldest=1994-01  # the first year of the Federal Register's service\n")
        self.assertEqual(collect.read_plan(path), {"oldest": "1994-01"})
        self.assertEqual(collect.month_before("2026-01"), "2025-12")
        self.assertEqual(collect.days_of("2026-02", "2026-02-03"), ["2026-02-01", "2026-02-02", "2026-02-03"])
        self.assertEqual(len(collect.days_of("2024-02", "2026-12-31")), 29)
        for bad in ("2026-13-40", "20261120", "2026-11-20; rm -rf /"):
            with self.assertRaises((SystemExit, ValueError)):
                collect.parse_days(bad)

    def test_the_plan_may_name_another_oldest_month_for_one_source(self):
        asked = {"old": [], "young": []}
        self.use(old=lambda reader, day: asked["old"].append(day) or [], young=lambda reader, day: asked["young"].append(day) or [])
        path = os.path.join(self.out, "plan.txt")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("oldest=2026-11\noldest.old=2026-09\n")
        collect.main(["--backfill", "--plan", path, "--out", self.out])
        self.assertEqual(min(asked["old"])[:7], "2026-09")
        self.assertEqual(min(asked["young"])[:7], "2026-11")

    def test_a_large_file_is_taken_in_once_and_fills_every_date_of_its_span(self):
        calls = []

        def large_file(reader, done):
            calls.append(set(done))
            if "everything.tar.gz" in done:
                return None
            reader.log.append({"url": "https://example.gov/everything.tar.gz", "status": 200, "bytes": 5, "sha256": "x", "fetched_at": "t"})
            return "everything.tar.gz", iter([("2025-11-29", "2025-11-30", {"2025-11-30": [core.record(source="filed", title="An older issue", issue_date="2025-11-30")]},
                                               "some of the texts of November"),
                                              ("2025-12-30", "2025-12-31", {"2025-12-30": [core.record(source="filed", title="Steel", issue_date="2025-12-30")]}),
                                              ("2026-01-01", "2026-01-03", {"2026-01-02": [core.record(source="filed", title="A", issue_date="2026-01-02"),
                                                                                           core.record(source="filed", title="B", issue_date="2026-01-02")]})])

        def daily(reader, day):
            raise core.NotAvailable("the folder holds daily files from 2026-11-08 onwards")

        self.use(filed=daily)
        saved = dict(collect.BULK)
        collect.BULK["filed"] = (large_file,)
        try:
            reader = FakeReader({})
            box = collect.open_month(self.out, "filed", "2026-01")
            box.record("2026-01-02", {"status": "not available", "note": "too old for the daily files", "records": None, "requests": []})
            box.save()
            collect.bulk_fill("filed", self.out, reader)
            collect.bulk_fill("filed", self.out, reader)
        finally:
            collect.BULK.clear()
            collect.BULK.update(saved)
        self.assertEqual(calls, [set(), {"everything.tar.gz"}])
        january = self.manifest("filed", "2026-01")["days"]
        self.assertEqual({day: entry["status"] for day, entry in january.items()},
                         {"2026-01-01": "no items found", "2026-01-02": "collected", "2026-01-03": "no items found"})
        self.assertEqual((january["2026-01-02"]["items"], january["2026-01-02"]["requests"]),
                         (2, [{"taken_in_from": "everything.tar.gz", "described_in": "bulk.json"}]))
        self.assertEqual(self.manifest("filed", "2025-12")["days"]["2025-12-30"]["marked"], 1)
        self.assertEqual(sorted(self.manifest("filed", "2025-12")["days"]), ["2025-12-30", "2025-12-31"])
        # Where the file holds only some texts of a time, a date without records is not available, and a date with records says so in a note.
        self.assertEqual({day: (entry["status"], entry["note"]) for day, entry in self.manifest("filed", "2025-11")["days"].items()},
                         {"2025-11-29": ("not available", "what was taken in holds only some of the texts of November, and nothing of this date"),
                          "2025-11-30": ("collected", "what was taken in holds only some of the texts of November")})
        self.assertNotIn("note", self.manifest("filed", "2025-12")["days"]["2025-12-30"])
        with open(os.path.join(self.out, "filed", "bulk.json"), encoding="utf-8") as handle:
            taken, = json.load(handle)
        self.assertEqual((taken["what"], taken["first"], taken["last"], taken["dates_with_an_issue"], taken["records"]),
                         ("everything.tar.gz", "2025-11-29", "2026-01-03", 3, 4))
        self.assertEqual(taken["requests"][0]["url"], "https://example.gov/everything.tar.gz")
        self.assertEqual(index.check(index.load(self.out))[2], [])

    def test_a_second_reading_of_a_large_file_corrects_what_an_earlier_reading_wrote(self):
        """An earlier reading wrote "no items found" for dates that the file does not hold. A corrected reading
        writes "not available" for them and adds a note to the dates it holds in part, without rewriting any file of records."""
        reading = {"limits": ()}

        def fill(reader, done):
            what = "everything.tar.gz" + (", read again" if reading["limits"] else "")
            if what in done:
                return None
            return what, iter([("1989-12-30", "1989-12-31", {"1989-12-30": [core.record(source="filed", title="A decree", issue_date="1989-12-30")]}) + reading["limits"]])

        self.use(filed=lambda reader, day: [])
        saved = dict(collect.BULK)
        collect.BULK.clear()
        collect.BULK["filed"] = (fill,)
        try:
            collect.bulk_fill("filed", self.out, FakeReader({}))
            first = self.manifest("filed", "1989-12")["days"]
            self.assertEqual((first["1989-12-30"]["status"], first["1989-12-31"]["status"]), ("collected", "no items found"))
            reading["limits"] = ("some of the texts of that time",)
            collect.bulk_fill("filed", self.out, FakeReader({}))
        finally:
            collect.BULK.clear()
            collect.BULK.update(saved)
        second = self.manifest("filed", "1989-12")["days"]
        self.assertEqual((second["1989-12-31"]["status"], second["1989-12-31"]["note"]),
                         ("not available", "what was taken in holds only some of the texts of that time, and nothing of this date"))
        self.assertEqual(second["1989-12-30"]["note"], "what was taken in holds only some of the texts of that time")
        self.assertEqual((second["1989-12-30"]["file_sha256"], second["1989-12-30"]["collected_at"]),
                         (first["1989-12-30"]["file_sha256"], first["1989-12-30"]["collected_at"]))
        with open(os.path.join(self.out, "filed", "bulk.json"), encoding="utf-8") as handle:
            self.assertEqual([entry["what"] for entry in json.load(handle)], ["everything.tar.gz", "everything.tar.gz, read again"])

    def test_a_large_file_that_cannot_be_read_is_tried_again_on_the_next_run(self):
        def broken(reader, done):
            raise IOError("the service answered with status 503")

        self.use(filed=lambda reader, day: [])
        saved = dict(collect.BULK)
        collect.BULK["filed"] = (broken,)
        try:
            collect.bulk_fill("filed", self.out, FakeReader({}))
        finally:
            collect.BULK.clear()
            collect.BULK.update(saved)
        self.assertFalse(os.path.exists(os.path.join(self.out, "filed", "bulk.json")))

    def test_a_date_of_a_service_that_lists_acts_late_is_asked_again_until_it_has_settled(self):
        listed = {"2026-10-30": ["Early act"]}
        asked = []

        def late(reader, day):
            asked.append(day)
            return [core.record(source="late", title=title, issue_date=day) for title in listed.get(day, [])]

        self.use(late=late)
        saved, clock = dict(collect.DAYS_TO_SETTLE), store.now
        collect.DAYS_TO_SETTLE["late"] = 10
        try:
            reader = FakeReader({})
            store.now = lambda: "2026-11-04T06:00:00Z"
            collect.backfill("late", self.out, reader, "2026-10", "2026-11-03")
            self.assertEqual(self.manifest("late", "2026-10")["days"]["2026-10-30"]["items"], 1)
            del asked[:]
            listed["2026-10-30"].append("An act that the service listed a week later")
            listed["2026-10-20"] = ["An act that would have been listed after its date had settled"]
            store.now = lambda: "2026-11-11T06:00:00Z"  # a week later
            collect.backfill("late", self.out, reader, "2026-10", "2026-11-10")
            # Dates up to October 25 were asked for ten days or more after they passed. The later dates are asked for again.
            self.assertEqual(min(asked), "2026-10-26")
            days = self.manifest("late", "2026-10")["days"]
            self.assertEqual((days["2026-10-30"]["items"], days["2026-10-20"]["status"]), (2, "no items found"))
            self.assertIn("settled_at", days["2026-10-28"])       # asked for again on November 11, which is after November 7
            self.assertNotIn("settled_at", days["2026-10-20"])    # it had settled the first time, so nothing is added
            del asked[:]
            store.now = lambda: "2026-11-12T06:00:00Z"
            collect.backfill("late", self.out, reader, "2026-10", "2026-11-11")
            self.assertEqual(min(asked), "2026-11-02")  # November 1 settles on November 11, and it was asked for on that day
        finally:
            store.now = clock
            collect.DAYS_TO_SETTLE.clear()
            collect.DAYS_TO_SETTLE.update(saved)

    def test_dates_that_an_older_reader_finished_wrongly_are_asked_for_once_more(self):
        answers = {}
        asked = []

        def reader_of_today(reader, day):
            asked.append(day)
            return [core.record(source="fixed", title=title, issue_date=day) for title in answers.get(day, [])]

        self.use(fixed=reader_of_today)
        box = collect.open_month(self.out, "fixed", "2026-10")
        for day in ("2026-10-01", "2026-10-02", "2026-10-03"):
            box.record(day, {"status": "no items found", "note": "", "records": None, "requests": [], "collector_version": "0.3.0"})
        box.save()
        answers["2026-10-02"] = ["A note that the older reader could not read"]
        saved = dict(collect.ASK_AGAIN_BEFORE)
        collect.ASK_AGAIN_BEFORE["fixed"] = ("2026-10-02", core.VERSION)
        try:
            collect.backfill("fixed", self.out, FakeReader({}), "2026-10", "2026-10-03")
            self.assertEqual(asked, ["2026-10-01", "2026-10-02"])
            days = self.manifest("fixed", "2026-10")["days"]
            self.assertEqual((days["2026-10-01"]["asked_again_with"], days["2026-10-02"]["status"], days["2026-10-03"]["collector_version"]),
                             (core.VERSION, "collected", "0.3.0"))
            del asked[:]
            collect.backfill("fixed", self.out, FakeReader({}), "2026-10", "2026-10-03")
            self.assertEqual(asked, [])  # once is enough
        finally:
            collect.ASK_AGAIN_BEFORE.clear()
            collect.ASK_AGAIN_BEFORE.update(saved)

    def test_every_source_is_listed_once_with_what_the_walk_needs(self):
        self.assertEqual(len(collect.SOURCES), 33)
        for name in list(collect.RANGES) + list(collect.BULK) + list(collect.DAYS_TO_SETTLE) + list(collect.ASK_AGAIN_BEFORE) \
                + list(collect.EMPTY_MONTHS_THAT_END_THE_WALK_FOR):
            self.assertIn(name, collect.SOURCES)
        self.assertEqual(len({reader for reader, government, gazette in collect.SOURCES.values()}), 33)


if __name__ == "__main__":
    unittest.main()
