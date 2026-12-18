"""Phase A exercises the real CLI, fresh and upgraded databases, and the full local catalog."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import flightlog
from flightdiag import catalog
from flightdiag.profile import recognize

CLASSES = set(
    """
whoop_65_85 cinewhoop_ducted freestyle_micro_3inch longrange_4inch freestyle_5inch
racing_5inch longrange_6_7inch cinelifter_heavy ap_multirotor ap_fixedwing dji_closed_fpv
""".split()
)

# Separate named cases keep regressions visible in unittest discovery.
CASES = [
    ("typo", "ＦＰＦＶ 五寸 ６Ｓ 花飞", dict(class_id="freestyle_5inch", cells=6, prop=5)),
    ("tiny", "65mm 1s 室内圈机", dict(class_id="whoop_65_85", wheelbase_mm=65, prop=None)),
    ("tiny2", "75圈机 2S", dict(class_id="whoop_65_85", wheelbase_mm=75, ducted=True)),
    ("tiny3", "轴距85毫米 tinywhoop", dict(class_id="whoop_65_85", wheelbase_mm=85)),
    ("cine", "1.6寸 2S 正置涵道", dict(class_id="cinewhoop_ducted", orientation="upright", prop=1.6)),
    (
        "pusher",
        "3.5寸6S倒置圈机 裸狗",
        dict(class_id="cinewhoop_ducted", orientation="pusher", payload=["naked_gopro"]),
    ),
    ("duct", "2.5 inch Pusher O3", dict(class_id="cinewhoop_ducted", payload=["o3"])),
    ("toothpick", "三寸 3S 牙签 4500KV", dict(class_id="freestyle_micro_3inch", kv=4500)),
    ("micro", "2.5吋 2串轻量花飞", dict(class_id="freestyle_micro_3inch", cells=2)),
    ("lr4", "四寸4S Sub250轻远航", dict(class_id="longrange_4inch", sub250=True)),
    (
        "deadcat",
        "5寸6S死猫花飞挂GoPro11",
        dict(
            class_id="freestyle_5inch",
            layout="deadcat",
            payload=["gopro"],
            modifiers=["非对称机架", "载荷"],
        ),
    ),
    ("truex", '5" True-X 轴距225mm KV1950', dict(layout="true_x", wheelbase_mm=225, kv=1950)),
    ("widex", "5寸 4S Wide X 220mm", dict(layout="wide_x", wheelbase_mm=220)),
    ("race", "5寸竞速2050KV", dict(class_id="racing_5inch", kv=2050)),
    ("ridge", "6寸6S山脊冲浪 21700", dict(class_id="longrange_6_7inch", battery="li_ion")),
    ("lr7", "7寸远航 Li-Po 6S", dict(class_id="longrange_6_7inch", battery="lipo")),
    ("heavy", "10寸12S电影机", dict(class_id="cinelifter_heavy", cells=12)),
    ("coax", "X8共轴重载电影机", dict(class_id="cinelifter_heavy", layout="x8", kind="octo")),
    ("ap", "AP四轴10寸载重机", dict(class_id="ap_multirotor", vehicle="ArduCopter", purpose="cargo")),
    ("survey", "ArduCopter 航测六轴 12S", dict(class_id="ap_multirotor", kind="hexa", purpose="survey")),
    (
        "plane",
        "ArduPlane 固定翼 翼展1200mm",
        dict(class_id="ap_fixedwing", vehicle="ArduPlane", wheelbase_mm=None),
    ),
    ("vtol", "AP 垂起 VTOL", dict(class_id="ap_fixedwing", kind="vtol")),
    (
        "inav",
        "INAV 7寸6S Li-Ion 远航",
        dict(class_id="longrange_6_7inch", firmware="inav", battery="li_ion"),
    ),
    ("inavwing", "INAV 飞翼", dict(firmware="inav", kind="wing", class_id=None)),
    ("avata", "AVATA", dict(class_id="dji_closed_fpv", model="DJI Avata")),
    ("avata2", "DJI Avata 2 BF", dict(firmware="dji", model="DJI Avata 2")),
    ("neo", "BF Neo", dict(firmware="dji", model="DJI Neo")),
    ("dji", "大疆FPV穿越机", dict(firmware="dji", model="DJI FPV")),
    ("airunit", "BF 5寸 DJI O4 Pro", dict(firmware="bf", model=None, payload=["o4"])),
    ("goggles", "大疆 FPV 眼镜 BF 5寸", dict(firmware="bf", model=None)),
    ("iflight", "翼飞暗影五 6S", dict(model="iFlight Nazgul 5", cells=6)),
    ("geprc", "格普马5", dict(model="GEPRC MARK5")),
    ("pavo", "Pavo20 Pro", dict(model="BetaFPV Pavo20 Pro", confidence="official_spec", prop=2.2)),
    ("pavo2", "贝塔 Pavo 20 PRO II", dict(model="BetaFPV Pavo20 Pro II")),
    ("flywoo", "飞屋探索者4", dict(class_id="longrange_4inch", brand="Flywoo")),
    ("speedybee", "小蜜蜂35", dict(brand="SpeedyBee", class_id="cinewhoop_ducted")),
    ("nickname", "小蜜蜂", dict(model=None, brand="SpeedyBee")),
    ("generic", "死猫", dict(model=None, class_id="freestyle_5inch")),
    ("genericduct", "圈机", dict(model=None, class_id="cinewhoop_ducted")),
    ("ambiguous", "BF AP 5寸", dict(firmware="conflict", class_id=None)),
    ("attached", "MARK56S", dict(brand="GEPRC", cells=6)),
    ("camera", "GoPro4 5寸花飞", dict(payload=["gopro"])),
    ("wingname", "Skywalker X8", dict(class_id="ap_fixedwing", layout="wing", vehicle="ArduPlane")),
    ("unidentified", "我的新飞机", dict(model=None, class_id=None, firmware="unknown")),
]


class SpokenCases(unittest.TestCase):
    def test_ambiguity(self):
        self.assertTrue(recognize("Pavo20 和 MARK5")["conflicts"])
        self.assertEqual(recognize("MARK5 和 Avata 2")["firmware"], "dji")

    def test_diff(self):
        p = recognize("3寸涵道 Pavo20 Pro 换电机 6000kv")
        self.assertTrue(p["conflicts"])
        self.assertEqual(p["spec_sources"]["prop"], "description")
        self.assertEqual(p["spec_sources"]["cells"], "catalog")
        self.assertEqual((p["prop"], p["kv"]), (3, 6000))
        self.assertIn("改装", p["modifiers"])
        self.assertTrue(recognize("5寸13S")["conflicts"])
        self.assertIsNone(recognize("5寸13S")["cells"])
        self.assertEqual(catalog.normalize("ＦＰＦＶ 五寸"), "fpv 5寸")

    def test_priors_are_not_measurements(self):
        loaded = recognize("五寸花飞 挂GoPro11")
        regular = recognize("五寸花飞")
        self.assertGreater(loaded["hover_prior_pct"][0], regular["hover_prior_pct"][0])
        self.assertIsNone(regular["cells"])
        self.assertIsNone(recognize("DJI Avata 2")["hover_prior_pct"])


def case_method(text, expected):
    def check(self):
        actual = recognize(text)
        self.assertEqual({k: actual[k] for k in expected}, expected, text)

    return check


for name, description, expected in CASES:
    setattr(SpokenCases, "test_" + name, case_method(description, expected))


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "demo.db"
        self.item = dict(
            id="my.test",
            brand="Local",
            name="Star 77",
            class_id="freestyle_5inch",
            aliases=["星号77", "星号七七", "Star77"],
            prop=5,
            kv=1900,
            cells=6,
        )

    def cli(self, *args, ok=True):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            rc = flightlog.main(["--db", str(self.path), *map(str, args)])
        self.assertEqual(rc, 0 if ok else 2, err.getvalue())
        return json.loads(out.getvalue()) if ok else err.getvalue()

    def test_all_aliases(self):
        with closing(flightlog.db_open(self.path)) as c:
            classes, models = catalog.catalog(c)
            self.assertEqual(set(classes), CLASSES)
            self.assertTrue(
                set(
                    "iFlight GEPRC BetaFPV Flywoo SpeedyBee Happymodel DarwinFPV AxisFlying HGLRC ImpulseRC Five33 TBS DJI".split()
                )
                <= {m["brand"] for m in models}
            )
            self.assertEqual(set(catalog.CONFIDENCE), {m["confidence"] for m in models})
            for m in models:
                self.assertTrue(3 <= len(m["aliases"]) <= 8)
                for alias in [m["brand"] + " " + m["name"], *m["aliases"]]:
                    with self.subTest(alias=alias):
                        p = recognize(alias, conn=c)
                        self.assertEqual(
                            (p["model_id"], p["firmware"], p["class_id"]),
                            (m["id"], m["firmware"], m["class_id"]),
                        )
                        self.assertFalse(p["conflicts"])

    def test_old_v2(self):
        with closing(flightlog.db_open(self.path)) as c:
            c.executescript("""DROP TABLE craft_aliases; DROP TABLE craft_models;
                DROP TABLE airframe_classes; DROP TABLE web_cache;
                INSERT INTO aircraft VALUES ('keep','v2');""")
        with closing(flightlog.db_open(self.path)) as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(c.execute("SELECT description FROM aircraft").fetchone()[0], "v2")
            self.assertEqual(c.execute("SELECT count(*) FROM airframe_classes").fetchone()[0], 11)
            self.assertEqual(
                [r[1] for r in c.execute("PRAGMA table_info(web_cache)")],
                ["cache_key", "source_type", "payload_json", "fetched_at", "expires_at"],
            )
            self.assertEqual(c.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_v1_rollback_and_retry(self):
        with closing(flightlog.db_open(self.path)) as c:
            c.executescript("""DROP TABLE craft_aliases; DROP TABLE craft_models;
                DROP TABLE airframe_classes; DROP TABLE web_cache;
                INSERT INTO cases VALUES(7,'digest',1,'bf','4.5.3','manual','old','{}','2025');
                PRAGMA user_version=1;""")
        with patch("flightdiag.catalog.seed", side_effect=ValueError("broken catalog")):
            with self.assertRaises(ValueError):
                flightlog.db_open(self.path)
        with closing(sqlite3.connect(self.path)) as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertFalse(
                c.execute("SELECT 1 FROM sqlite_master WHERE name='craft_models'").fetchone()
            )
        with closing(flightlog.db_open(self.path)) as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(c.execute("SELECT ruleset FROM cases WHERE id=7").fetchone()[0], "old")
            self.assertGreater(c.execute("SELECT count(*) FROM craft_models").fetchone()[0], 30)

    def test_add_list_identify_without_network(self):
        with (
            patch("socket.socket.connect", side_effect=AssertionError("network")),
            patch("flightdiag.sources.settings", side_effect=AssertionError("API config")),
        ):
            self.cli(
                "craft-add",
                "--id",
                "local.star",
                "--brand",
                "Local",
                "--name",
                "Star 77",
                "--class",
                "freestyle_5inch",
                "--alias",
                "星号77",
                "--alias",
                "星号七七",
                "--alias",
                "Star77",
                "--cells",
                "6",
                "--prop",
                "5",
            )
            self.assertEqual(self.cli("identify", "星号77")["model_id"], "local.star")
            self.assertEqual(len(self.cli("craft-list", "--brand", "Local")), 1)
            self.assertEqual(len(self.cli("craft-list", "--classes")), 11)
            self.assertTrue(self.cli("craft-list", "--brand", "翼飞", "--class", "freestyle_5inch"))
        self.assertEqual(self.cli("diagnose", "--offline", "--craft", "星号77")["profile"]["cells"], 6)

    def test_json_validation_and_atomicity(self):
        f = self.path.with_suffix(".json")
        for change in [
            dict(aliases=["Avata 2", "A22", "A33"]),
            dict(aliases=["Star77", "Star 77", "A33"]),
            dict(aliases=["Mark5", "Star 77", "A33"]),
            dict(cells=13),
            dict(cells=True),
            dict(class_id="nope"),
            dict(firmware="ap"),
            dict(confidence="verified"),
        ]:
            f.write_text(json.dumps([self.item, dict(self.item, id="second", **change)]))
            self.cli("craft-add", f, ok=False)
            self.assertFalse(self.cli("craft-list", "--brand", "Local"))
        f.write_text(json.dumps(self.item))
        self.assertEqual(self.cli("craft-add", f)["added"], 1)
        self.cli("craft-add", f, ok=False)
        self.assertEqual(self.cli("identify", "Star77")["kv"], 1900)
