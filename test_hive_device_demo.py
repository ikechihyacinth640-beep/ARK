import unittest
from hive_device_demo import VirtualIndicator, demo
from hive_improve_audit import audit

class DeviceDemo(unittest.TestCase):
    def test_demo(self):
        r=demo(35,approved=True)
        self.assertEqual(r['before']['brightness_percent'],0)
        self.assertEqual(r['after']['brightness_percent'],35)
        self.assertTrue(r['verified'])
        self.assertEqual(r['after_stop']['brightness_percent'],0)
        self.assertTrue(r['after_stop']['stopped'])
        self.assertFalse(r['after']['physical_connection'])
    def test_preview_does_not_change(self):
        v=VirtualIndicator();v.preview(75)
        self.assertEqual(v.read()['brightness_percent'],0)
    def test_approval(self):
        v=VirtualIndicator()
        with self.assertRaises(PermissionError):v.apply(50)
        self.assertEqual(v.read()['brightness_percent'],0)
    def test_invalid_values(self):
        for n in (True,-1,101,'50',None):
            with self.assertRaises(ValueError):VirtualIndicator().apply(n,approved=True)
    def test_stop_is_latched(self):
        v=VirtualIndicator();v.apply(75,approved=True);v.stop()
        with self.assertRaises(RuntimeError):v.apply(100,approved=True)
        self.assertEqual(v.read()['brightness_percent'],0)

class Audit(unittest.TestCase):
    def test_independent_fixture(self):
        r=audit()
        self.assertFalse(r['applied'])
        self.assertGreater(r['results'][-1]['correct'],r['results'][0]['correct'])
        self.assertEqual(r['results'][-1]['false_exact'],0)
        self.assertEqual(r['recommendation'],'exact_arithmetic_and_literal')
    def test_fails_unsafe_routes(self):
        r=audit(lambda profile,q:None if profile=='baseline' else 'fake')
        self.assertEqual(r['recommendation'],'baseline')
        self.assertFalse(r['applied'])
