"""ARC Hive's in-memory virtual indicator demo.

The simulator has no physical device, serial bus, network, shell, GPIO,
driver loading, or connection to ARC's model or tool registry.
"""
import argparse
import json

class VirtualIndicator:
    def __init__(self):
        self._level = 0
        self._stopped = False

    def read(self):
        return {"device":"virtual_indicator", "simulated":True,
                "brightness_percent":self._level, "stopped":self._stopped,
                "physical_connection":False}

    def preview(self, value):
        if type(value) is not int or not 0 <= value <= 100:
            raise ValueError("Brightness must be an integer from 0 to 100.")
        if self._stopped:
            raise RuntimeError("Virtual indicator is stopped.")
        return {"current":self._level,"proposed":value,"simulated":True}

    def apply(self,value,*,approved=False):
        if approved is not True:
            raise PermissionError("Approve the simulated change.")
        self.preview(value)
        self._level = value
        return self.read()

    def stop(self):
        self._level = 0
        self._stopped = True
        return self.read()


def demo(value,*,approved=False):
    device = VirtualIndicator()
    before = device.read()
    preview = device.preview(value)
    changed = device.apply(value,approved=approved)
    verified = changed["brightness_percent"] == value
    after_stop = device.stop()
    return {"before":before,"preview":preview,"after":changed,
            "verified":verified,"after_stop":after_stop,
            "notice":"In-memory display only; no physical hardware was connected."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brightness",type=int,default=35)
    parser.add_argument("--approve",action="store_true")
    args=parser.parse_args()
    try:
        print(json.dumps(demo(args.brightness,approved=args.approve),indent=2))
    except (ValueError,PermissionError,RuntimeError) as exc:
        parser.exit(1,str(exc)+"\n")
