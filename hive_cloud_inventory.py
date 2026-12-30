"""Read-only import of an owner-supplied GitHub Codespaces inventory.

The owner obtains the JSON from GitHub's authenticated account endpoint.
This module has no network access, credentials, SSH, scanning, execution,
provisioning, start/stop, model tool registration, or remote device control.
"""
import argparse
import json
import re
import sys

MAX_BYTES = 2_000_000
LOGIN = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?")
NAME = re.compile(r"[a-zA-Z0-9._-]{1,128}")
STATES = {"Available", "Shutdown", "Starting", "ShuttingDown", "Created",
          "Queued", "Provisioning", "Rebuilding", "Unavailable", "Deleted",
          "Archived", "Failed", "Unknown", "Updating", "Exporting"}


def inventory(data, *, owner):
    if type(owner) is not str or not LOGIN.fullmatch(owner):
        raise ValueError("Provide your own GitHub account name.")
    if type(data) is not dict or type(data.get("codespaces")) is not list:
        raise ValueError("Expected a Codespaces account inventory object.")
    entries = data["codespaces"]
    total = data.get("total_count")
    if type(total) is not int or total < len(entries) or len(entries) > 100:
        raise ValueError("Invalid or oversized inventory page.")
    result = []
    seen = set()
    for item in entries:
        if type(item) is not dict or type(item.get("owner")) is not dict:
            continue
        login = item["owner"].get("login")
        # Exclude entries outside the selected account for this demonstration.
        if type(login) is not str or login.casefold() != owner.casefold():
            continue
        name = item.get("name")
        if type(name) is not str or not NAME.fullmatch(name) or name in seen:
            continue
        state = item.get("state")
        if type(state) is not str or state not in STATES:
            state = "Unknown"
        machine = item.get("machine")
        machine = machine if type(machine) is dict else {}
        def number(key, maximum):
            v = machine.get(key)
            return v if type(v) is int and 0 < v <= maximum else None
        result.append({"id":name,"state":state,
                       "cpu_cores":number("cpus",256),
                       "memory_bytes":number("memory_in_bytes",1<<42),
                       "storage_bytes":number("storage_in_bytes",1<<46)})
        seen.add(name)
    return {"provider":"GitHub Codespaces","owner":owner,"count":len(result),
            "reported_total":total,"page_incomplete":total>len(entries),
            "workspaces":result,"read_only":True,"physical_connection":False,
            "source":"owner-supplied authenticated GitHub inventory export",
            "note":"Input is a snapshot, not independently authenticated here. No connection or control established."}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--owner",required=True)
    args=p.parse_args()
    try:
        raw=sys.stdin.buffer.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:raise ValueError("Inventory export exceeds size limit.")
        print(json.dumps(inventory(json.loads(raw),owner=args.owner),indent=2))
    except (ValueError,TypeError) as exc:
        p.exit(1, "Invalid Codespaces export; no inventory imported.\n")
if __name__=="__main__":main()
