"""Checks that run without the internet. Each source reader is given a small made-up answer."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sgore import collect, core, sources  # noqa: E402
from sgore.select import marks  # noqa: E402


class FakeReader:
    """Answers each address from a table instead of the internet."""

    def __init__(self, answers):
        self.answers = answers
        self.log = []

    def get(self, url, headers=None):
        for start, answer in self.answers.items():
            if url.startswith(start):
                status, body = answer
                body = body if isinstance(body, bytes) else body.encode("utf-8")
                self.log.append({"url": url, "status": status, "bytes": len(body), "sha256": core.sha256(body), "fetched_at": "t"})
                return status, body
        return 404, b""


class Records(unittest.TestCase):
    def test_hash_covers_the_content_fields_only(self):
        one = core.record(source="x", title="A  title\nwith space")
        two = core.record(source="x", title="A title with space")
        self.assertEqual(one["record_sha256"], two["record_sha256"])
        self.assertNotEqual(one["record_sha256"], core.record(source="x", title="Another")["record_sha256"])
        with self.assertRaises(KeyError):
            core.record(nonsense="x")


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

    def test_missing_robots_file_sets_no_limit(self):
        self.assertEqual(self.reader(404, "").get("https://example.gov/x")[0], 200)

    def test_forbidden_or_broken_robots_file_refuses_the_site(self):
        for status in (403, 503):
            with self.assertRaises(core.Refused):
                self.reader(status, "").get("https://example.gov/x")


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
                           {"ELI": "DU/2026/11", "promulgation": "2026-11-23", "title": "Inna"}]}
        found = sources.pl_journals(FakeReader({"https://api.sejm.gov.pl/eli/acts/": (200, json.dumps(items))}), "2026-11-20")
        self.assertEqual([r["native_id"] for r in found], ["DU/2026/10", "DU/2026/10"])  # once for each journal in this made-up answer
        self.assertEqual(found[0]["official_link"], "https://dziennikustaw.gov.pl/DU/2026/10")

    def test_united_kingdom_feed(self):
        feed = ('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:ukm="http://www.legislation.gov.uk/namespaces/metadata">'
                '<entry><id>http://www.legislation.gov.uk/id/uksi/2026/1200</id><title>The Example Regulations 2026</title>'
                '<link rel="self" href="http://www.legislation.gov.uk/id/uksi/2026/1200"/>'
                '<link href="http://www.legislation.gov.uk/uksi/2026/1200/made"/>'
                '<ukm:DocumentMainType Value="UnitedKingdomStatutoryInstrument"/><summary>About steel.</summary></entry></feed>')
        found = sources.uk_legislation(FakeReader({"https://www.legislation.gov.uk/new/": (200, feed)}), "2026-11-20")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["official_link"], "http://www.legislation.gov.uk/uksi/2026/1200/made")
        self.assertEqual(found[0]["type"], "UnitedKingdomStatutoryInstrument")

    def test_canada_keeps_links_inside_the_issue(self):
        page = ('<h2>Commissions</h2><a href="commis-eng.html#cs1">Heavy plate</a><a href="index-fra.html">Français</a>'
                '<a href="https://www.canada.ca/">Canada.ca</a><a href="commis-eng.html#cs1">Heavy plate</a>')
        reader = FakeReader({"https://gazette.gc.ca/rp-pr/p1/": (200, page)})
        found = sources.ca_gazette(reader, "2026-11-21")
        self.assertEqual([(r["title"], r["section"], r["native_id"]) for r in found], [("Heavy plate", "Commissions", "commis-eng.html#cs1")])

    def test_mexico_reads_note_links(self):
        page = ('<td class="subtitle_azul">SECRETARIA DE ECONOMIA</td>'
                '<a href="/nota_detalle.php?codigo=5804508&fecha=20/11/2026">Acuerdo por el que se da a conocer la Decisión No. 11</a>'
                '<a href="/nota_detalle.php?codigo=5804508&fecha=20/11/2026">Acuerdo repetido</a><a href="/index.php">Inicio</a>')
        found = sources.mx_dof(FakeReader({"https://www.dof.gob.mx/index_111.php": (200, page)}), "2026-11-20")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["native_id"], "5804508")
        self.assertEqual(found[0]["issuing_body"], "SECRETARIA DE ECONOMIA")

    def test_brazil_reads_the_list_inside_the_page(self):
        page = '<html><script id="params" type="application/json">%s</script></html>' % json.dumps({"jsonArray": [
            {"title": "RESOLUÇÃO GECEX Nº 983", "urlTitle": "resolucao-gecex-n-983", "artType": "Resolução", "pubName": "DO1",
             "hierarchyStr": "Ministério do Desenvolvimento/Câmara de Comércio Exterior", "editionNumber": "220", "content": "dióxido de titânio"}]})
        found = sources.br_dou(FakeReader({"https://www.in.gov.br/leiturajornal": (200, page)}), "2026-11-13")
        self.assertEqual(found[0]["official_link"], "https://www.in.gov.br/web/dou/-/resolucao-gecex-n-983")
        with self.assertRaises(IOError):
            sources.br_dou(FakeReader({"https://www.in.gov.br/leiturajornal": (200, "<html></html>")}), "2026-11-13")

    def test_european_union_rows(self):
        rows = {"results": {"bindings": [{"celex": {"value": "32026R2560"}, "title": {"value": "Commission Implementing Regulation"}},
                                         {"celex": {"value": "32026R2560"}, "title": {"value": "Repeated"}}]}}
        found = sources.eu_official_journal(FakeReader({"https://publications.europa.eu/": (200, json.dumps(rows))}), "2026-11-20")
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0]["official_link"].endswith("CELEX:32026R2560"))


class Marks(unittest.TestCase):
    def mark(self, title, region="Europe"):
        return marks({"title": title, "summary": "", "region": region})

    def test_marks(self):
        self.assertIn("materials_or_structures", self.mark("Derecho antidumping sobre aceros planos"))
        self.assertIn("trade_measure", self.mark("Derecho antidumping sobre aceros planos"))
        self.assertIn("names_the_united_states", self.mark("Acuerdo con los Estados Unidos de América"))
        self.assertIn("names_a_us_state", self.mark("Importación de aves de Texas"))
        self.assertNotIn("names_a_us_state", self.mark("Gobierno del Estado de Baja California"))
        self.assertNotIn("materials_or_structures", self.mark("Zarządzenie w sprawie instalacji"))
        self.assertEqual(self.mark("United States tariff on steel", region="United States"), ["trade_measure", "materials_or_structures"])
        self.assertEqual(self.mark("Nombramiento de un notario"), [])


class Collecting(unittest.TestCase):
    def test_a_day_is_written_with_hashes_and_a_failed_source_does_not_stop_the_rest(self):
        def works(reader, day):
            return [core.record(source="works", title="Steel tariff", region="Europe", issue_date=day)]

        def breaks(reader, day):
            raise IOError("no answer")

        def refuses(reader, day):
            raise core.Refused("robots.txt does not allow /x")

        saved = dict(collect.SOURCES)
        collect.SOURCES.clear()
        collect.SOURCES.update({"works": (works, "A", "Gazette A"), "breaks": (breaks, "B", "Gazette B"), "refuses": (refuses, "C", "Gazette C")})
        try:
            with tempfile.TemporaryDirectory() as out:
                collect.main(["--dates", "2026-11-20", "--out", out, "--delay", "0"])
                with open(os.path.join(out, "2026-11-20", "manifest.json"), encoding="utf-8") as handle:
                    manifest = json.load(handle)
                statuses = {name: entry["status"] for name, entry in manifest["sources"].items()}
                self.assertEqual(statuses, {"works": "collected", "breaks": "failed", "refuses": "refused"})
                with open(os.path.join(out, "2026-11-20", "works.jsonl"), "rb") as handle:
                    self.assertEqual(manifest["sources"]["works"]["file_sha256"], core.sha256(handle.read()))
                self.assertEqual(manifest["selected"], 1)
                with open(os.path.join(out, "summary.csv"), encoding="utf-8") as handle:
                    self.assertEqual(len(handle.read().strip().splitlines()), 4)
        finally:
            collect.SOURCES.clear()
            collect.SOURCES.update(saved)

    def test_bad_dates_are_rejected(self):
        for bad in ("2026-13-40", "20261120", "2026-11-20; rm -rf /"):
            with self.assertRaises((SystemExit, ValueError)):
                collect.parse_days(bad)


if __name__ == "__main__":
    unittest.main()
