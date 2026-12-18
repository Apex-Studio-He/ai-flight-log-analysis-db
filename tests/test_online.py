"""Phase B. All requests stop at a loopback HTTP server or an injected transport."""

import io
import json
import os
import secrets
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

from diagnosis_fixture import answer as structured_answer

import flightlog
from flightdiag import config, fusion, online, presets, search, sources
from flightdiag.profile import recognize


class Networking(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.file = self.home / "hidden" / "config.toml"
        self.db = self.home / "cases.sqlite3"
        self.conn = flightlog.db_open(self.db)
        self.addCleanup(self.conn.close)
        self.token = secrets.token_hex(16)
        self.search_token = secrets.token_hex(16)
        self.start_patch(patch("flightdiag.config.path", return_value=self.file))
        self.start_patch(patch.dict(os.environ, {}, clear=False))
        for key in list(os.environ):
            if key.startswith(("FLIGHTLOG_", "FLIGHTREVIEW_")):
                del os.environ[key]
        self.calls = []
        self.replies = []
        calls, replies = self.calls, self.replies

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                calls.append((self.path, dict(self.headers), json.loads(raw) if raw else None))
                code, payload = replies.pop(0) if replies else (503, {})
                self.send_response(code)
                if code == 302:
                    self.send_header("Location", "/leak")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            do_POST = do_GET

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = server.server_port
        self.url = f"http://127.0.0.1:{self.port}"
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def start_patch(self, p):
        result = p.start()
        self.addCleanup(p.stop)
        return result

    def cli(self, *args, rc=0):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            status = flightlog.main(["--db", str(self.db), *args])
        for key in (self.token, self.search_token):
            self.assertNotIn(key, out.getvalue() + err.getvalue())
        self.assertEqual(status, rc, err.getvalue())
        if not rc:
            return json.loads(out.getvalue())

    def credentials(self):
        os.environ.update(
            FLIGHTLOG_LLM_BASE_URL=self.url + "/v1/chat/completions",
            FLIGHTLOG_LLM_API_KEY=self.token,
            FLIGHTLOG_LLM_MODEL="local-test",
            FLIGHTLOG_LLM_TIMEOUT="2",
            FLIGHTLOG_SEARCH_API_KEY=self.search_token,
        )

    def test_config_no_io(self):
        with (
            patch("socket.socket.connect", side_effect=AssertionError("network")),
            patch("flightlog.db_open", side_effect=AssertionError("db")),
        ):
            self.assertTrue(self.cli("config", "init")["created"])
            self.file.write_text(
                '[llm]\napi_key="'
                + self.token
                + '"\nmodel="old"\n[search]\nprovider="brave"\napi_key="'
                + self.search_token
                + '"'
            )
            self.assertFalse(self.cli("config", "init")["created"])
            self.assertEqual(config.read()["model"], "old")
            self.credentials()
            os.environ.update(FLIGHTLOG_SEARCH_PROVIDER="searxng", FLIGHTLOG_SEARXNG_URL=self.url)
            self.assertEqual(config.read()["model"], "local-test")
            summary = self.cli("config", "check")
            self.assertEqual(summary["llm"]["timeout"], 2)
            self.assertEqual(summary["search"]["provider"], "searxng")
            self.assertIn("隐藏", summary["llm"]["api_key"])

    def test_invalid_address_and_toml(self):
        os.environ["FLIGHTLOG_LLM_BASE_URL"] = "http://example.org/" + self.token
        self.cli("config", "check", rc=2)
        self.assertTrue(self.cli("diagnose", "--craft", "5寸", "--online")["config_warning"])
        self.cli("config", "init")
        self.file.write_text("broken=" + self.token)
        self.cli("config", "check", rc=2)
        self.assertFalse(self.calls)

    def test_reject_cleartext_or_url_secrets(self):
        for url in (
            "http://example.com",
            "https://user:password@example.org",
            "https://example.org/?key=value",
            "https://example.org/#secret",
            "http://127.0.0.1.example.com",
        ):
            with self.assertRaises(ValueError):
                config.endpoint(url)

    def test_all_search_formats_and_ttl(self):
        self.credentials()
        for provider in ("brave", "tavily", "serper", "searxng"):
            os.environ.update(FLIGHTLOG_SEARCH_PROVIDER=provider, FLIGHTLOG_SEARXNG_URL=self.url)
            result = dict(
                title="demo " + self.token,
                content="Info " + self.search_token,
                link="https://example.org/guide?token=" + self.search_token,
            )
            payload = dict(web=dict(results=[result]), results=[result], organic=[result])
            self.replies.append((200, payload))
            with patch.dict(search.ENDPOINTS, {provider: self.url + "/search"}):
                args = (
                    "diagnose",
                    "--provider",
                    "offline",
                    "--craft",
                    "新款5寸",
                    "--problem",
                    "急停回弹",
                )
                r = self.cli(*args, "--online")
                item = r["sources"]["search"]
                self.assertEqual(item["status"], "network")
                self.assertEqual(item["items"][0]["url"], "https://example.org/guide")
                self.assertEqual(self.cli(*args, "--online")["sources"]["search"]["status"], "cache")
                path, headers, body = self.calls[-1]
                self.assertNotIn(self.search_token, path)
                if provider != "searxng":
                    self.assertIn(self.search_token, str(headers))
                if body:
                    self.assertIn("回弹", str(body))
                    self.assertIn("bounce back", str(body))
                if provider == "searxng":
                    self.assertIn("format=json", path)
                    self.assertNotIn(self.search_token, str(headers))
        self.assertEqual(len(self.calls), 4)
        rows = self.conn.execute(
            "SELECT julianday(expires_at)-julianday(fetched_at) FROM web_cache WHERE source_type='search'"
        ).fetchall()
        self.assertEqual(rows, [(7.0,)] * 4)
        dump = str(list(self.conn.iterdump()))
        for key in (self.token, self.search_token):
            self.assertNotIn(key, dump)
        with self.conn:
            self.conn.execute("UPDATE web_cache SET expires_at='2000-01-01T00:00:00+00:00'")
        self.replies.append((200, {"results": []}))
        self.assertEqual(self.cli(*args, "--online")["sources"]["search"]["status"], "network")

    def test_known_model_only_on_problem_or_request(self):
        os.environ.update(FLIGHTLOG_SEARCH_PROVIDER="searxng", FLIGHTLOG_SEARXNG_URL=self.url)
        args = ("diagnose", "--provider", "offline", "--craft", "翼飞暗影5")
        self.assertNotIn("search", self.cli(*args, "--online")["sources"])
        self.replies.append((200, dict(results=[])))
        self.cli(*args, "--online", "--problem", "突然黑屏")
        self.cli(*args, "--offline", "--problem", "另一个问题")
        self.cli("diagnose", "--online", "--craft", "Avata 2", "--problem", "异响")
        self.assertEqual(len(self.calls), 1)

    def test_ap_sync_and_expired_fallback(self):
        pdef = {
            "ATC_": {
                "ATC_RAT_RLL_P": {
                    "Range": {"low": "0", "high": ".35"},
                    "ReadOnly": "False",
                    "Description": "omit",
                    "RebootRequired": True,
                }
            }
        }
        with patch("flightdiag.sources.AP", self.url + "/{}/apm.pdef.json"):
            self.replies.append((200, pdef))
            args = ("sync-specs", "--vehicle", "ArduCopter")
            self.assertEqual(self.cli(*args)["ap"]["ArduCopter"]["status"], "network")
            self.assertEqual(self.cli(*args, "--offline")["ap"]["ArduCopter"]["status"], "cache")
            self.assertEqual(self.calls[0][0], "/ArduCopter/apm.pdef.json")
            saved = json.loads(self.conn.execute("SELECT payload_json FROM web_cache").fetchone()[0])
            self.assertNotIn("Description", saved["ATC_RAT_RLL_P"])
            self.assertTrue(saved["ATC_RAT_RLL_P"]["RebootRequired"])
            with self.conn:
                self.conn.execute("UPDATE web_cache SET expires_at='bad'")
            r = self.cli("sync-specs", "--firmware", "ap", "--offline")
            self.assertEqual(set(r["ap"]), set(sources.VEHICLES))
            self.assertTrue(all(row["reference_only"] for row in r["ap"].values()))
            self.assertEqual(len(self.calls), 1)

    @patch("flightdiag.sources.fetch", side_effect=TimeoutError)
    def test_offline_dictionary_does_not_authorize_changes(self, fetch):
        r = dict(profile=recognize("AP 四轴"), firmware="ap", version="", parameters={})
        args = SimpleNamespace(craft="AP 四轴", problem="", search=False)
        self.assertEqual(sources.enrich(self.conn, r, args, {"online": True}), {})
        self.assertIn("ATC_RAT_RLL_P", r["sources"]["params"]["definitions"])
        self.assertEqual(r["sources"]["params"]["fallback_reason"], "unavailable")

    def test_preset_tree_and_limits(self):
        entries = [
            dict(type="blob", path="presets/" + path, sha="abc")
            for path in (
                "4.5/tune/sub/5in_freestyle.txt",
                "4.5/tune/3in_freestyle.txt",
                "4.5/filters/sub/aos_5_filters.txt",
                "4.4/filters/aos_5_filters.txt",
                "4.5/tune/../5in_race.txt",
                "4.5/vtx/x.txt",
            )
        ]

        def transport(url, headers, **kwargs):
            if url == presets.TREE:
                return dict(tree=entries)
            cat = "FILTERS" if "/filters/" in url else "TUNE"
            return f"#$ CATEGORY: {cat}\n#$ FIRMWARE_VERSION: 4.5\n#$ FIRMWARE_VERSION: 4.4\nset p_roll = 44\nset motor_output_limit = 1\nsave\n#$ OPTION BEGIN: test\nset i_roll = 90"

        with patch("flightdiag.sources.fetch", side_effect=transport) as get:
            args = ("sync-specs", "--bf-version", "4.5.3", "--craft", "BF 5寸花飞")
            r = self.cli(*args)["bf"]["4.5"]
            self.assertEqual(r["count"], 3)
            self.assertEqual([x["category"] for x in r["items"]], ["TUNE", "FILTERS"])
            for row in r["items"]:
                self.assertEqual(row["reference_cli"], ["set p_roll = 44"])
            self.cli(*args, "--offline")
            self.assertEqual(get.call_count, 3)
        with self.assertRaises(ValueError):
            presets.extract(
                "#$ FIRMWARE_VERSION: 4.4\n#$ CATEGORY: TUNE\nset p_roll = 44", "4.5", "tune"
            )

    def test_structured_llm_and_retry(self):
        self.credentials()
        os.environ["FLIGHTLOG_SEARCH_PROVIDER"] = "none"

        def reply(text):
            return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}

        answer = structured_answer(roots=[dict(cause="回弹", refs=["airframe"])])
        self.replies.extend([(429, {}), (200, reply("not json")), (200, reply(answer))])
        with patch("llm_providers.time.sleep"):
            r = self.cli(
                "diagnose",
                "--online",
                "--craft",
                "翼飞暗影5",
                "--problem",
                "急停回弹",
                "--out",
                str(self.home),
            )
        self.assertEqual(r["model_status"], "validated")
        self.assertEqual(len(self.calls), 3)
        route, headers, body = self.calls[0]
        self.assertEqual(route, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer " + self.token)
        self.assertNotIn(self.token, str(body))
        fmt = body["response_format"]
        self.assertTrue(fmt["json_schema"]["strict"])
        self.assertFalse(fmt["json_schema"]["schema"]["additionalProperties"])
        for f in Path(r["directory"]).iterdir():
            self.assertNotIn(self.token, f.read_text(encoding="utf8"))

    def test_schema_unsupported(self):
        self.credentials()
        self.replies.extend(
            [
                (400, {}),
                (422, {}),
                (200, {"choices": [{"message": {"content": structured_answer()}}]}),
            ]
        )
        r = self.cli("diagnose", "--craft", "5寸", "--online")
        self.assertEqual(r["model_status"], "validated")
        self.assertEqual(self.calls[1][2]["response_format"]["type"], "json_object")
        self.assertNotIn("response_format", self.calls[2][2])

    def test_llm_failure_and_offline(self):
        self.credentials()
        self.replies.append((401, {"error": {"message": self.token}}))
        self.assertEqual(
            self.cli("diagnose", "--online", "--craft", "5寸")["model_status"], "failed_local_only"
        )
        self.assertEqual(self.cli("diagnose", "--offline", "--craft", "5寸")["model_status"], "offline")
        self.assertEqual(len(self.calls), 1)

    def test_file_policy_and_isolation(self):
        self.cli("config", "init")
        self.file.write_text(f"""online=true
[llm]
base_url="https://example.org/v1"
api_key="{self.token}"
model="m"
[search]
provider="brave"
api_key="{self.search_token}"
""")
        self.assertTrue(config.read()["online"])
        self.assertFalse(config.read(False)["online"])
        os.environ.update(FLIGHTLOG_LLM_BASE_URL=self.url, FLIGHTLOG_SEARCH_PROVIDER="serper")
        self.assertFalse(config.read()["api_key"])
        self.assertFalse(config.read()["search_key"])

    def test_timeout_reaches_client(self):
        self.credentials()
        with patch("llm_providers.http.build_opener") as build, patch("llm_providers.time.sleep"):
            build.return_value.open.side_effect = TimeoutError
            r = self.cli("diagnose", "--online", "--craft", "翼飞暗影5")
            self.assertEqual(r["model_status"], "failed_local_only")
            self.assertEqual(build.return_value.open.call_count, 3)
            self.assertEqual(build.return_value.open.call_args.kwargs["timeout"], 2)

    def test_problem_and_new_model_search(self):
        os.environ.update(FLIGHTLOG_SEARCH_PROVIDER="searxng", FLIGHTLOG_SEARXNG_URL=self.url)
        self.replies.append((200, {"results": []}))
        r = self.cli("diagnose", "--online", "--provider", "offline", "--craft", "5寸6S死猫花飞")
        self.assertEqual(r["profile"]["match_type"], "archetype_synthesized")
        self.assertEqual(r["sources"]["search"]["status"], "network")

    def test_bad_response(self):
        for value in (
            '{"changes":[],"diagnoses":[],"extra":true}',
            '{"changes":[],"diagnoses":[{"cause":"回弹","refs":["fake"]}]}',
            '{"changes":[],"diagnoses":[],"changes":[]}',
            "save",
        ):
            with self.assertRaises(ValueError):
                fusion.parse(value, {"airframe": "ok"})

    def test_search_redirect_not_followed(self):
        self.replies.append((302, {}))
        with self.assertRaises(OSError):
            online.fetch(self.url, {"Authorization": self.token})
        self.assertEqual(len(self.calls), 1)
