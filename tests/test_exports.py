import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from diagnosis_fixture import answer
from test_coach import backup, bf_record

import flightlog
from flightdiag import fusion, guards


def copter():
    cfg = dict(
        ATC_RAT_RLL_P=0.15,
        ATC_RAT_PIT_P=0.15,
        FRAME_CLASS=1,
        INS_GYRO_FILTER=20,
        ATC_RAT_RLL_FLTD=12,
        ATC_RAT_RLL_FLTT=10,
        ATC_RAT_PIT_FLTD=10,
        ATC_RAT_PIT_FLTT=10,
    )
    return dict(
        firmware="ap",
        vehicle="ArduCopter",
        version="4.5.5",
        parameters=cfg,
        duration_s=30,
        arm_intervals=[dict(start_s=0, end_s=30)],
        signal={"tracking": {"横滚": {"rms": 2}}},
        vibration={"0": {"peak": 12, "p95": [3, 4, 7]}},
        clipping={"0": {"increase": 0, "resets": 0}},
    )


def suggestion(**kwargs):
    change = dict(
        firmware="bf",
        profile=1,
        param="d_min_roll",
        old=30,
        new=28,
        stage=2,
        cause="异响",
        refs=["quiet横滚"],
    )
    change.update(kwargs)
    return answer([change], [dict(cause="异响", refs=["quiet横滚"])])


class ExportTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.cfg = self.root / "config.param"
        self.log = self.root / "test.bbl"
        self.log.write_bytes(b"fixture")
        self.db = self.root / "test.db"
        env = patch.dict(
            os.environ,
            {
                "FLIGHTLOG_API_KEY": "sentinelCredential",
                "FLIGHTLOG_BASE_URL": "http://127.0.0.1:1/v1",
                "FLIGHTLOG_MODEL": "test",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        for key in list(os.environ):
            if key.startswith(("FLIGHTLOG_LLM_", "FLIGHTLOG_SEARCH_", "FLIGHTLOG_SEARXNG_")):
                del os.environ[key]
        cfg_file = patch("flightdiag.config.path", return_value=self.root / "offline.toml")
        cfg_file.start()
        self.addCleanup(cfg_file.stop)
        self.fetch = patch(
            "flightdiag.sources.fetch",
            return_value={"ATC_": {"ATC_RAT_RLL_FLTD": {"Range": {"low": "0", "high": "50"}}}},
        )
        self.fetch.start()
        self.addCleanup(self.fetch.stop)

    def run_case(self, record, text, craft, problem, *extra):
        args = [
            "--db",
            str(self.db),
            "diagnose",
            "--out",
            str(self.root),
            "--craft",
            craft,
            "--problem",
            problem,
            "--log",
            str(self.log),
            *extra,
        ]
        if text:
            self.cfg.write_text(text, encoding="utf-8")
            args += ["--config", str(self.cfg)]
        with (
            patch("flightdiag.evidence.load", return_value=record),
            redirect_stdout(io.StringIO()) as stream,
        ):
            self.assertEqual(flightlog.main(args), 0)
        for f in self.root.rglob("*"):
            if f.is_file():
                self.assertNotIn(b"sentinelCredential", f.read_bytes())
        return json.loads(stream.getvalue())

    def test_bf_profile_and_rollback(self):
        for version in ("4.4.3", "4.5.3", "2025.12.1"):
            old = version.startswith("4.")
            data = bf_record(old)
            txt = backup(old).replace(data["version"], version).replace("set i_pitch = 79\n", "")
            data["version"] = version
            r = self.run_case(data, txt, "翼飞暗影5", "异响", "--offline")
            self.assertTrue(r["approved"], r["gate"])
            key = "d_min_roll" if old else "d_roll"
            self.assertEqual(
                r["cli"]["candidate"],
                ["profile 1", f"set {key} = {28 if old else 38}", f"get {key}", "# save"],
            )
            self.assertIn(f"set {key} = {30 if old else 40}", r["cli"]["rollback"])
            self.assertEqual(len(r["files"]), 2)

    def test_bf_blocks(self):
        for txt, craft, problem in [
            (backup(True), "INAV 5寸", "异响"),
            (backup(True), "Avata 2 BF", "异响"),
            (backup(True).replace("OFF", "RPY"), "BF 5寸", "异响"),
            (backup(True), "5寸", "异响，发烫"),
            (backup(True).replace("set d_min_roll = 30\n", ""), "BF 5寸", "异响"),
        ]:
            r = self.run_case(bf_record(True), txt, craft, problem, "--offline")
            self.assertFalse(r["files"])

    def test_ap_merge(self):
        log = copter()
        for qgc in (False, True):
            txt = "\n".join(
                (f"7\t1\t{k}\t{v}\t9" if qgc else f"{k},{v}") for k, v in log["parameters"].items()
            )
            r = self.run_case(
                log, txt, "AP 24寸四轴", "振动", "--online", "--provider", "offline", "--initial"
            )
            self.assertTrue(r["approved"], r["gate"])

            def output(k, r=r):
                return (Path(r["directory"]) / r["files"][k]).read_text(encoding="utf-8")

            self.assertIn("# 预期", output("ap_patch"))
            self.assertIn("ATC_RAT_RLL_FLTD,10", output("ap_patch"))
            self.assertIn("ATC_RAT_RLL_FLTD,12", output("ap_rollback"))
            self.assertEqual(len(guards.ap_backup(output("ap_merged"))[0]), 8)
            self.assertIn(("7" if qgc else "1") + "\t1\tATC_RAT_RLL_FLTD\t10\t9", output("ap_patch_qgc"))
            if qgc:
                self.assertEqual(guards.ap_backup(output("ap_merged_qgc"))[2], "7")

    def test_ap_without_backup_and_wrong_vehicle(self):
        r = self.run_case(
            copter(), "", "AP 24寸四轴", "振动", "--online", "--provider", "offline", "--initial"
        )
        self.assertIn("ap_patch", r["files"])
        self.assertIn("ap_merged", r["files"])
        r = self.run_case(copter(), "", "AP 固定翼", "振动", "--offline", "--initial")
        self.assertFalse(r["files"])

    def test_model_loopback(self):
        calls = []

        class Server(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                calls.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    json.dumps({"choices": [{"message": {"content": suggestion()}}]}).encode()
                )

        with HTTPServer(("127.0.0.1", 0), Server) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                os.environ["FLIGHTLOG_BASE_URL"] = f"http://127.0.0.1:{server.server_port}/v1"
                r = self.run_case(bf_record(True), backup(True), "BF 5寸", "异响", "--online")
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual(r["model_status"], "validated")
        self.assertTrue(r["approved"], r["rejected"])
        self.assertNotIn("sentinelCredential", str(calls))

    def test_hostile_model(self):
        for reply in (
            "not json",
            suggestion(param="motor_output_limit"),
            suggestion(new=50),
            suggestion(profile=0),
            suggestion(param="d_max_roll"),
            suggestion(firmware="ap"),
            suggestion(refs=["fabricated"]),
            suggestion(new="22\nsave"),
            suggestion(old=33),
        ):
            with patch("llm_providers.request", return_value=(reply, {})):
                r = self.run_case(bf_record(True), backup(True), "BF 5寸", "异响", "--online")
                self.assertFalse(r["files"])
                self.assertNotIn("fabricated", str(r))

    def test_plane_metadata_and_vehicle(self):
        data = copter()
        data.update(
            vehicle="ArduPlane",
            parameters=dict(RLL_RATE_P=0.3, PTCH_RATE_P=0.3, INS_GYRO_FILTER=40, Q_ENABLE=0),
        )
        proposed = dict(
            firmware="ap",
            profile=None,
            param="RLL_RATE_P",
            old=0.3,
            new=0.32,
            stage=2,
            cause="跟踪",
            refs=["rate横滚"],
        )
        reply = answer([proposed])
        with (
            patch(
                "flightdiag.sources.fetch", return_value={"RLL_": {"RLL_RATE_P": {"Range": "0.08 0.35"}}}
            ) as fetch,
            patch("llm_providers.request", return_value=(reply, {})),
        ):
            r = self.run_case(data, "", "AP 固定翼", "跟踪", "--online")
            self.assertIn("ArduPlane", fetch.call_args_list[0].args[0])
            self.assertTrue(r["approved"], (r["gate"], r["rejected"]))
            proposed.update(param="ATC_RAT_RLL_P")
            with patch(
                "llm_providers.request",
                return_value=(answer([proposed]), {}),
            ):
                bad = self.run_case(data, "", "AP 固定翼", "跟踪", "--online")
                self.assertFalse(bad["files"])

    def test_metadata(self):
        for bad in (
            None,
            {},
            {"Range": "0 5"},
            {"Values": {"2": "yes"}},
            {"Bitmask": {"1": "foo"}},
            {"Range": "0 10", "ReadOnly": "true"},
            {"Range": "0 10", "RebootRequired": True},
        ):
            with self.assertRaises(ValueError):
                guards.metadata(bad, 7)
        guards.metadata({"Range": "0 10", "Bitmask": {"0": "a", "2": "b"}}, 5)
        guards.metadata({"Values": {"1": "ok"}}, 1)
        with self.assertRaises(ValueError):
            guards.ap_backup("A,1\nA,1")
        with self.assertRaises(ValueError):
            fusion.parse('{"changes":[],"diagnoses":[],"changes":[]}', {})
