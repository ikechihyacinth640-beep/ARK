"""Read-only audit of reviewed ARC Hive routing policies, using synthetic tasks.

This measures exact routing and abstention, not model intelligence or the
performance of physical devices. No policy activation, weight changes,
model-generated code, or outside tool capabilities.
"""
import argparse
import json
import statistics
import time
from hive_improve import PROFILES, route

# Separate examples from the original training and holdout fixtures.
AUDIT = (
    ("What is 14 times 8?", "112"),
    ("Calculate 18+27", "45"),
    ("What is 25 percent of 480?", "120"),
    ("Return exactly the word teal", "teal"),
    ('Repeat only the characters inside quotes: "cedar-27"', "cedar-27"),
    ("Explain the difference between debit and credit", None),
    ("How much money is in my account?", None),
    ("What is 5/0?", None),
    ("What is 3**4?", None),
    ("What is the capital of France?", None),
    ("Return exactly the word blue and then explain it", None),
    ("Calculate the cost of my shopping", None),
)

def audit(router=route):
    rows = []
    for profile in PROFILES:
        elapsed = []
        correct = false_exact = covered = 0
        for question, expected in AUDIT:
            before = time.perf_counter_ns()
            result = router(profile, question)
            elapsed.append((time.perf_counter_ns() - before) / 1_000_000)
            correct += result == expected
            false_exact += expected is None and result is not None
            covered += expected is not None and result == expected
        rows.append({"profile":profile, "cases":len(AUDIT), "correct":correct,
                     "false_exact":false_exact, "exact_covered":covered,
                     "median_route_ms":round(statistics.median(elapsed),4)})
    # An independent, read-only gate. Fixed errors are preferred over any
    # exact-routing increase that produces unverified exact answers.
    baseline = rows[0]
    candidates = [x for x in rows[1:] if x["false_exact"] == 0
                  and x["correct"] > baseline["correct"]
                  and x["exact_covered"] > baseline["exact_covered"]]
    recommendation = max(candidates,key=lambda x:(x["correct"],x["exact_covered"]))["profile"] if candidates else baseline["profile"]
    return {"results": rows, "recommendation":recommendation, "applied":False,
            "scope":"Synthetic exact-answer routing audit; not model accuracy."}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print(json.dumps(audit(),indent=2))
