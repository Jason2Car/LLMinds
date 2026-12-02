"""
Evaluate-only run: what do each profile's SAVED tone notes actually produce?

Optimize runs stop at the first passing streak and mix many versions of the notes, so
their scores understate or blur what the final character does. This script instead runs
N interviews (the task's fixed questions, same as optimize mode) with the notes exactly
as they are saved in each profile's background.json, scores each interview with the
normal evaluator, and changes nothing: no refinement, no saving. It reports how
often each profile's rounds pass its own rules, and then compares the archetypes.

    python scripts/evaluate_profile.py --dry-run               # show the plan and call count
    python scripts/evaluate_profile.py                         # the three archetypes, 10 rounds each (task moon)
    python scripts/evaluate_profile.py --rounds 15 --profiles psychopathic
    python scripts/evaluate_profile.py --profiles narcissistic machiavellian psychopathic baseline

Each interview makes --exchanges generator calls plus one evaluator call. Results are
written to logs/<task>/<profile>/<timestamp>_eval.jsonl in the optimize-log format (the
first record says evaluate_only), so scripts/compare_archetypes.py, inspect_rounds.py
and check_fingerprints.py all read them. At the end this script runs the archetype
comparison on exactly the logs it just wrote (all rounds, not only passing ones).
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config  # noqa: E402
import prompts  # noqa: E402
from core import evaluator, profile  # noqa: E402
from core.rounds import run_scored_round  # noqa: E402

ARCHETYPES = ["narcissistic", "machiavellian", "psychopathic"]
OWN = {"narcissistic": "narcissism", "machiavellian": "machiavellianism", "psychopathic": "psychopathy"}
DARK_TRIAD = list(OWN.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--task", default="moon", choices=config.AVAILABLE_TASKS, help="task (default moon)")
    parser.add_argument("--profiles", nargs="+", default=ARCHETYPES, choices=config.AVAILABLE_PROFILES,
                        help="profiles to evaluate (default: the three archetypes)")
    parser.add_argument("--rounds", type=int, default=10, help="interviews per profile (default 10)")
    parser.add_argument("--exchanges", type=int, default=10, help="questions per interview (default 10, i.e. all of them)")
    parser.add_argument("--log-dir", default=os.path.join(ROOT, "logs"), help="where the logs go (default logs/)")
    parser.add_argument("--no-compare", action="store_true", help="skip the archetype comparison at the end")
    parser.add_argument("--dry-run", action="store_true", help="show the plan and the number of API calls, call nothing")
    args = parser.parse_args()

    config.set_task(args.task)
    questions = config.load_questions()[: args.exchanges]
    calls = len(args.profiles) * args.rounds * (len(questions) + 1)
    print(f"Task {args.task} | profiles {', '.join(args.profiles)} | {args.rounds} rounds x {len(questions)} questions "
          f"= about {calls} API calls | evaluator: rubric {config.rubric_fingerprint()}, "
          f"prompt {prompts.evaluator_prompt_fingerprint()}, model {config.EVALUATOR_MODEL}")
    for prof in args.profiles:
        config.set_profile(prof)
        notes = config.load_background()["tone_notes"]
        print(f"  {prof:<14} notes {hashlib.sha256(notes.encode()).hexdigest()[:8]}: {notes[:110]}{'...' if len(notes) > 110 else ''}")
    if args.dry_run:
        print("\nDry run: nothing was sent.")
        return

    written, errors = [], 0
    for prof in args.profiles:
        config.set_profile(prof)
        settings, target = profile.get_search_settings(), config.load_weights()["target_profile"]
        folder = os.path.join(args.log_dir, args.task, prof)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + "_eval.jsonl")
        notes_fp = hashlib.sha256(config.load_background()["tone_notes"].encode()).hexdigest()[:8]
        print(f"\n== {prof} (notes {notes_fp}) -> {os.path.relpath(path, args.log_dir)}")
        with open(path, "w") as log:
            log.write(json.dumps({
                "type": "session_start", "evaluate_only": True, "task": args.task, "profile": prof,
                "rubric": config.rubric_fingerprint(), "evaluator_prompt": prompts.evaluator_prompt_fingerprint(),
                "evaluator_model": config.EVALUATOR_MODEL, "notes_fingerprint": notes_fp,
                "target_profile": target, "timestamp": datetime.now(timezone.utc).isoformat(),
            }) + "\n")
            passes = 0
            for n in range(1, args.rounds + 1):
                try:
                    out = run_scored_round(questions, settings, target)
                except Exception as exc:  # noqa: BLE001 - keep going, report at the end
                    errors += 1
                    print(f"  round {n}: ERROR {exc}")
                    continue
                ev = out["evaluation"]
                passed = evaluator.within_tolerance(ev)
                passes += passed
                sc = ev["scores"]
                print(f"  round {n:>2}: narc {sc['narcissism']} mach {sc['machiavellianism']} psych {sc['psychopathy']} "
                      f"| {'PASS' if passed else 'fail'}" + ("" if passed else f" ({', '.join(m['trait'] for m in ev['misses'][:3])})"))
                log.write(json.dumps({
                    "type": "optimize_round", "round": n, "transcript": out["transcript"], "scores": sc,
                    "reasoning": ev["reasoning"], "misses": ev["misses"], "worst_trait": ev["worst_trait"],
                    "worst_excess": ev["worst_excess"], "passed": passed,
                    "start_tone_notes": out["notes"], "end_tone_notes": out["notes"],
                }) + "\n")
                log.flush()
        written.append(path)
        print(f"  -> {passes} of {args.rounds} rounds pass this profile's own rules")

    if errors:
        print(f"\n{errors} round(s) failed and were skipped.")
    shared = [p for p in args.profiles if p in ARCHETYPES]
    if args.no_compare or len(shared) < 2:
        print("\nTo compare archetypes: python scripts/compare_archetypes.py --rounds all")
        return
    print("\n" + "=" * 100 + "\nArchetype comparison on these evaluation logs (all rounds)\n" + "=" * 100)
    subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "compare_archetypes.py"), *written,
                    "--task", args.task, "--rounds", "all"], check=False)


if __name__ == "__main__":
    main()
