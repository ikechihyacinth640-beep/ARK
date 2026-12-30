import json
import unittest
from hive_cloud_inventory import inventory

def entry(name="my-cloud",owner="alice"):
    return {"name":name,"owner":{"login":owner,"private":"secret"},
            "state":"Available","machine":{"cpus":2,"memory_in_bytes":8<<30,"storage_in_bytes":32<<30},
            "ssh_url":"secret","environment_id":"secret","token":"secret"}

class InventoryTests(unittest.TestCase):
    def test_owned_only_and_no_secrets(self):
        r=inventory({"total_count":2,"codespaces":[entry(),entry("other","bob")]},owner="Alice")
        self.assertEqual(r["count"],1)
        self.assertEqual(r["workspaces"][0]["cpu_cores"],2)
        self.assertEqual(r["workspaces"][0]["memory_bytes"],8<<30)
        self.assertTrue(r["read_only"])
        self.assertFalse(r["physical_connection"])
        self.assertNotIn("secret",json.dumps(r))
    def test_empty(self):
        self.assertEqual(inventory({"total_count":0,"codespaces":[]},owner="alice")["count"],0)
    def test_truncated(self):
        self.assertTrue(inventory({"total_count":8,"codespaces":[entry()]},owner="alice")["page_incomplete"])
    def test_bad_inputs(self):
        for data in ({},{"codespaces":[]},{"codespaces":[entry()],"total_count":0},
                     {"total_count":101,"codespaces":[entry()]*101}):
            with self.assertRaises(ValueError):inventory(data,owner="alice")
        with self.assertRaises(ValueError):inventory({"total_count":0,"codespaces":[]},owner="invalid user")
    def test_unknown_state_and_limits(self):
        x=entry(); x["machine"]["cpus"]=True;x["state"]={"secret":True}
        rows=inventory({"total_count":1,"codespaces":[x]},owner="alice")["workspaces"]
        self.assertEqual(rows[0]["state"],"Unknown");self.assertIsNone(rows[0]["cpu_cores"])
    def test_duplicate_and_unsafe_name(self):
        r=inventory({"total_count":3,"codespaces":[entry(),entry(),entry("bad/name")]},owner="alice")
        self.assertEqual(r["count"],1)
