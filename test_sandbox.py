import tempfile
import unittest
from pathlib import Path
from sandbox import command, run, _validate_script


class SandboxTests(unittest.TestCase):
    def test_unapproved_execution_denied(self):
        with self.assertRaises(PermissionError):
            run(Path("anything.py"))

    def test_isolation_flags(self):
        c = command("ark-sandbox-test", Path("/tmp/example"), 10)
        for flag in ("--network=none", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--read-only", "--user=65534:65534", "--pids-limit=64", "--memory=256m", "--pull=never", "--cpus=1"):
            self.assertIn(flag, c)
        self.assertNotIn("--privileged", c)
        self.assertTrue(any("target=/work,readonly" in x for x in c))

    def test_path_scope(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            w = root / "workspace"
            w.mkdir()
            (w / "good.py").write_text("print('okay')")
            (root / "outside.py").write_text("print('outside')")
            self.assertEqual(_validate_script(Path("good.py"), w), w / "good.py")
            with self.assertRaises(ValueError):
                _validate_script(Path("../outside.py"), w)
            (w / "bad.py").symlink_to(root / "outside.py")
            with self.assertRaises(ValueError):
                _validate_script(Path("bad.py"), w)

    def test_timeout(self):
        with self.assertRaises(ValueError):
            command("ark-sandbox-test", Path("/tmp/example"), 61)


if __name__ == "__main__":
    unittest.main()
