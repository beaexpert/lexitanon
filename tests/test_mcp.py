"""Tests of the MCP server (lexitanon-mcp) over stdio against the stand-in for LexITanon (tests/fake_server.py):
python -m unittest discover -s tests"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from queue import Queue

sys.path.insert(0, str(Path(__file__).resolve().parent))
SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

import fake_server  # noqa: E402

from lexitanon import mcp  # noqa: E402
from lexitanon.models import Finding, Result  # noqa: E402

TEXT = "Max Mustermann, geboren am 3. Mai 1980, wohnt in Berlin."


class McpProcess:
    """lexitanon-mcp as a child process; every line on its stdout must be a JSON-RPC message"""

    def __init__(self, url, extra_env=None, cwd=None):
        env = dict(os.environ, LEXITANON_URL=url, PYTHONPATH=str(SRC), LEXITANON_MCP_LOG="info",
                   PYTHONIOENCODING="ascii")    # the protocol must not depend on the console encoding
        env.pop("LEXITANON_MCP_ORDNER", None)
        env.update(extra_env or {})
        self.p = subprocess.Popen([sys.executable, "-m", "lexitanon.mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=env, cwd=cwd)
        self.messages: "Queue" = Queue()
        self.raw_lines = []
        self.stderr = b""
        self.next_id = 0
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read(self):
        for line in self.p.stdout:
            self.raw_lines.append(line)
            self.messages.put(json.loads(line.decode("utf-8")))   # fails the test thread if not JSON

    def _read_err(self):
        self.stderr = self.p.stderr.read()

    def send_raw(self, data: bytes):
        self.p.stdin.write(data)
        self.p.stdin.flush()

    def send(self, msg):
        self.send_raw(json.dumps(msg, ensure_ascii=False).encode("utf-8") + b"\n")

    def receive(self, timeout=20):
        return self.messages.get(timeout=timeout)

    def request(self, method, params=None, notifications=None):
        self.next_id += 1
        rid = self.next_id
        msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        while True:
            m = self.receive()
            if m.get("id") == rid and "method" not in m:
                return m
            if notifications is not None:
                notifications.append(m)

    def initialize(self, version="2025-06-18"):
        r = self.request("initialize", {"protocolVersion": version, "capabilities": {},
                                        "clientInfo": {"name": "test", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return r

    def call(self, name, arguments=None, **params):
        p = {"name": name, "arguments": arguments if arguments is not None else {}, **params}
        return self.request("tools/call", p)

    def close(self):
        if self.p.stdin and not self.p.stdin.closed:
            self.p.stdin.close()
        code = self.p.wait(timeout=20)
        self.p.stdout.close()
        self.p.stderr.close()
        return code


class McpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.state, cls.url = fake_server.start()
        cls.mcp = McpProcess(cls.url)
        cls.init = cls.mcp.initialize()

    @classmethod
    def tearDownClass(cls):
        cls.exit_code = cls.mcp.close()
        cls.srv.shutdown()
        assert cls.exit_code == 0, cls.mcp.stderr

    def setUp(self):
        self.state.busy_next = 0
        self.state.licence_ok = True
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def last_body(self, path):
        return [q for q in self.state.requests if q["path"] == path][-1]["body"]

    # ------------------------------------------------------------------ protocol
    def test_initialize(self):
        r = self.init["result"]
        self.assertEqual(r["protocolVersion"], "2025-06-18")
        self.assertEqual(r["serverInfo"]["name"], "lexitanon-mcp")
        self.assertEqual(r["serverInfo"]["version"], mcp.__version__)
        self.assertEqual(r["capabilities"], {"tools": {"listChanged": False}})
        self.assertIn("datei_pseudonymisieren", r["instructions"])

    def test_protocol_versions(self):
        for wanted, answer in (("2024-11-05", "2024-11-05"), ("2025-03-26", "2025-03-26"),
                               ("2025-11-25", "2025-11-25"), ("2099-01-01", mcp.PROTOCOL_VERSIONS[0]),
                               (None, mcp.PROTOCOL_VERSIONS[0])):
            p = McpProcess(self.url)
            try:
                r = p.request("initialize", {"protocolVersion": wanted, "capabilities": {}})
                self.assertEqual(r["result"]["protocolVersion"], answer)
                out = p.call("pseudonymisieren_text", {"text": "Berlin"})["result"]
                self.assertEqual(out["content"][0]["text"], "[ORT]")
                self.assertEqual("structuredContent" in out, answer >= "2025-06-18", wanted)
            finally:
                self.assertEqual(p.close(), 0)

    def test_ping_and_unknown_method(self):
        self.assertEqual(self.mcp.request("ping")["result"], {})
        r = self.mcp.request("resources/list")
        self.assertEqual(r["error"]["code"], -32601)

    def test_invalid_messages(self):
        self.mcp.send_raw(b"{kein json\n")
        self.assertEqual(self.mcp.receive(), {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
        self.mcp.send({"id": 77, "method": "ping"})                            # no jsonrpc
        r = self.mcp.receive()
        self.assertEqual((r["id"], r["error"]["code"]), (77, -32600))
        self.mcp.send({"jsonrpc": "2.0", "id": 78, "method": "tools/list", "params": [1]})
        r = self.mcp.receive()
        self.assertEqual((r["id"], r["error"]["code"]), (78, -32602))
        self.mcp.send({"jsonrpc": "2.0", "method": "notifications/unbekannt"})  # notifications get no answer
        self.mcp.send_raw(b"\n")
        self.assertEqual(self.mcp.request("ping")["result"], {})

    def test_batch(self):
        self.mcp.send([{"jsonrpc": "2.0", "id": "a", "method": "ping"},
                       {"jsonrpc": "2.0", "method": "notifications/initialized"},
                       {"jsonrpc": "2.0", "id": "b", "method": "tools/call",
                        "params": {"name": "pseudonymisieren_text", "arguments": {"text": "Berlin"}}}])
        r = self.mcp.receive()
        self.assertIsInstance(r, list)
        self.assertEqual([x["id"] for x in r], ["a", "b"])
        self.assertEqual(r[1]["result"]["content"][0]["text"], "[ORT]")

    def test_tools_list(self):
        tools = self.mcp.request("tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools],
                         ["pseudonymisieren_text", "datei_pseudonymisieren", "kategorien", "server_info"])
        for t in tools:
            self.assertEqual(t["inputSchema"]["type"], "object")
            self.assertFalse(t["inputSchema"]["additionalProperties"])
            self.assertTrue(t["description"])
            self.assertNotIn("\u2013", json.dumps(t, ensure_ascii=False))
        self.assertEqual(tools[0]["inputSchema"]["required"], ["text"])
        self.assertEqual(tools[1]["inputSchema"]["required"], ["datei"])
        for name in ("replacement", "groups", "numbering", "dates", "date_shift_days"):
            self.assertIn(name, tools[0]["inputSchema"]["properties"])
            self.assertIn(name, tools[1]["inputSchema"]["properties"])

    def test_unknown_tool(self):
        r = self.mcp.call("originale_zeigen")
        self.assertEqual(r["error"]["code"], -32602)
        r = self.mcp.request("tools/call", {"name": "kategorien", "arguments": "x"})
        self.assertEqual(r["error"]["code"], -32602)

    # ------------------------------------------------------------------ pseudonymisieren_text
    def test_text(self):
        before = len(self.mcp.raw_lines)
        r = self.mcp.call("pseudonymisieren_text", {"text": TEXT})["result"]
        self.assertFalse(r["isError"])
        self.assertEqual(r["content"][0]["text"], "[NAME], geboren am [DATUM], wohnt in [ORT].")
        s = r["structuredContent"]
        self.assertEqual(s["ersetzt"], 3)
        self.assertEqual(s["je_kategorie"], {"datum": 1, "orte": 1, "personen": 1})
        self.assertEqual(s["art"], "Pseudonymisierung")
        self.assertNotIn("fundstellen", s)
        self.assertIn('"ersetzt": 3', r["content"][1]["text"])
        answer = b"".join(self.mcp.raw_lines[before:]).decode("utf-8")
        for original in ("Max Mustermann", "Mustermann", "3. Mai 1980", "Berlin"):
            self.assertNotIn(original, answer, "an original value went back to the AI client")

    def test_text_findings_without_originals(self):
        r = self.mcp.call("pseudonymisieren_text", {"text": TEXT, "fundstellen": True, "numbering": True})["result"]
        text = r["content"][0]["text"]
        self.assertEqual(text, "[NAME_1], geboren am [DATUM_1], wohnt in [ORT_1].")
        f = r["structuredContent"]["fundstellen"]
        self.assertEqual([x["kategorie"] for x in f], ["personen", "datum", "orte"])
        for x in f:
            self.assertEqual(set(x), {"kategorie", "ersatz", "start", "ende"})
            self.assertEqual(text[x["start"]:x["ende"]], x["ersatz"])
        self.assertNotIn("Mustermann", json.dumps(r, ensure_ascii=False))

    def test_text_options_are_sent(self):
        r = self.mcp.call("pseudonymisieren_text", {"text": TEXT, "groups": ["personen", "datum"], "numbering": True,
                                                    "dates": "shift", "date_shift_days": 21})["result"]
        self.assertFalse(r["isError"], r)
        self.assertEqual(json.loads(self.last_body("/api/v1/redact-text")),
                         {"text": TEXT, "groups": ["personen", "datum"], "numbering": True, "dates": "shift",
                          "date_shift_days": 21})
        self.assertEqual(r["content"][0]["text"], "[NAME_1], geboren am 10. Mai 1980, wohnt in Berlin.")
        self.assertEqual(r["structuredContent"]["date_shift_days"], 21)
        r = self.mcp.call("pseudonymisieren_text", {"text": TEXT, "replacement": "block", "dates": "month"})["result"]
        self.assertEqual(r["content"][0]["text"], "██████████████, geboren am Mai 1980, wohnt in ██████.")
        self.assertEqual(r["structuredContent"]["art"], "Schwärzung")
        self.assertEqual(r["structuredContent"]["hinweise"], ["1 Datumsangabe ohne genauen Tag wurde wie bisher ersetzt."])

    def test_text_bad_arguments(self):
        cases = [({}, "Pflichtangabe fehlt: text"),
                 ({"text": ""}, "darf nicht leer"),
                 ({"text": 5}, "erwartet Text"),
                 ({"text": "x", "replacement": "schwarz"}, "erlaubt sind label, block"),
                 ({"text": "x", "farbe": "rot"}, "Unbekannte Angabe: farbe"),
                 ({"text": "x", "groups": "personen"}, "groups: erwartet Liste"),
                 ({"text": "x", "numbering": "ja"}, "true oder false"),
                 ({"text": "x", "numbering": True, "replacement": "block"}, "nicht mit der Schwärzung"),
                 ({"text": "x", "date_shift_days": 3}, "nur mit dates shift"),
                 ({"text": "x", "dates": "shift", "date_shift_days": 0}, "nicht 0"),
                 ({"text": "x", "dates": "shift", "date_shift_days": 99999}, "-3650 bis 3650"),
                 ({"text": "x", "groups": ["nope"]}, "Unbekannte Gruppe in groups: nope")]   # the server's message
        for args, message in cases:
            r = self.mcp.call("pseudonymisieren_text", args)
            self.assertNotIn("error", r, args)
            self.assertTrue(r["result"]["isError"], args)
            self.assertIn(message, r["result"]["content"][0]["text"], args)

    def test_server_errors_are_tool_errors(self):
        self.state.licence_ok = False
        r = self.mcp.call("pseudonymisieren_text", {"text": "Berlin"})["result"]
        self.assertTrue(r["isError"])
        self.assertIn("nicht aktiviert", r["content"][0]["text"])
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        p = McpProcess(f"http://127.0.0.1:{port}")
        try:
            p.initialize()
            r = p.call("server_info")["result"]
            self.assertTrue(r["isError"])
            self.assertIn("LEXITANON_URL", r["content"][0]["text"])
        finally:
            self.assertEqual(p.close(), 0)

    # ------------------------------------------------------------------ datei_pseudonymisieren
    def test_file_default_output(self):
        src = self.tmp / "Urteil Müller.txt"
        src.write_text("Max Mustermann wohnt in Berlin.", encoding="utf-8")
        r = self.mcp.call("datei_pseudonymisieren", {"datei": str(src)})["result"]
        self.assertFalse(r["isError"], r)
        out = self.tmp / "Urteil Müller_pseudonymisiert.txt"
        self.assertEqual(out.read_text(encoding="utf-8"), "[NAME] wohnt in [ORT].")
        s = r["structuredContent"]
        self.assertEqual((s["ausgabe"], s["format"], s["ersetzt"], s["seiten"]), (str(out), "txt", 2, 1))
        self.assertNotIn("text", s)
        self.assertEqual(len(r["content"]), 2)
        self.assertNotIn("Mustermann", json.dumps(r, ensure_ascii=False))
        self.assertEqual(self.state.jobs, {}, "the job is deleted on the server")
        self.assertEqual(src.read_text(encoding="utf-8"), "Max Mustermann wohnt in Berlin.")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["Urteil Müller.txt", "Urteil Müller_pseudonymisiert.txt"])

    def test_file_options_pdf_and_text(self):
        src = self.tmp / "akte.txt"
        src.write_text(TEXT, encoding="utf-8")
        r = self.mcp.call("datei_pseudonymisieren", {"datei": str(src), "replacement": "block", "format": "pdf",
                                                     "dates": "shift", "text_zurueckgeben": True})["result"]
        self.assertFalse(r["isError"], r)
        out = self.tmp / "akte_geschwaerzt.pdf"
        self.assertTrue(out.read_bytes().startswith(b"%PDF"))
        self.assertNotIn("date_shift_days", r["structuredContent"], "a random shift is not given to the AI model")
        self.assertNotIn("date_shift_days", json.dumps(r))
        self.assertEqual(r["content"][2]["text"], "██████████████, geboren am 10. Mai 1980, wohnt in ██████.")
        self.assertEqual(r["structuredContent"]["text"], r["content"][2]["text"])
        opts = json.loads(self.last_body("/api/v1/jobs").split(b'name="options"\r\n\r\n')[1].split(b"\r\n")[0])
        self.assertEqual(opts, {"replacement": "block", "dates": "shift"})

    def test_file_output_rules(self):
        src = self.tmp / "akte.txt"
        src.write_text("Max Mustermann", encoding="utf-8")
        (self.tmp / "scan.docx").write_bytes(b"x")
        cases = [({"datei": str(src), "ausgabe": str(src)}, "nicht überschrieben"),
                 ({"datei": str(src), "ausgabe": str(self.tmp / "." / "akte.txt")}, "nicht überschrieben"),
                 ({"datei": str(self.tmp / "fehlt.pdf")}, "gibt es nicht"),
                 ({"datei": str(self.tmp / "scan.docx")}, "nur PDF- und Textdateien"),
                 ({"datei": "https://example.com/a.pdf"}, "nur lokale Dateipfade"),
                 ({"datei": str(src), "ausgabe": str(self.tmp / "x.docx")}, "Endung muss .pdf oder .txt"),
                 ({"datei": str(src), "ausgabe": str(self.tmp / "x.txt"), "format": "pdf"}, "passt nicht zu format"),
                 ({"datei": str(src), "ausgabe": str(self.tmp / "nix" / "x.txt")}, "gibt es nicht"),
                 ({"datei": str(src), "format": "docx"}, "erlaubt sind pdf, txt")]
        for args, message in cases:
            r = self.mcp.call("datei_pseudonymisieren", args)["result"]
            self.assertTrue(r["isError"], args)
            self.assertIn(message, r["content"][0]["text"], args)
        self.assertEqual(src.read_text(encoding="utf-8"), "Max Mustermann")
        out = self.tmp / "ergebnis.txt"
        out.write_text("alt", encoding="utf-8")
        r = self.mcp.call("datei_pseudonymisieren", {"datei": str(src), "ausgabe": str(out)})["result"]
        self.assertTrue(r["isError"])
        self.assertIn("ueberschreiben", r["content"][0]["text"])
        self.assertEqual(out.read_text(encoding="utf-8"), "alt")
        r = self.mcp.call("datei_pseudonymisieren", {"datei": str(src), "ausgabe": str(out), "ueberschreiben": True})["result"]
        self.assertFalse(r["isError"], r)
        self.assertEqual(out.read_text(encoding="utf-8"), "[NAME]")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["akte.txt", "ergebnis.txt", "scan.docx"])

    def test_file_failed_job(self):
        scan = self.tmp / "scan.txt"
        scan.write_text("KEINE-TEXTEBENE", encoding="utf-8")   # the stand-in fails like a scanned PDF
        r = self.mcp.call("datei_pseudonymisieren", {"datei": str(scan)})["result"]
        self.assertTrue(r["isError"])
        self.assertIn("keine Textebene", r["content"][0]["text"])
        self.assertFalse((self.tmp / "scan_pseudonymisiert.txt").exists())
        self.assertEqual(self.state.jobs, {})

    def test_file_progress(self):
        src = self.tmp / "akte.txt"
        src.write_text("Berlin", encoding="utf-8")
        notes = []
        r = self.mcp.request("tools/call", {"name": "datei_pseudonymisieren", "arguments": {"datei": str(src)},
                                            "_meta": {"progressToken": "p1"}}, notifications=notes)
        self.assertFalse(r["result"]["isError"])
        progress = [n["params"] for n in notes if n.get("method") == "notifications/progress"]
        self.assertGreaterEqual(len(progress), 1)
        self.assertEqual({p["progressToken"] for p in progress}, {"p1"})
        self.assertEqual([p["progress"] for p in progress], list(range(1, len(progress) + 1)))

    def test_file_cancelled(self):
        src = self.tmp / "akte.txt"
        src.write_text("Berlin", encoding="utf-8")
        self.mcp.send({"jsonrpc": "2.0", "id": "lang", "method": "tools/call",
                       "params": {"name": "datei_pseudonymisieren", "arguments": {"datei": str(src)}}})
        self.mcp.send({"jsonrpc": "2.0", "method": "notifications/cancelled",
                       "params": {"requestId": "lang", "reason": "Abbruch durch den Benutzer"}})
        time.sleep(2.5)     # longer than one poll of the job
        r = self.mcp.request("ping")
        self.assertEqual(r["result"], {}, "no answer to the cancelled request")
        self.assertTrue(self.mcp.messages.empty())
        self.assertEqual(self.state.jobs, {}, "the job is deleted on the server")
        self.assertFalse((self.tmp / "akte_pseudonymisiert.txt").exists())

    def test_file_allowed_folders(self):
        inside, outside = self.tmp / "akten", self.tmp / "privat"
        inside.mkdir()
        outside.mkdir()
        (inside / "a.txt").write_text("Berlin", encoding="utf-8")
        (outside / "b.txt").write_text("Berlin", encoding="utf-8")
        p = McpProcess(self.url, {"LEXITANON_MCP_ORDNER": str(inside)})
        try:
            p.initialize()
            self.assertFalse(p.call("datei_pseudonymisieren", {"datei": str(inside / "a.txt")})["result"]["isError"])
            for args in ({"datei": str(outside / "b.txt")},
                         {"datei": str(inside / "a.txt"), "ausgabe": str(outside / "c.txt")},
                         {"datei": str(inside / ".." / "privat" / "b.txt")}):
                r = p.call("datei_pseudonymisieren", args)["result"]
                self.assertTrue(r["isError"], args)
                self.assertIn("LEXITANON_MCP_ORDNER", r["content"][0]["text"])
        finally:
            self.assertEqual(p.close(), 0)
        self.assertEqual(sorted(x.name for x in outside.iterdir()), ["b.txt"])

    def test_relative_path(self):
        (self.tmp / "rel.txt").write_text("Berlin", encoding="utf-8")
        p = McpProcess(self.url, cwd=str(self.tmp))
        try:
            p.initialize()
            r = p.call("datei_pseudonymisieren", {"datei": "rel.txt"})["result"]
            self.assertFalse(r["isError"], r)
            self.assertEqual(r["structuredContent"]["ausgabe"], str((self.tmp / "rel_pseudonymisiert.txt").resolve()))
        finally:
            self.assertEqual(p.close(), 0)

    # ------------------------------------------------------------------ kategorien, server_info
    def test_kategorien(self):
        r = self.mcp.call("kategorien")["result"]
        ids = [g["id"] for g in r["structuredContent"]["kategorien"]]
        self.assertEqual(ids, fake_server.GROUPS)
        self.assertEqual(set(r["structuredContent"]["kategorien"][0]), {"id", "name", "beispiele", "standard"})
        self.assertIn("- personen: Personen", r["content"][0]["text"])
        self.assertEqual([m["replacement"] for m in r["structuredContent"]["ersetzung"]], ["label", "block"])

    def test_server_info_without_secrets(self):
        r = self.mcp.call("server_info")["result"]
        s = r["structuredContent"]
        self.assertEqual((s["version"], s["edition"], s["modell"], s["regeln"]), ("0.2.2", "server", "1.3.3", "4"))
        self.assertEqual(s["lizenz"], {"status": "valid", "code": "ok", "edition": "server"})
        self.assertEqual(s["server"], self.url)
        dump = json.dumps(r, ensure_ascii=False)
        for secret in ("LXK-", "LXM1", "Kanzlei Muster", "machine_id", "licence_key"):
            self.assertNotIn(secret, dump)


class UnitTest(unittest.TestCase):
    def test_findings_positions_follow_length_changes(self):
        text = "A Max Mustermann B Berlin C"
        res = Result(redacted="A [NAME_1] B [ORT_1] C", text=text,
                     findings=[Finding(19, 25, "orte", "orte", "ORT", "Berlin", "[ORT_1]"),
                               Finding(2, 16, "personen", "personen", "PER", "Max Mustermann", "[NAME_1]")])
        f = mcp.findings_in_result(res)
        self.assertEqual(f, [{"kategorie": "personen", "ersatz": "[NAME_1]", "start": 2, "ende": 10},
                             {"kategorie": "orte", "ersatz": "[ORT_1]", "start": 13, "ende": 20}])
        broken = Result(redacted="anders", text=text, findings=res.findings)
        self.assertEqual(mcp.findings_in_result(broken), [{"kategorie": "personen", "ersatz": "[NAME_1]"},
                                                          {"kategorie": "orte", "ersatz": "[ORT_1]"}])

    def test_version_and_bad_url(self):
        env = dict(os.environ, PYTHONPATH=str(SRC))
        out = subprocess.run([sys.executable, "-m", "lexitanon.mcp", "--version"], capture_output=True, env=env, timeout=20)
        self.assertEqual(out.stdout.decode().strip(), f"lexitanon-mcp {mcp.__version__}")
        env["LEXITANON_URL"] = "ftp://server"
        out = subprocess.run([sys.executable, "-m", "lexitanon.mcp"], capture_output=True, env=env, timeout=20,
                             stdin=subprocess.DEVNULL)
        self.assertNotEqual(out.returncode, 0)
        self.assertEqual(out.stdout, b"")
        self.assertIn(b"LEXITANON_URL", out.stderr)

    def test_no_en_dash(self):
        for p in [SRC / "lexitanon" / "mcp.py", Path(__file__)]:
            self.assertNotIn("\u2013", p.read_text(encoding="utf-8"), p)


if __name__ == "__main__":
    unittest.main()
