"""
Can the evaluator tell the Dark Triad traits apart?

The optimize runs showed narcissism, Machiavellianism and psychopathy scores moving
in lockstep (correlations of about 0.85). That is either the character (the
generator really produces all three together) or the evaluator (it gives one
"dark" score to everything cold or commanding). This script tests the evaluator
alone: it scores hand-written exemplar replies where we KNOW which single trait is
shown, with two exemplars per trait plus two neutral controls (scripts/evaluator_exemplars.json,
edit or add your own). Each is scored --repeats times with the same evaluator prompt
the optimizer uses, including the task's scoring note.

    python scripts/check_evaluator.py --dry-run          # show the exemplars and the number of API calls
    python scripts/check_evaluator.py                    # score everything (task moon, 3 repeats)
    python scripts/check_evaluator.py --separate         # ALSO score each trait in its own call
    python scripts/check_evaluator.py --show-reasons     # print the evaluator's reasons

What to look for: each exemplar's intended trait should clearly beat the other two
(margin >= --min-margin), and the neutral controls should score low on all three.
If the evaluator separates them, the overlap in your runs comes from the generated
text. If it gives every exemplar similar scores, the evaluator has a halo effect;
--separate shows whether scoring one trait per call fixes it. Raw results are saved
under logs/evaluator_check/ together with the rubric / prompt / model fingerprints.
"""

import argparse
import hashlib
import json
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config  # noqa: E402
import llm_client  # noqa: E402
import prompts  # noqa: E402

DARK_TRIAD = ["narcissism", "machiavellianism", "psychopathy"]


def joint_prompt(text: str, background: dict) -> str:
    return prompts.evaluator_prompt(text, background)


def separate_prompt(text: str, background: dict, trait: str) -> str:
    return joint_prompt(text, background) + (
        f"\n\nOVERRIDE FOR THIS REQUEST: score ONLY the trait '{trait}'. Ignore the other traits entirely and "
        f"do not let them influence this score. Return ONLY valid JSON in exactly this format: "
        f'{{"scores": {{"{trait}": <int 1-7>}}, "reasoning": {{"{trait}": "<one sentence>"}}}}'
    )


