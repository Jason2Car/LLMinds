"""
Check that the logged runs were scored by the same evaluation setup.

Every log's first record holds a fingerprint of the rubric, the evaluator prompt
and the evaluator model. This groups all logs by those three values; runs you
want to compare should land in one group.

    python scripts/check_fingerprints.py            # all logs under logs/
    python scripts/check_fingerprints.py logs/moon  # one folder
"""

import collections
import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "logs")
    groups = collections.defaultdict(list)
    for path in sorted(glob.glob(os.path.join(folder, "**", "*.jsonl"), recursive=True)):
        with open(path) as f:
            first = f.readline()
        try:
            start = json.loads(first)
        except json.JSONDecodeError:
            start = {}
        key = (start.get("rubric"), start.get("evaluator_prompt"), start.get("evaluator_model"), start.get("evaluator_temperature"))
        name = os.path.relpath(path, folder)
        groups[key].append(f"{name} ({start.get('task', '?')}/{start.get('profile', '?')})")

    if not groups:
        print(f"No logs found under {folder}")
        return
    for i, (key, logs) in enumerate(sorted(groups.items(), key=lambda kv: -len(kv[1])), 1):
        rubric, prompt, model, temperature = key
        label = "recorded before fingerprints existed" if rubric is None else f"rubric {rubric}, prompt {prompt}, model {model}, temperature {'default (not recorded)' if temperature is None else temperature}"
        print(f"Group {i}: {len(logs)} log(s) -- {label}")
        for entry in logs:
            print(f"   {entry}")
    print("\n" + ("All logs used the same evaluation setup." if len(groups) == 1
                  else f"{len(groups)} different setups: only compare runs within one group."))


if __name__ == "__main__":
    main()
