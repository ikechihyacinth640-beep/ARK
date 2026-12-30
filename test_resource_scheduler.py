from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

import resource_scheduler as rs


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "scheduler"
        self.good = dict(memory_available_bytes=6 * rs.GIB, cpu_capacity=2,
                         disk_available_bytes=10 * rs.GIB, model_port_occupied=False,
                         lease={"active": False, "workload": None})

    def test_plan_good(self):
        with patch.object(rs, "status", return_value=self.good):
            self.assertTrue(rs.plan("android_build", self.root)["ready"])
            self.assertTrue(rs.plan("inference", self.root)["ready"])

    def test_plan_blocks_busy_low_ram_and_disk(self):
        bad = dict(self.good, memory_available_bytes=rs.GIB,
                   disk_available_bytes=0, model_port_occupied=True,
                   lease={"active": True, "workload": "inference"})
        with patch.object(rs, "status", return_value=bad):
            p = rs.plan("android_build", self.root)
            self.assertFalse(p["ready"])
            self.assertEqual(len(p["blockers"]), 4)

    def test_no_approval_no_side_effect(self):
        with self.assertRaises(PermissionError):
            with rs.workload_lease("inference", root=self.root): pass
        self.assertFalse(self.root.exists())
        with self.assertRaises(PermissionError):
            rs.run_model()

    def test_mutual_exclusion_and_cleanup(self):
        with patch.object(rs, "status", return_value=self.good):
            with rs.workload_lease("inference", approved=True, root=self.root):
                self.assertEqual(rs._lease_status(self.root), {"active": True, "workload": "inference"})
                with self.assertRaises(rs.ResourceError):
                    with rs.workload_lease("android_build", approved=True, timeout_seconds=0, root=self.root): pass
            self.assertFalse(rs._lease_status(self.root)["active"])
            with rs.workload_lease("android_build", approved=True, root=self.root):
                self.assertEqual(rs._lease_status(self.root)["workload"], "android_build")
        self.assertFalse(rs._lease_status(self.root)["active"])

    def test_released_on_exception(self):
        with patch.object(rs, "status", return_value=self.good):
            with self.assertRaises(RuntimeError):
                with rs.workload_lease("inference", approved=True, root=self.root):
                    raise RuntimeError("worker failure")
        self.assertFalse(rs._lease_status(self.root)["active"])

    def test_resource_failure_releases_lease(self):
        with patch.object(rs, "status", return_value=dict(self.good, model_port_occupied=True)):
            with self.assertRaises(rs.ResourceError):
                with rs.workload_lease("android_build", approved=True, root=self.root): pass
        self.assertFalse(rs._lease_status(self.root)["active"])

    def test_symlink_state_rejected(self):
        self.root.symlink_to(Path(self.tmp.name))
        with self.assertRaises(rs.ResourceError):
            rs._lease_status(self.root)

    def test_hardlink_lock_rejected(self):
        self.root.mkdir(mode=0o700)
        file = Path(self.tmp.name) / "unrelated"
        file.write_text("untouched")
        file.chmod(0o600)
        os.link(file, self.root/"workload.lock")
        with self.assertRaises(rs.ResourceError):
            rs._open_lock(self.root)
        self.assertEqual(file.read_text(), "untouched")

    def test_managed_model_fixed_command_timeout(self):
        proc = Mock()
        proc.wait.side_effect = [subprocess.TimeoutExpired("fixed",1),0]
        proc.poll.return_value = None
        proc.returncode = 0
        with patch.object(rs, "status", return_value=self.good), patch.object(rs,"_trusted_file"), patch.object(rs.subprocess,"Popen", return_value=proc) as spawn:
            outcome = rs.run_model(approved=True, seconds=1, root=self.root)
            self.assertTrue(outcome["timed_out"])
            proc.terminate.assert_called_once()
            proc.kill.assert_not_called()
            command, = spawn.call_args.args
            self.assertEqual(command[0], str(rs.MODEL_EXE))
            self.assertEqual(command[command.index("-m")+1], str(rs.MODEL_FILE))
            self.assertEqual(command[command.index("--host")+1], "127.0.0.1")
            self.assertFalse(spawn.call_args.kwargs["shell"])
            self.assertEqual(set(spawn.call_args.kwargs["env"]), {"PATH","LANG"})
        self.assertFalse(rs._lease_status(self.root)["active"])

    def test_session_no_approval_no_side_effect(self):
        with patch.object(rs.subprocess, "Popen") as spawn:
            with self.assertRaises(PermissionError):
                with rs.managed_model_session(root=self.root): pass
            spawn.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_session_lifecycle_and_minimal_environment(self):
        proc = Mock()
        proc.poll.return_value = None
        with patch.object(rs, "status", return_value=self.good), patch.object(rs, "_trusted_file"), patch.object(rs, "_health_ready", return_value=True) as health, patch.object(rs.subprocess, "Popen", return_value=proc) as spawn:
            with rs.managed_model_session(approved=True, root=self.root) as session:
                self.assertTrue(session["ready"])
                self.assertEqual(session["base_url"], "http://127.0.0.1:8080")
                self.assertEqual(rs._lease_status(self.root)["workload"], "inference")
                proc.terminate.assert_not_called()
            health.assert_called_once()
            proc.terminate.assert_called_once()
            self.assertEqual(set(spawn.call_args.kwargs["env"]), {"PATH", "LANG"})
            self.assertEqual(spawn.call_args.kwargs["stdout"], subprocess.DEVNULL)
            self.assertFalse(spawn.call_args.kwargs["shell"])
        self.assertFalse(rs._lease_status(self.root)["active"])

    def test_session_cleans_on_worker_error(self):
        proc = Mock()
        proc.poll.return_value = None
        with patch.object(rs, "status", return_value=self.good), patch.object(rs,"_trusted_file"), patch.object(rs,"_health_ready",return_value=True), patch.object(rs.subprocess,"Popen",return_value=proc):
            with self.assertRaisesRegex(RuntimeError, "worker failed"):
                with rs.managed_model_session(approved=True,root=self.root):
                    raise RuntimeError("worker failed")
            proc.terminate.assert_called_once()
        self.assertFalse(rs._lease_status(self.root)["active"])

    def test_session_no_takeover_when_port_occupied(self):
        with patch.object(rs,"status",return_value=dict(self.good,model_port_occupied=True)), patch.object(rs.subprocess,"Popen") as spawn:
            with self.assertRaises(rs.ResourceError):
                with rs.managed_model_session(approved=True,root=self.root): pass
            spawn.assert_not_called()

    def test_session_early_exit(self):
        proc = Mock()
        proc.poll.return_value = 1
        with patch.object(rs,"status",return_value=self.good),patch.object(rs,"_trusted_file"),patch.object(rs.subprocess,"Popen",return_value=proc),patch.object(rs,"_health_ready") as health:
            with self.assertRaisesRegex(rs.ResourceError,"exited before readiness"):
                with rs.managed_model_session(approved=True,root=self.root): pass
            health.assert_not_called()
            proc.terminate.assert_not_called()
        self.assertFalse(rs._lease_status(self.root)["active"])

    def test_session_startup_timeout(self):
        proc = Mock()
        proc.poll.return_value = None
        with patch.object(rs,"status",return_value=self.good),patch.object(rs,"_trusted_file"),patch.object(rs.subprocess,"Popen",return_value=proc),patch.object(rs,"_health_ready",return_value=False),patch.object(rs.time,"monotonic",side_effect=[0,0,2]):
            with self.assertRaisesRegex(rs.ResourceError,"startup timed out"):
                with rs.managed_model_session(approved=True,startup_timeout=1,root=self.root): pass
            proc.terminate.assert_called_once()
        self.assertFalse(rs._lease_status(self.root)["active"])

    def test_health_is_fixed_direct_loopback(self):
        connection = Mock()
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"status":"ok"}'
        with patch.object(rs.http.client,"HTTPConnection",return_value=connection) as factory:
            self.assertTrue(rs._health_ready(.5))
            factory.assert_called_once_with("127.0.0.1",8080,timeout=.5)
            self.assertEqual(connection.request.call_args.args,("GET","/health"))
            response.status=302
            self.assertFalse(rs._health_ready(.5))
            response.status=200
            response.read.return_value=b"x"*4097
            self.assertFalse(rs._health_ready(.5))

    def test_invalid_bounds(self):
        with self.assertRaises(ValueError): rs.plan("sh")
        with self.assertRaises(ValueError): rs.run_model(approved=True,seconds=0)
        with self.assertRaises(ValueError): rs.run_model(approved=True,context_tokens=50)

    def test_cli_plan_read_only(self):
        result = subprocess.run([sys.executable, str(Path(rs.__file__)), "plan", "android_build"],
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["workload"], "android_build")


if __name__ == "__main__":
    unittest.main()
