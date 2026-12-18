"""Strict model contract, per-change rejection and file round trips through the CLI."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from diagnosis_fixture import answer
from test_auto import np
from test_coach import backup, bf_record
from test_exports import copter
from test_flightpath import sample

import flightlog
from flightdiag import bf_rules, fusion, guards


def bf(key="d_min_roll", old=30, new=28, **extras):
    return dict(
        param=key,
        old=old,
        new=new,
        firmware="bf",
        profile=1,
        cause="异响",
        refs=["quiet横滚"],
        stage=2,
        **extras,
    )


def ap(key, old, new, **extras):
    return dict(
        param=key,
        old=old,
        new=new,
        firmware="ap",
        profile=None,
        cause="振荡",
        refs=["rate横滚"],
        stage=2,
        **extras,
    )


class Diagnosis(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.dest = self.root / "out"
        self.db = self.root / "db"
        self.log = self.root / "flight.bbl"
        self.log.write_bytes(b"mock")
        self.data = bf_record(True)
        self.text = backup(True)
        self.meta = {
            "ATC_": {
                "ATC_RAT_RLL_P": {"Range": "0.1 0.2", "Type": "Float", "RebootRequired": "True"},
                "ATC_RAT_PIT_P": {"Range": "0.1 0.16", "Type": "Float"},
                "ATC_RAT_RLL_FLTD": {"Range": "0 50", "ReadOnly": True},
                "ATC_RAT_PIT_FLTD": {"Range": "0 50", "Type": "Int16"},
            }
        }
        self.enterContext(
            patch.dict(
                os.environ,
                FLIGHTLOG_LLM_BASE_URL="http://127.0.0.1:1/v1",
                FLIGHTLOG_LLM_MODEL="mock",
                FLIGHTLOG_SEARCH_PROVIDER="none",
            )
        )
        self.enterContext(patch("flightdiag.config.path", return_value=self.root / "unused.toml"))
        self.fetch = self.enterContext(patch("flightdiag.sources.fetch", side_effect=self.source))

    def source(self, url, *a, **kw):
        if "ardupilot" in url:
            return self.meta
        if "searx" in url:
            return {"results": [{"title": "文档", "url": "https://example.org/ref", "content": "参考"}]}
        return {"tree": []}

    def run_cli(self, changes, *flags, craft="5寸6S死猫花飞挂狗11", issue="异响", real=False):
        args = [
            "--db",
            str(self.db),
            "diagnose",
            "--online",
            "--out-dir",
            str(self.dest),
            "--craft",
            craft,
            "--issue",
            issue,
            *flags,
        ]
        if self.text:
            config = self.root / "current.txt"
            config.write_text(self.text, encoding="utf8")
            args += ["--config", str(config)]
        if self.data:
            args += ["--log", str(self.log)]
        with (
            patch("llm_providers.request", return_value=(answer(changes), {})) as model,
            redirect_stdout(io.StringIO()) as buf,
        ):
            if real:
                self.assertEqual(flightlog.main(args), 0)
            else:
                with patch("flightdiag.evidence.load", return_value=self.data):
                    self.assertEqual(flightlog.main(args), 0)
        self.model = model
        result = json.loads(buf.getvalue())
        self.assertEqual(Path(result["directory"]), self.dest)
        self.assertRegex(result["report"], r"^report_\d+_\d+_\d+\.md$")
        self.md = (self.dest / result["report"]).read_text(encoding="utf8")
        self.assertNotIn("模型自由文本", str(result) + self.md)
        return result

    def file(self, r, key):
        return (self.dest / r["files"][key]).read_text(encoding="utf8")

    def test_bf_mixed_accept_single_and_reject_individually(self):
        proposals = [
            bf("ghost_param"),
            bf("d_roll", 40, 48),
            bf("motor_poles", 14, 12),
            bf("d_max_roll", 40, 41),
            bf("name\nsave"),
            bf(),
        ]
        r = self.run_cli(proposals, "--firmware", "bf", "--firmware-version", "4.5.3")
        self.assertEqual(len(r["approved"]), 1, r["gate"])
        self.assertEqual(len(r["rejected_changes"]), 5)
        self.assertIn("10%", r["rejected_changes"][1]["reason"])
        self.assertIn("底盘", r["rejected_changes"][2]["reason"])
        self.assertIn("ghost_param", self.md)
        self.assertIn("首飞验证", self.md)
        self.assertRegex(r["files"]["bf_cli"], r"^bf_tune_.*\.cli\.txt$")
        self.assertRegex(r["files"]["bf_rollback"], r"^bf_rollback_.*\.cli\.txt$")
        for key, val in (("bf_cli", 28), ("bf_rollback", 30)):
            script = self.file(r, key)
            self.assertIn("diff all", script)
            self.assertIn("4.5.3", script)
            self.assertEqual(
                [s for s in script.splitlines() if s.startswith("set ")], [f"set d_min_roll = {val}"]
            )
            self.assertTrue(script.endswith("# save\n"))
        schema = self.model.call_args.args[0]["response_format"]["json_schema"]["schema"]
        self.assertEqual(set(schema["required"]), set(json.loads(answer())))
        self.assertIn("rollback_hint", schema["properties"]["parameter_changes"]["items"]["required"])
        self.assertIn("quiet横滚", json.loads(self.model.call_args.args[2])["facts"])

    @unittest.skipUnless(os.getenv("FLIGHTLOG_TEST_DECODER") and np is not None, "decoder + NumPy")
    def test_bf_real_decoder_plus_model_save_opt_in(self):
        self.log.write_bytes(sample())
        r = self.run_cli(
            [bf()], "--include-save", "--decoder", os.environ["FLIGHTLOG_TEST_DECODER"], real=True
        )
        self.assertIn("set d_min_roll = 28", self.file(r, "bf_cli"))
        self.assertTrue(self.file(r, "bf_rollback").endswith("\nsave\n"))

    def test_simplified_conflict_and_step(self):
        self.text = self.text.replace(
            "set simplified_pids_mode", "set simplified_tuning = ON\nset simplified_pids_mode"
        )
        r = self.run_cli([bf("p_roll", 42, 43)])
        self.assertFalse(r["files"])
        self.assertIn("simplified", str(r["rejected_changes"]))
        self.text = backup(True)
        r = self.run_cli([bf("simplified_master_multiplier", 100, 120)])
        self.assertIn("10%", str(r["rejected_changes"]))

    def test_hardware_requires_physical_evidence_and_explicit_switch(self):
        self.data["parameters"]["motor_poles"] = "12"
        self.text = self.text.replace("profile 0", "set motor_poles = 12\nprofile 0")
        x = bf("motor_poles", 12, 14)
        x.update(stage=1, refs=["motor_poles"])
        r = self.run_cli([x], "--allow-hardware-params")
        self.assertFalse(r["approved"])
        r = self.run_cli([x], "--allow-hardware-params", craft="BF 5寸 14磁极")
        self.assertIn("set motor_poles = 14", self.file(r, "bf_cli"))

    def test_version_dictionary(self):
        a, b, c = [bf_rules.dictionary(v) for v in ("4.4.3", "4.5.3", "2025.12.1")]
        self.assertNotIn("rpm_filter_weights", a)
        self.assertIn("rpm_filter_weights", b)
        self.assertNotIn("d_min_roll", c)
        self.assertIn("d_max_roll", c)
        for name in (
            "simplified_master_multiplier",
            "dyn_notch_count",
            "iterm_relax",
            "anti_gravity_gain",
            "feedforward_boost",
            "debug_mode",
            "gyro_lpf2_static_hz",
        ):
            self.assertIn(name, a.keys() & b.keys() & c.keys())

    def test_ap_metadata_reboot_mixed_and_merged(self):
        self.data = copter()
        self.text = "\n".join(f"7\t1\t{k}\t{v}\t9" for k, v in self.data["parameters"].items())
        proposals = [
            ap("ATC_RAT_PIT_P", 0.15, 0.17),
            ap("ATC_RAT_RLL_FLTD", 12, 11),
            ap("ATC_RAT_PIT_FLTD", 10, 10.5),
            ap("RLL_RATE_P", 0.15, 0.16),
            ap("ATC_RAT_RLL_P", 0.15, 0.16),
        ]
        r = self.run_cli(
            proposals,
            "--firmware",
            "ap",
            "--vehicle",
            "copter",
            craft="7寸远航四轴",
            issue="悬停Z轴震动偏高且定点轻微画圈",
        )
        self.assertEqual(len(r["rejected_changes"]), 4, r["gate"])
        for item, match in zip(
            r["rejected_changes"], ("Range", "ReadOnly", "Type", "字典"), strict=True
        ):
            self.assertIn(match, item["reason"])
        self.assertTrue(r["approved"][0]["reboot_required"])
        self.assertIn("需要重启", self.md)
        self.assertIn("ArduCopter", self.fetch.call_args_list[0].args[0])
        for prefix in ("ap_patch", "ap_merged", "ap_rollback"):
            for suffix in ("", "_qgc"):
                script = self.file(r, prefix + suffix)
                self.assertIn("需要重启", script)
                values, types, system = guards.ap_backup(script)
                self.assertEqual(values["ATC_RAT_RLL_P"], "0.15" if prefix == "ap_rollback" else "0.16")
                self.assertEqual(len(values), 8 if prefix == "ap_merged" else 1)
                if suffix:
                    self.assertEqual((system, types["ATC_RAT_RLL_P"]), ("7", "9"))

    def test_parm_baseline_visible_only_in_local_merge(self):
        self.data = copter()
        self.text = ""

        def capture(*args, snapshot, **kwargs):
            snapshot.update({k: str(v) for k, v in self.data["parameters"].items()})
            snapshot["EXTRA_LOCAL"] = "17"
            return self.data

        with patch("flightdiag.evidence.load", side_effect=capture):
            r = self.run_cli(
                [ap("ATC_RAT_RLL_P", 0.15, 0.16)],
                "--vehicle",
                "copter",
                craft="AP四轴10寸",
                issue="振动",
                real=True,
            )
        self.assertIn("EXTRA_LOCAL,17", self.file(r, "ap_merged"))
        self.assertNotIn("EXTRA_LOCAL", str(self.model.call_args) + str(r) + self.md)
        self.assertNotIn(b"EXTRA_LOCAL", self.db.read_bytes())

    @unittest.skipIf(np is None, "NumPy")
    def test_bin_to_parm_merge_without_backup(self):
        import sys
        from types import SimpleNamespace

        from test_auto import Message, Reader

        self.data = copter()
        self.text = ""
        self.log = self.root / "flight.BIN"
        self.log.write_bytes(b"\xa3\x95\x80\x80\x59FMT")
        config = dict(self.data["parameters"], BATT_CAPACITY=5000, TEST_SECRET=12)
        events = [Message("MSG", Message="ArduCopter V4.5.5")]
        events.extend(Message("PARM", Name=k, Value=v) for k, v in config.items())
        events.append(Message("ARM", ArmState=1))
        for i in range(301):
            events.extend(
                [
                    Message("RATE", i * 40000, RDes=4, R=3, PDes=2, P=2, YDes=0, Y=0),
                    Message("VIBE", i * 40000, VibeX=1, VibeY=2, VibeZ=3, Clip=0),
                ]
            )
        events.append(Message("ARM", 12000001, ArmState=0))
        reader = Reader(events)
        reader.close = lambda: None
        module = SimpleNamespace(DFReader=SimpleNamespace(DFReader_binary=lambda path: reader))
        proposal = ap("ATC_RAT_RLL_P", 0.15, 0.16)
        proposal["refs"] = ["trackingroll"]
        with patch.dict(sys.modules, {"pymavlink": module}):
            r = self.run_cli(
                [proposal], "--vehicle", "copter", craft="AP四轴10寸", issue="振动", real=True
            )
        self.assertTrue(r["approved"], (r["rejected_changes"], r["gate"]))
        values = guards.ap_backup(self.file(r, "ap_merged"))[0]
        self.assertIn("BATT_CAPACITY", values)
        self.assertEqual(values["ATC_RAT_RLL_P"], "0.16")
        self.assertNotIn("TEST_SECRET", values)
        self.assertNotIn("BATT_CAPACITY", str(self.model.call_args) + str(r))
        self.assertNotIn(b"BATT_CAPACITY", self.db.read_bytes())

    def test_rover_isolated_dictionary(self):
        self.text = ""
        self.data = copter()
        self.data["vehicle"] = "Rover"
        r = self.run_cli([], "--vehicle", "rover", craft="Rover", issue="跟踪")
        self.assertIn("/Rover/", self.fetch.call_args_list[0].args[0])
        self.assertFalse(r["files"])
        self.assertEqual(r["gate"]["level"], "DIAGNOSTIC_ONLY")

    def test_dji_and_thermal_stop(self):
        for craft, issue in (("DJI Avata 2", "晃动"), ("5寸花飞", "洗桨、急停回弹、电机微烫")):
            r = self.run_cli([bf()], "--firmware", "bf", craft=craft, issue=issue)
            self.model.assert_not_called()
            self.assertEqual(r["files"], {})
            self.assertFalse(list(self.dest.glob("*.txt")))

    def test_no_log_only_hypotheses_and_search(self):
        self.data = {}
        self.text = ""
        with patch.dict(
            os.environ, FLIGHTLOG_SEARCH_PROVIDER="searxng", FLIGHTLOG_SEARXNG_URL="https://searx.test"
        ):
            r = self.run_cli(
                [],
                "--firmware",
                "bf",
                "--firmware-version",
                "4.5.2",
                craft="翼飞Pavo20 Pro",
                issue="室内慢飞下降晃动严重",
            )
        self.assertFalse(r["files"])
        self.assertEqual(r["root_cause_analysis"]["measured"], {})
        self.assertIn("example.org/ref", self.md)
        self.assertIn("振荡", r["profile"]["symptoms"])
        self.assertIn("下洗", self.md)
        self.assertIn("BetaFPV", str(r["consistency_checks"]))

    def test_invalid_schema_or_prior_as_measurement(self):
        data = json.loads(answer())
        data["root_cause_analysis"] = [dict(kind="measured", refs=["airframe"], cause="振荡")]
        for bad in (data, {"diagnoses": [], "changes": []}, dict(data, extra="ignored")):
            with self.assertRaises(ValueError):
                fusion.parse(json.dumps(bad), {"airframe": "model"})
