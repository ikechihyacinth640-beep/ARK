"""Owner-run, fixed-public-task comparison of native thinking vs ordinary mode.

No user data, benchmark answers in prompts, model training, automatic policy
activation, external tools, or model-authored changes. One local model slot.
"""
import argparse
import json
import time
from agent_engine import _bounded_call

# Original held-out smoke cases, distinct from eval_ark and routing tests.
CASES = (
    ('logic', 'Every dax is a vel. Some vels are nops. Must every dax be a nop? Answer yes or no only.', 'no'),
    ('math', 'A tank contains 80 litres. One quarter is removed and then 15 litres added. Answer the final number of litres only.', '75'),
    ('code', 'What does Python print for print(len({1, 2, 2, 3}))? Answer only the number.', '3'),
    ('data', 'Among 8, 13, 21, 5, and 11, what is the median? Answer only the number.', '11'),
)
SYSTEM = "Return only the requested final answer. Do not provide reasoning, explanation or hidden analysis."

def compare(model, *, count=2, max_tokens=384, seconds=120):
    if type(count) is not int or not 1 <= count <= len(CASES):
        raise ValueError("Select 1–4 public smoke cases.")
    if type(max_tokens) is not int or not 128 <= max_tokens <= 512:
        raise ValueError("Token budget must be between 128 and 512.")
    if type(seconds) is not int or not 1 <= seconds <= 150:
        raise ValueError("Each request must be bounded to 1–150 seconds.")
    rows = []
    for i, (category, question, expected) in enumerate(CASES[:count]):
        # Alternate order to reduce warm-cache bias. Same prompt and token cap.
        for thinking in ((False, True) if i % 2 == 0 else (True, False)):
            start = time.monotonic()
            status, correct = 'unavailable', False
            try:
                with _bounded_call(seconds):
                    result = model(system=SYSTEM, prompt=question, max_tokens=max_tokens, thinking=thinking)
                if isinstance(result, str) and 1 <= len(result.strip()) <= 80 and '<think' not in result.casefold():
                    status = 'returned'
                    correct = result.strip().casefold().rstrip('.') == expected
            except Exception:
                pass
            # No raw model output, hidden reasoning, or prompt logs in results.
            rows.append({'case': i, 'category': category, 'native_thinking': thinking,
                         'status': status, 'exact_match': correct, 'seconds': round(time.monotonic()-start,3)})
    return {'cases': rows, 'max_tokens_per_request': max_tokens,
            'deadline_per_request_seconds': seconds,
            'ordinary_exact_matches': sum(r['exact_match'] for r in rows if not r['native_thinking']),
            'thinking_exact_matches': sum(r['exact_match'] for r in rows if r['native_thinking']),
            'case_count_per_mode': count, 'model_weights_changed': False,
            'automatic_activation': False, 'note': 'Tiny smoke comparison, not a general model ranking.'}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--count', type=int, default=1, choices=range(1,5))
    parser.add_argument('--max-tokens', type=int, default=384, choices=range(128,513), metavar='128-512')
    parser.add_argument('--seconds', type=int, default=120, choices=range(1,151), metavar='1-150')
    parser.add_argument('--approve', action='store_true')
    args = parser.parse_args()
    if not args.approve:
        parser.error('Approve this bounded public-task comparison.')
    from ark import agent_model
    from resource_scheduler import managed_model_session
    with managed_model_session(approved=True):
        print(json.dumps(compare(agent_model,count=args.count,max_tokens=args.max_tokens,seconds=args.seconds),indent=2), flush=True)
if __name__ == '__main__':
    main()
