import unittest
from pathlib import Path

from zgrid.config import load_config
from zgrid.layout import generate_layout_kdl


class LayoutTests(unittest.TestCase):
    def test_default_3x2_kdl(self) -> None:
        cfg = load_config(Path("/nonexistent/zgrid-config.toml"))
        kdl = generate_layout_kdl(cfg, zgrid_bin="/usr/local/bin/zgrid", cwd="/tmp/proj")
        self.assertIn('split_direction="horizontal"', kdl)
        self.assertEqual(kdl.count('split_direction="vertical"'), 2)
        self.assertEqual(kdl.count('command="/usr/local/bin/zgrid"'), 6)
        self.assertIn('plugin location="compact-bar"', kdl)
        self.assertIn('"--frame-style" "full"', kdl)
        self.assertEqual(kdl.count('"--frame-style"'), 1)
        self.assertIn('"--agent" "agy" "--slot" "1"', kdl)
        self.assertIn('"--agent" "claude" "--slot" "6"', kdl)

    def test_single_row_kdl(self) -> None:
        cfg = load_config(Path("/nonexistent/zgrid-config.toml"))
        cfg["grid"]["rows"] = [["agy", "claude"]]
        cfg["grid"]["compact_bar"] = False
        kdl = generate_layout_kdl(cfg, zgrid_bin="/usr/local/bin/zgrid", cwd="/tmp/proj")
        self.assertNotIn('split_direction="horizontal"', kdl)
        self.assertEqual(kdl.count('split_direction="vertical"'), 1)
        self.assertNotIn("compact-bar", kdl)

    def test_escapes_quotes(self) -> None:
        cfg = load_config(Path("/nonexistent/zgrid-config.toml"))
        cfg["grid"]["rows"] = [["agy"]]
        kdl = generate_layout_kdl(cfg, zgrid_bin='/tmp/"bin"/zgrid', cwd='/tmp/a"b')
        self.assertIn('command="/tmp/\\"bin\\"/zgrid"', kdl)


if __name__ == "__main__":
    unittest.main()
