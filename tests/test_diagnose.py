import unittest

from flightdiag.profile import recognize


class ProfileTests(unittest.TestCase):
    def test_empty_db(self):
        import io
        from contextlib import redirect_stdout

        import flightlog

        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(
                flightlog.main(["--db", ":memory:", "diagnose", "--offline", "--craft", "翼飞暗影5"]), 0
            )
        self.assertIn("Nazgul", out.getvalue())

    def test_catalog(self):
        self.assertEqual(recognize("翼飞暗影5")["model"], recognize("iFlight Nazgul 5")["model"])
        p = recognize("3寸涵道Pavo20 Pro")
        self.assertTrue(p["conflicts"])
        self.assertEqual((p["prop"], p["cells"]), (3, 3))

    def test_diy(self):
        p = recognize("5寸6S死猫花飞挂GoPro11", "低油门洗桨")
        self.assertEqual(p["modifiers"], ["非对称机架", "载荷"])
        self.assertIn("桨洗", p["symptoms"])
        self.assertEqual(recognize("AP四轴10寸载重机")["vehicle"], "ArduCopter")
        self.assertEqual(recognize("5寸竞速2050KV")["kv"], 2050)
        self.assertEqual(recognize("7寸远航机")["kind"], "long")

    def test_boundaries(self):
        import aircraft

        self.assertEqual(recognize("BF Avata 2")["firmware"], "dji")
        self.assertNotIn("diff", aircraft.guide("DJI Avata"))
        self.assertEqual(recognize("INAV 飞翼")["firmware"], "inav")
        self.assertEqual(recognize("5寸 DJI O4")["firmware"], "bf")
