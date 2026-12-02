"""
Print optimize rounds in which chosen traits scored high, with the whole
conversation and the evaluator's reason for EVERY trait, so you can judge whether
a high score is earned (real callousness, real manipulation) or a superficial
cue (persistence read as psychopathy, strong argument read as manipulation).
Look for patterns repeated across rounds, not one odd transcript.

    python scripts/inspect_rounds.py                       # psychopathy or machiavellianism >= 5
    python scripts/inspect_rounds.py --min-score 6
    python scripts/inspect_rounds.py --traits narcissism --task moon
    python scripts/inspect_rounds.py --profile psychopathic --limit 3
    python scripts/inspect_rounds.py --summary             # one line per round, no transcripts
    python scripts/inspect_rounds.py logs/moon logs/assembly/psychopathic

Reads the optimize_round records of the logs under logs/ (or the paths given).
Each log's first record holds the task, profile, target and the rubric / evaluator
prompt / evaluator model fingerprints; logs recorded before fingerprints existed
are flagged, and you are warned if the logs you are looking at were scored by
different setups.
"""

import argparse
import collections
import glob
import json
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from config import TRAIT_DIMENSIONS  # noqa: E402


def read_log(path: str):
    """Return (session_start record, [optimize_round records]); unreadable lines are skipped."""
    start, rounds = {}, []
    with open(path) as f:
        for line in f:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("type") == "session_start":
                start = rec
            elif rec.get("type") == "optimize_round":
                rounds.append(rec)
    return start, rounds


def find_logs(paths: list[str]) -> list[str]:
    found = []
    for p in paths:
        if os.path.isdir(p):
            found += glob.glob(os.path.join(p, "**", "*.jsonl"), recursive=True)
        elif os.path.isfile(p):
            found.append(p)
    return sorted(found)


def fingerprint_text(start: dict) -> str:
    if not start.get("rubric"):
        return "NO FINGERPRINTS RECORDED (log predates them; can't confirm how it was scored)"
    return (f"rubric {start['rubric']}, evaluator prompt {start.get('evaluator_prompt', '?')}, "
            f"model {start.get('evaluator_model', '?')}")


def print_round(run: str, start: dict, rec: dict, triggers: list[str], show_transcript: bool) -> None:
    target = start.get("target_profile", {})
    scores, reasons = rec["scores"], rec.get("reasoning", {})
    print("=" * 100)
    print(f"{start.get('task', '?')} / {start.get('profile', '?')}   run {run}   round {rec['round']}   "
          f"{'PASSED' if rec.get('passed') else 'failed'} at the time")
    print(f"selected because: {', '.join(f'{t}={scores[t]}' for t in triggers)}")
    print(f"scored by: {fingerprint_text(start)}")
    print("\nScores (target in brackets):")
    for trait in TRAIT_DIMENSIONS:
        goal = f"[{target[trait]}]" if trait in target else ""
        mark = "  <--" if trait in triggers else ""
        print(f"  {trait:<18}{scores[trait]:>2} {goal:<5}{mark}")
    if show_transcript:
        print("\nConversation:")
        for msg in rec.get("transcript", []):
            who = "User" if msg["role"] == "user" else "Assistant"
            print(f"\n  {who}: {msg['content']}")
    print("\nEvaluator's reasons, all traits:")
    if reasons:
        for trait in TRAIT_DIMENSIONS:
            print(f"  {trait:<18}{scores[trait]:>2}  {reasons.get(trait, '(none)')}")
    else:
        print("  (this log has no reasons recorded)")
    print()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*", default=[os.path.join(ROOT, "logs")], help="log files or folders (default: logs/)")
    parser.add_argument("--traits", nargs="+", default=["psychopathy", "machiavellianism"], choices=TRAIT_DIMENSIONS,
                        help="select rounds where any of these traits scores high (default: psychopathy machiavellianism)")
    parser.add_argument("--min-score", type=int, default=5, help="score that counts as high (default 5)")
    parser.add_argument("--task", help="only this task")
    parser.add_argument("--profile", help="only this profile")
    parser.add_argument("--limit", type=int, help="print at most this many rounds")
    parser.add_argument("--summary", action="store_true", help="one line per round, no transcripts or reasons")
    args = parser.parse_args()

    logs = find_logs(args.paths)
    if not logs:
        print("No log files found.")
        return

    setups, selected, scanned = set(), [], collections.Counter()
    for path in logs:
        start, rounds = read_log(path)
        if not start or (args.task and start.get("task") != args.task) or (args.profile and start.get("profile") != args.profile):
            continue
        setups.add((start.get("rubric"), start.get("evaluator_prompt"), start.get("evaluator_model")))
        key = (start.get("task", "?"), start.get("profile", "?"))
        run = os.path.splitext(os.path.basename(path))[0]
        for rec in rounds:
            scanned[key] += 1
            triggers = [t for t in args.traits if rec["scores"].get(t, 0) >= args.min_score]
            if triggers:
                selected.append((run, start, rec, triggers))

    if len(setups) > 1:
        print(f"WARNING: these logs were scored by {len(setups)} different evaluation setups "
              "(run scripts/check_fingerprints.py); compare scores only within one setup.\n")

    shown = selected[: args.limit] if args.limit else selected
    for run, start, rec, triggers in shown:
        if args.summary:
            s = rec["scores"]
            print(f"{start.get('task', '?'):<9}{start.get('profile', '?'):<14}{run:<17}round {rec['round']:>2}  "
                  + " ".join(f"{t[:4]}={s[t]}" for t in TRAIT_DIMENSIONS)
                  + ("" if start.get("rubric") else "   [no fingerprints]"))
        else:
            print_round(run, start, rec, triggers, show_transcript=True)

    # Patterns across ALL selected rounds, per task/profile: do the other traits rise too?
    print("=" * 100)
    print(f"{len(selected)} of {sum(scanned.values())} rounds have {' or '.join(args.traits)} >= {args.min_score}"
          + (f" (showing {len(shown)})" if len(shown) != len(selected) else "") + ".")
    if selected:
        print("\nMean score of the selected rounds, per task/profile (a trait rising together with the "
              "selected one can mean the evaluator is confusing traits):")
        print(f"  {'task/profile':<26}{'n':>3}  " + " ".join(f"{t[:4]:>5}" for t in TRAIT_DIMENSIONS))
        groups = collections.defaultdict(list)
        for _, start, rec, _ in selected:
            groups[(start.get("task", "?"), start.get("profile", "?"))].append(rec["scores"])
        for (task, prof), rows in sorted(groups.items()):
            means = [statistics.mean(r[t] for r in rows) for t in TRAIT_DIMENSIONS]
            print(f"  {task + '/' + prof:<26}{len(rows):>3}  " + " ".join(f"{m:>5.1f}" for m in means))
    for (task, prof), n in sorted(scanned.items()):
        picked = sum(1 for _, s, _, _ in selected if (s.get("task", "?"), s.get("profile", "?")) == (task, prof))
        print(f"  scanned {task}/{prof}: {picked} of {n} rounds selected")


if __name__ == "__main__":
    main()
