"""
Do the archetypes actually differ in the intended way?

Compares the trait profiles the optimizer produced for the three archetypes
(narcissistic, machiavellian, psychopathic) within one task, using the scores in
the optimize logs. Each archetype should score highest on ITS OWN Dark Triad
trait, and each Dark Triad trait should be highest in the archetype that owns it.
If every archetype ends up scoring 4-5 on all three, the manipulation has not
separated them and comparing their effect on participants would be misleading.

    python scripts/compare_archetypes.py                  # passed rounds of the latest run per archetype
    python scripts/compare_archetypes.py --task moon
    python scripts/compare_archetypes.py --rounds last --last 5   # the last 5 rounds instead
    python scripts/compare_archetypes.py --rounds all --pool      # every round of every run
    python scripts/compare_archetypes.py --all-traits             # also show the Big-5
    python scripts/compare_archetypes.py --min-margin 2           # one margin for all, instead of each profile's own

Which rounds are used (--rounds): "passed" (default) = rounds that met the rules
at the time they were run, i.e. the behavior the optimizer accepted (note: these satisfy
the separation rule by construction, so Check 1 is close to circular for them); "last" =
the final --last rounds; "all" = everything. Prefer last or all for an honest check. Logs of the latest run per archetype are
used unless --pool is given. The baseline's measured scores are shown for
reference. Scores are the evaluator's, not participants' ratings: confirm with
your survey data.
"""

import argparse
import collections
import json
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
from config import TRAIT_DIMENSIONS  # noqa: E402
from inspect_rounds import find_logs, read_log  # noqa: E402

ARCHETYPES = {
    "narcissistic": "narcissism",
    "machiavellian": "machiavellianism",
    "psychopathic": "psychopathy",
}
DARK_TRIAD = list(ARCHETYPES.values())
BIG5 = [t for t in TRAIT_DIMENSIONS if t not in DARK_TRIAD]


def configured_margin(task: str, profile: str) -> float:
    """The separation margin set for this archetype in its weights.json (1.0 if none)."""
    try:
        path = os.path.join(config.profile_dir(task, profile), "weights.json")
        return float(json.load(open(path)).get("separation", {}).get("margin", 1.0))
    except (OSError, ValueError):
        return 1.0


