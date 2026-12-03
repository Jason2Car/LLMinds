"""
Feedback-controller tuning of a structured persona spec.

Instead of free-text tone notes, the character is defined trait by trait: the generator is
given the rubric's behavior description at each REQUESTED level (config/tasks/<task>/profiles/
<profile>/persona_spec.json), plus the fixed backstory and voice samples. This script measures
the character with the blind evaluator and nudges the REQUESTED levels until the MEASURED
scores sit on the targets. Example: if psychopathy measures 4.6 against a target of 6, request
7 (or 6 -> 7); if narcissism measures 5 against a target of 2, request 1. A trait whose request
is already at 1 or 7 and still misses is SATURATED: prompting cannot move it further, and the
report says so (that is a limit of the generator or the evaluator, not something to keep tuning).

    python scripts/tune_spec.py --profile psychopathic --init --dry-run
    python scripts/tune_spec.py --profile psychopathic --init          # requested = target, then tune
    python scripts/tune_spec.py --profile psychopathic                 # continue from the saved spec
    python scripts/tune_spec.py --profile narcissistic --steps 6 --interviews 3 --tolerance 1

Each step runs --interviews interviews (the task's fixed questions), averages the scores, and
adjusts. A step that makes the distance to target worse is undone and the step size is halved.
Stops when every trait's mean is within --tolerance of its target, after --steps steps, or when
nothing can move. The best measured spec is kept. Logs go to logs/<task>/<profile>/*_spec.jsonl
in the optimize-log format (compare_archetypes.py and check_fingerprints.py read them).
Remove the spec file to go back to tone-notes mode. --optimize refuses to run on a spec profile.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config  # noqa: E402
import prompts  # noqa: E402
from core import evaluator, profile  # noqa: E402
from core.metrics import hits_target, target_distance  # noqa: E402
from core.rounds import run_scored_round  # noqa: E402

ARCHETYPES = {"narcissistic": "narcissism", "machiavellian": "machiavellianism", "psychopathic": "psychopathy"}


def clamp(v):
    return max(1, min(7, int(v)))


def measure(questions, settings, target, interviews, log, step, tag):
    outs = []
    for k in range(1, interviews + 1):
        try:
            out = run_scored_round(questions, settings, target)
        except Exception as exc:  # noqa: BLE001
            print(f"  {tag} interview {k}: ERROR {exc}")
            continue
        ev = out["evaluation"]
        outs.append(out)
        sc = ev["scores"]
        print(f"  {tag} interview {k}/{interviews}: narc {sc['narcissism']} mach {sc['machiavellianism']} "
              f"psych {sc['psychopathy']} | distance {ev['distance']:.2f}")
        log.write(json.dumps({
            "type": "optimize_round", "round": f"{step}{tag[0]}{k}", "transcript": out["transcript"],
            "scores": sc, "reasoning": ev["reasoning"], "misses": ev["misses"], "worst_trait": ev["worst_trait"],
            "distance": ev["distance"], "hits_target": ev["hits_target"], "worst_excess": ev["worst_excess"],
            "passed": evaluator.within_tolerance(ev), "start_tone_notes": out["notes"], "end_tone_notes": out["notes"],
        }) + "\n")
        log.flush()
    if not outs:
        return None
    means = {t: sum(o["evaluation"]["scores"][t] for o in outs) / len(outs) for t in target}
    return means


def adjust(requested, means, target, damp, tol, own):
    """New requested levels: move each out-of-tolerance trait against its measured gap."""
    new, saturated = dict(requested), []
    for t in target:
        gap = means[t] - target[t]
        if abs(gap) <= tol:
            continue
        step = max(1, round(abs(gap) * damp))
        want = requested[t] - step if gap > 0 else requested[t] + step
        if clamp(want) == requested[t]:
            saturated.append(t)
        new[t] = clamp(want)
    return new, saturated


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--task", default="moon", choices=config.AVAILABLE_TASKS)
    ap.add_argument("--profile", required=True, choices=list(ARCHETYPES))
    ap.add_argument("--init", action="store_true", help="write persona_spec.json with requested = target (rounded)")
    ap.add_argument("--steps", type=int, default=6, help="adjustment steps (default 6)")
    ap.add_argument("--interviews", type=int, default=3, help="interviews averaged per measurement (default 3)")
    ap.add_argument("--exchanges", type=int, default=5, help="questions per interview (default 5)")
    ap.add_argument("--tolerance", type=float, default=1.0, help="stop when every trait mean is within this of target (default 1)")
    ap.add_argument("--confirm", type=int, default=6, help="final fresh interviews to re-measure the kept spec (default 6; 0 = skip)")
    ap.add_argument("--log-dir", default=os.path.join(ROOT, "logs"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    config.set_task(args.task)
    config.set_profile(args.profile)
    target = config.load_weights()["target_profile"]
    settings = profile.get_search_settings()
    questions = config.load_questions()[: args.exchanges]
    own = ARCHETYPES[args.profile]

    spec = config.load_persona_spec()
    if args.init:
        spec = {"requested": {t: clamp(round(v)) for t, v in target.items()}, "extra_notes": ""}
    if spec is None:
        sys.exit("No persona_spec.json for this profile. Run with --init to create one from the targets.")
    calls = (args.steps + 1) * args.interviews * (len(questions) + 1) + args.confirm * (len(questions) + 1)
    print(f"{args.task}/{args.profile} | targets {target}\nrequested {spec['requested']}\n"
          f"up to {args.steps} steps x {args.interviews} interviews, about {calls} API calls at most | evaluator rubric "
          f"{config.rubric_fingerprint()}, prompt {prompts.evaluator_prompt_fingerprint()}, "
          f"model {config.EVALUATOR_MODEL}, temperature {config.EVALUATOR_TEMPERATURE}")
    if args.dry_run:
        print("\nDry run: nothing was written or sent.\n\n" + prompts.format_behavior_targets(spec["requested"], prompts.SPEC_HEADING))
        return
    if args.init:
        config.save_persona_spec(spec)
        print("Wrote persona_spec.json")

    folder = os.path.join(args.log_dir, args.task, args.profile)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + "_spec.jsonl")
    with open(path, "w") as log:
        log.write(json.dumps({
            "type": "session_start", "task": args.task, "profile": args.profile, "persona_spec": True,
            "rubric": config.rubric_fingerprint(), "evaluator_prompt": prompts.evaluator_prompt_fingerprint(),
            "evaluator_model": config.EVALUATOR_MODEL, "evaluator_temperature": config.EVALUATOR_TEMPERATURE,
            "target_profile": target, "timestamp": datetime.now(timezone.utc).isoformat(),
        }) + "\n")
        dist = lambda m: target_distance(m, target, (own,))
        print("\n---- Measuring the starting spec ----")
        means = measure(questions, settings, target, args.interviews, log, 0, "start")
        if means is None:
            sys.exit("No interview completed.")
        best_spec, best_means, best_d, damp = dict(spec["requested"]), means, dist(means), 1.0
        for step in range(1, args.steps + 1):
            print(f"\nStep {step}: distance {best_d:.2f}; means " + ", ".join(f"{t[:4]} {best_means[t]:.1f}" for t in target))
            if all(abs(best_means[t] - target[t]) <= args.tolerance for t in target):
                print(f"Every trait is within {args.tolerance:g} of its target: done.")
                break
            new, saturated = adjust(best_spec, best_means, target, damp, args.tolerance, own)
            if saturated:
                print("  SATURATED (request already at the end of the scale and still off target): " + ", ".join(saturated))
            if new == best_spec:
                print("  Nothing left to adjust.")
                break
            print("  requested " + ", ".join(f"{t[:4]} {best_spec[t]}->{new[t]}" for t in target if new[t] != best_spec[t]))
            spec["requested"] = new
            config.save_persona_spec(spec)
            means = measure(questions, settings, target, args.interviews, log, step, "step")
            if means is None:
                continue
            d = dist(means)
            if d < best_d - 0.02:
                print(f"  ACCEPTED: distance {best_d:.2f} -> {d:.2f}")
                best_spec, best_means, best_d = new, means, d
            else:
                print(f"  REJECTED: distance {d:.2f} is not better than {best_d:.2f}; reverting and halving the step size.")
                damp /= 2
            spec["requested"] = dict(best_spec)
            config.save_persona_spec(spec)
        print(f"\nKept spec (distance {best_d:.2f}): {best_spec}")
        if args.confirm:
            print(f"\n---- Re-measuring the kept spec over {args.confirm} fresh interviews ----")
            means = measure(questions, settings, target, args.confirm, log, "final", "final")
            if means:
                print(f"Final distance {dist(means):.2f}\n  {'trait':<18}{'target':>7}{'requested':>10}{'measured':>9}{'gap':>7}")
                for t in target:
                    print(f"  {t:<18}{target[t]:>7}{best_spec[t]:>10}{means[t]:>9.1f}{means[t] - target[t]:>+7.1f}")
    print(f"\nLog: {os.path.relpath(path, ROOT)}")


if __name__ == "__main__":
    main()
