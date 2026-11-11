"""Tests against a stand-in for LexITanon (tests/fake_server.py): python -m unittest discover -s tests"""
import io
import json
import os
import socket
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import fake_server  # noqa: E402

import lexitanon  # noqa: E402
from lexitanon import cli  # noqa: E402


class ClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.state, cls.url = fake_server.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.state.busy_next = 0
        self.state.licence_ok = True
        self.lx = lexitanon.Client(self.url, retries=3, max_wait=0.1)
        self.tmp = Path(tempfile.mkdtemp())

    def test_url_gets_api_path(self):
        self.assertEqual(lexitanon.Client("http://server:8471/").api, "http://server:8471/api/v1")
        self.assertEqual(lexitanon.Client("http://server:8471/api/v1").api, "http://server:8471/api/v1")

    def test_info_and_groups(self):
        self.assertEqual(self.lx.info()["version"], "0.2.2")
        self.assertIn("personen", [g.id for g in self.lx.groups()])
        self.assertTrue(self.lx.ready())

    def test_redact_text(self):
        r = self.lx.redact_text("Max Mustermann, geboren am 3. Mai 1980, wohnt in Berlin.")
        self.assertEqual(r.redacted, "[NAME], geboren am [DATUM], wohnt in [ORT].")
        self.assertEqual([f.group for f in r.findings], ["personen", "datum", "orte"])
        self.assertEqual(r.findings[0].original, "Max Mustermann")
        self.assertEqual(r.count_by_group(), {"personen": 1, "datum": 1, "orte": 1})

    def test_options_are_sent(self):
        r = self.lx.redact_text("Max Mustermann wohnt in Berlin.", groups=["personen"], replacement="block")
        self.assertEqual(r.redacted, "██████████████ wohnt in Berlin.")
        sent = json.loads(self.state.requests[-1]["body"])
        self.assertEqual(sent, {"text": "Max Mustermann wohnt in Berlin.", "groups": ["personen"], "replacement": "block"})
        with self.assertRaises(ValueError):
            self.lx.redact_text("x", replacement="schwarz")

    def test_numbering_and_dates(self):
        r = self.lx.redact_text("Max Mustermann, 3. Mai 1980", numbering=True, dates="shift", date_shift_days=-14)
        self.assertEqual(json.loads(self.state.requests[-1]["body"]),
                         {"text": "Max Mustermann, 3. Mai 1980", "numbering": True, "dates": "shift", "date_shift_days": -14})
        self.assertEqual(r.redacted, "[NAME_1], 10. Mai 1980")
        self.assertEqual(r.date_shift_days, -14)
        self.lx.redact_text("Berlin", dates="replace")
        self.assertEqual(json.loads(self.state.requests[-1]["body"]), {"text": "Berlin"})
        for kwargs in ({"numbering": True, "replacement": "block"}, {"dates": "heute"}, {"date_shift_days": 7},
                       {"dates": "shift", "date_shift_days": 0}, {"dates": "shift", "date_shift_days": 4000}):
            with self.assertRaises(ValueError, msg=kwargs):
                self.lx.redact_text("x", **kwargs)
        src = self.tmp / "a.txt"
        src.write_text("Max Mustermann, 3. Mai 1980", encoding="utf-8")
        r = self.lx.redact_file(src, self.tmp / "a_out.txt", "txt", dates="shift")
        self.assertEqual(r.date_shift_days, 7, "from the status of the job")
        self.assertEqual((self.tmp / "a_out.txt").read_text(encoding="utf-8"), "[NAME], 10. Mai 1980")

    def test_errors_carry_code_and_message(self):
        with self.assertRaises(lexitanon.BadRequest) as cm:
            self.lx.redact_text("x", groups=["nope"])
        self.assertEqual(cm.exception.code, "bad_options")
        self.assertIn("nope", cm.exception.message)
        self.state.licence_ok = False
        with self.assertRaises(lexitanon.LicenceRequired):
            self.lx.redact_text("x")
        self.assertFalse(self.lx.ready())

    def test_busy_is_retried(self):
        self.state.busy_next = 2
        self.assertEqual(self.lx.redact_text("Berlin").redacted, "[ORT]")
        self.state.busy_next = 10
        with self.assertRaises(lexitanon.Busy) as cm:
            self.lx.redact_text("Berlin")
        self.assertEqual(cm.exception.retry_after, 0)

    def test_connection_failed(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with self.assertRaises(lexitanon.ConnectionFailed):
            lexitanon.Client(f"http://127.0.0.1:{port}", timeout=2).info()

    def test_file_job(self):
        src = self.tmp / "Urteil Müller.txt"
        src.write_text("Max Mustermann wohnt in Berlin.", encoding="utf-8")
        out = self.tmp / "out.pdf"
        r = self.lx.redact_file(src, out)
        self.assertEqual(r.redacted, "[NAME] wohnt in [ORT].")
        self.assertTrue(out.read_bytes().startswith(b"%PDF"))
        self.assertEqual(self.state.jobs, {}, "the job is deleted on the server")
        name = [q for q in self.state.requests if q["path"] == "/api/v1/jobs"][-1]["body"]
        self.assertIn("filename*=UTF-8''Urteil%20M%C3%BCller.txt".encode(), name)

    def test_job_by_hand(self):
        job = self.lx.submit(b"Max Mustermann", filename="a.txt", groups=["personen"], replacement="block")
        st = job.wait(timeout=10, poll=0.01)
        self.assertEqual(st.status, "done")
        self.assertEqual(job.result("txt").decode(), "██████████████")
        job.delete()
        with self.assertRaises(lexitanon.NotFound):
            job.status()

    def test_failed_job(self):
        scan = self.tmp / "scan.txt"
        scan.write_text("KEINE-TEXTEBENE", encoding="utf-8")   # the stand-in fails like a scanned PDF
        with self.assertRaises(lexitanon.JobFailed) as cm:
            self.lx.redact_file(scan)
        self.assertEqual(cm.exception.code, "no_text_layer")

    def test_cli_text_and_folder(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.main(["--url", self.url, "text", "Max Mustermann aus Berlin"]), 0)
        self.assertEqual(buf.getvalue().strip(), "[NAME] aus [ORT]")
        inp, outp = self.tmp / "eingang", self.tmp / "ausgang"
        inp.mkdir()
        for i in range(3):
            (inp / f"akte{i}.txt").write_text(f"Max Mustermann {i}", encoding="utf-8")
        (inp / "notiz.docx").write_bytes(b"ignored")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["--url", self.url, "folder", str(inp), str(outp), "--txt", "--block"]), 0)
        self.assertEqual(sorted(p.name for p in outp.iterdir()),
                         ["akte0_geschwaerzt.txt", "akte1_geschwaerzt.txt", "akte2_geschwaerzt.txt"])


@unittest.skipUnless(os.environ.get("LEXITANON_URL"), "LEXITANON_URL not set (a real LexITanon server)")
class RealServerTest(unittest.TestCase):
    """against a real LexITanon (Server edition): LEXITANON_URL=http://host:8471 python -m unittest discover -s tests"""

    def test_text_and_pdf(self):
        lx = lexitanon.Client()
        self.assertTrue(lx.ready(), lx.info().get("license"))
        r = lx.redact_text("Max Mustermann, geboren am 3. Mai 1980, wohnt Hauptstraße 5, 10115 Berlin.")
        self.assertIn("[NAME]", r.redacted)
        self.assertNotIn("Mustermann", r.redacted)
        sample = Path(__file__).resolve().parents[1] / "examples" / "beispiel.txt"
        with tempfile.TemporaryDirectory() as d:
            res = lx.redact_file(sample, Path(d) / "out.pdf")
            self.assertTrue((Path(d) / "out.pdf").read_bytes().startswith(b"%PDF"))
            self.assertGreater(len(res.findings), 5)


if __name__ == "__main__":
    unittest.main()