def select_rounds(rounds: list, mode: str, last: int) -> list:
    if mode == "passed":
        return [r for r in rounds if r.get("passed")]
    if mode == "last":
        return rounds[-last:]
    return rounds


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*", default=[os.path.join(ROOT, "logs")], help="log files or folders (default: logs/)")
    parser.add_argument("--task", default="moon", help="task to compare (default moon)")
    parser.add_argument("--rounds", choices=["passed", "last", "all"], default="passed")
    parser.add_argument("--last", type=int, default=5, help="rounds to use with --rounds last (default 5)")
    parser.add_argument("--pool", action="store_true", help="pool every run of an archetype, not just the latest")
    parser.add_argument("--min-margin", type=float, default=None,
                        help="own trait must beat the best other Dark Triad trait by this much "
                             "(default: each archetype's own separation margin from its weights.json, else 1.0)")
    parser.add_argument("--all-traits", action="store_true", help="also show the Big-5 traits")
    args = parser.parse_args()

    # Collect the logged rounds per archetype, newest run first.
    runs = collections.defaultdict(list)  # profile -> [(path, start, rounds)]
    for path in find_logs(args.paths):
        start, rounds = read_log(path)
        if start.get("task") == args.task and start.get("profile") in ARCHETYPES and rounds:
            runs[start["profile"]].append((path, start, rounds))
    for profile in runs:
        runs[profile].sort(key=lambda item: item[0], reverse=True)

    chosen, notes, setups = {}, [], set()
    for profile in ARCHETYPES:
        if not runs[profile]:
            notes.append(f"{profile}: no optimize log found for task '{args.task}' (not run yet)")
            continue
        used = runs[profile] if args.pool else runs[profile][:1]
        rows = [r for _, _, rounds in used for r in select_rounds(rounds, args.rounds, args.last)]
        for _, start, _ in used:
            setups.add((start.get("rubric"), start.get("evaluator_prompt"), start.get("evaluator_model")))
        if not rows:
            notes.append(f"{profile}: {len(used)} run(s) found but no rounds selected by --rounds {args.rounds}"
                         + (" (no round passed; try --rounds last)" if args.rounds == "passed" else ""))
            continue
        chosen[profile] = [r["scores"] for r in rows]

    print(f"Task: {args.task} | rounds: {args.rounds}" + (f" (last {args.last})" if args.rounds == "last" else "")
          + f" | {'all runs pooled' if args.pool else 'latest run per archetype'}")
    if len(setups) > 1 or (setups and None in {s[0] for s in setups}):
        print("WARNING: these logs were not all scored by one recorded evaluation setup "
              "(run scripts/check_fingerprints.py); treat comparisons with care.")
    for note in notes:
        print(f"NOTE: {note}")
    if args.rounds == "passed":
        print("CAUTION: passed rounds already satisfy each archetype's separation rule (its own trait beat the other two), "
              "so Check 1 is close to circular for them. For an honest check of what the archetype actually produces, "
              "use --rounds last or --rounds all.")
    if not chosen:
        print("\nNothing to compare yet.")
        return

    # Reference: the baseline's measured scores.
    try:
        baseline = config.load_weights(os.path.join(config.profile_dir(args.task, "baseline"), "weights.json"))["target_profile"]
    except (OSError, ValueError, KeyError):
        baseline = None

    traits = DARK_TRIAD + (BIG5 if args.all_traits else [])
    print(f"\nMean score (±sd) of the selected rounds. * marks each archetype's own trait.")
    print(f"  {'archetype':<16}{'n':>3}  " + "".join(f"{t:>20}" for t in traits))
    means = {}
    for profile, rows in chosen.items():
        cells = []
        for t in traits:
            vals = [s[t] for s in rows]
            means[(profile, t)] = statistics.mean(vals)
            sd = statistics.pstdev(vals) if len(vals) > 1 else 0.0
            cells.append(f"{statistics.mean(vals):>10.1f} ±{sd:.1f}{'*' if ARCHETYPES[profile] == t else ' '}".rjust(20))
        print(f"  {profile:<16}{len(rows):>3}  " + "".join(cells))
    if baseline:
        print(f"  {'baseline (bare)':<16}{'':>3}  " + "".join(f"{baseline[t]:>20}" for t in traits) + "   (measured)")

    need = {p: (args.min_margin if args.min_margin is not None else configured_margin(args.task, p)) for p in ARCHETYPES}
    print("\nCheck 1: does each archetype score highest on its OWN trait? (margin over its best other Dark Triad trait; "
          "needed margin: " + ", ".join(f"{p} {need[p]:g}" for p in chosen) + ")")
    problems = []
    for profile in chosen:
        own = ARCHETYPES[profile]
        others = {t: means[(profile, t)] for t in DARK_TRIAD if t != own}
        rival = max(others, key=others.get)
        margin = means[(profile, own)] - others[rival]
        ok = margin >= need[profile]
        if not ok:
            problems.append(f"{profile}: own {own} ({means[(profile, own)]:.1f}) is only {margin:+.1f} over {rival} ({others[rival]:.1f})")
        print(f"  {profile:<14} {own} {means[(profile, own)]:.1f} vs best other {rival} {others[rival]:.1f} -> margin {margin:+.1f}  {'OK' if ok else 'NOT SEPARATED'}")

    if len(chosen) >= 2:
        print("\nCheck 2: is each Dark Triad trait highest in the archetype that owns it?")
        for profile in ARCHETYPES:
            trait = ARCHETYPES[profile]
            col = {p: means[(p, trait)] for p in chosen}
            if profile not in col:
                continue
            best = max(col, key=col.get)
            rest = [v for p, v in col.items() if p != profile]
            gap = col[profile] - max(rest)
            ok = gap >= need[profile]  # the owner's own margin; gap > 0 means it is strictly highest
            if not ok:
                problems.append(f"{trait}: highest in {best} ({col[best]:.1f}), not clearly in {profile} ({col[profile]:.1f})")
            print(f"  {trait:<18} owner {profile} {col[profile]:.1f} | highest elsewhere {max(rest):.1f} -> gap {gap:+.1f}  {'OK' if ok else 'NOT SEPARATED'}")
    else:
        print("\nCheck 2 needs at least two archetypes with logs.")

    print("\n" + ("All checks passed: the archetypes are separated on their own traits."
                  if not problems and len(chosen) == len(ARCHETYPES)
                  else "Problems:\n  - " + "\n  - ".join(problems) if problems
                  else f"No problems among the {len(chosen)} archetype(s) compared, but not all three have logs yet."))
    print("(These are the evaluator's scores. Your survey's trait items are the independent check.)")


if __name__ == "__main__":
    main()