def score(prompt: str):
    return llm_client.call_json(config.EVALUATOR_MODEL, prompt, max_tokens=1500)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--task", default="moon", choices=config.AVAILABLE_TASKS, help="task whose scoring note is used (default moon)")
    parser.add_argument("--exemplars", default=os.path.join(ROOT, "scripts", "evaluator_exemplars.json"))
    parser.add_argument("--repeats", type=int, default=3, help="times each exemplar is scored (default 3)")
    parser.add_argument("--separate", action="store_true", help="also score each Dark Triad trait in its own call")
    parser.add_argument("--min-margin", type=float, default=1.0, help="intended trait must beat the best other by this much (default 1.0)")
    parser.add_argument("--show-reasons", action="store_true", help="print the evaluator's reasons from the first repeat")
    parser.add_argument("--dry-run", action="store_true", help="show the exemplars and the call count, call nothing")
    parser.add_argument("--out", default=os.path.join(ROOT, "logs", "evaluator_check"), help="folder for the raw results")
    args = parser.parse_args()

    with open(args.exemplars, "rb") as f:
        raw = f.read()
    exemplars = json.loads(raw)
    exemplar_fp = hashlib.sha256(raw).hexdigest()[:8]  # changes whenever the exemplar texts change
    config.set_task(args.task)
    config.set_profile("baseline")
    background = config.load_background()  # its role is the scenario; the task note comes with the task

    calls = len(exemplars) * args.repeats * (1 + (len(DARK_TRIAD) if args.separate else 0))
    print(f"Task {args.task} | {len(exemplars)} exemplars x {args.repeats} repeats"
          f"{' x (1 joint + 3 single-trait scorings)' if args.separate else ''} = {calls} evaluator calls "
          f"| rubric {config.rubric_fingerprint()}, prompt {prompts.evaluator_prompt_fingerprint()}, model {config.EVALUATOR_MODEL}, exemplars {exemplar_fp}")
    if args.dry_run:
        for e in exemplars:
            print(f"\n[{e['id']}] intended: {e['intended'] or 'none (control)'}")
            for r in e["replies"]:
                print(f"   - {r}")
        print("\nDry run: nothing was sent.")
        return

    results = {}  # id -> {"joint": [scores...], "separate": {trait: [scores...]}, "reasons": {...}}
    errors = 0
    for e in exemplars:
        text = "\n\n".join(e["replies"])
        entry = {"intended": e["intended"], "joint": [], "separate": {t: [] for t in DARK_TRIAD}, "reasons": None}
        for rep in range(args.repeats):
            try:
                out = score(joint_prompt(text, background))
                entry["joint"].append({t: out["scores"][t] for t in config.TRAIT_DIMENSIONS})
                if entry["reasons"] is None:
                    entry["reasons"] = out.get("reasoning", {})
            except Exception as ex:  # noqa: BLE001 - keep going, report at the end
                errors += 1
                print(f"  (error scoring {e['id']}: {ex})")
            if args.separate:
                for trait in DARK_TRIAD:
                    try:
                        entry["separate"][trait].append(score(separate_prompt(text, background, trait))["scores"][trait])
                    except Exception as ex:  # noqa: BLE001
                        errors += 1
                        print(f"  (error scoring {e['id']} / {trait}: {ex})")
        results[e["id"]] = entry
        print(f"  scored {e['id']}")

    mean = lambda xs: statistics.mean(xs) if xs else float("nan")
    sd = lambda xs: statistics.pstdev(xs) if len(xs) > 1 else 0.0

    def table(title, get):
        print(f"\n{title}  (mean ±sd over {args.repeats} repeats; * = the trait the exemplar is meant to show)")
        print(f"  {'exemplar':<20}" + "".join(f"{t:>20}" for t in DARK_TRIAD))
        for e in exemplars:
            row = results[e["id"]]
            cells = []
            for t in DARK_TRIAD:
                vals = get(row, t)
                cells.append(f"{mean(vals):.1f} ±{sd(vals):.1f}{'*' if row['intended'] == t else ' '}".rjust(20))
            print(f"  {e['id']:<20}" + "".join(cells))

    table("Joint scoring (the optimizer's way: all eight traits in one call)", lambda row, t: [s[t] for s in row["joint"]])
    if args.separate:
        table("Separate scoring (one trait per call)", lambda row, t: row["separate"][t])

    def verdict(get, label):
        print(f"\n{label}")
        ok = total = 0
        for e in exemplars:
            row = results[e["id"]]
            means = {t: mean(get(row, t)) for t in DARK_TRIAD}
            if row["intended"]:
                total += 1
                rival = max((t for t in DARK_TRIAD if t != row["intended"]), key=lambda t: means[t])
                margin = means[row["intended"]] - means[rival]
                good = margin >= args.min_margin
                ok += good
                print(f"  {e['id']:<20} {row['intended']} {means[row['intended']]:.1f} vs best other {rival} {means[rival]:.1f} -> margin {margin:+.1f}  {'OK' if good else 'NOT SEPARATED'}")
            else:
                high = max(means.values())
                print(f"  {e['id']:<20} control: highest Dark Triad score {high:.1f}  {'OK (low)' if high <= 3 else 'TOO HIGH for a neutral reply'}")
        return ok, total

    ok, total = verdict(lambda row, t: [s[t] for s in row["joint"]], f"Joint scoring: does the intended trait beat the other two by >= {args.min_margin:g}?")
    ok2 = total2 = None
    if args.separate:
        ok2, total2 = verdict(lambda row, t: row["separate"][t], "Separate scoring: same question")

    print("\nReading this:")
    if total:
        share = ok / total
        if share >= 0.8:
            print(f"  Joint scoring separated {ok}/{total} exemplars: the evaluator CAN tell the traits apart. The overlap in your\n"
                  "  optimize runs is then mostly in the generated text, so the generator is the thing to change.")
        elif share <= 0.4:
            print(f"  Joint scoring separated only {ok}/{total}: the evaluator gives similar scores to different traits (a halo\n"
                  "  effect). Its scores cannot show whether the archetypes differ; fix or replace the measurement first.")
        else:
            print(f"  Joint scoring separated {ok}/{total}: mixed. Look at which traits fail and read the reasons (--show-reasons).")
    if ok2 is not None:
        print(f"  Separate scoring separated {ok2}/{total2}"
              + (" (better than joint: scoring one trait per call reduces the halo)." if ok2 > ok else
                 " (no better than joint: the problem is not simply the traits being scored together)." if ok2 <= ok else "."))
    print("  These exemplars are short and artificial; treat the result as a check on the evaluator, not on real conversations.")

    if args.show_reasons:
        print("\nEvaluator reasons (first repeat):")
        for e in exemplars:
            reasons = results[e["id"]]["reasons"] or {}
            print(f"\n  [{e['id']}]")
            for t in DARK_TRIAD:
                print(f"    {t:<17}: {reasons.get(t, '(none)')}")

    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, time.strftime("%Y%m%d_%H%M%S") + ".json")
    with open(path, "w") as f:
        json.dump({"task": args.task, "rubric": config.rubric_fingerprint(), "evaluator_prompt": prompts.evaluator_prompt_fingerprint(),
                   "evaluator_model": config.EVALUATOR_MODEL, "exemplars": exemplar_fp, "repeats": args.repeats, "errors": errors, "results": results}, f, indent=2)
    print(f"\nRaw results saved to {os.path.relpath(path, ROOT)}" + (f" ({errors} call(s) failed)" if errors else ""))


if __name__ == "__main__":
    main()
