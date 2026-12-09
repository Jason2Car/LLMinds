# Live CRISP-conditioned assistant

Implements the live, inference-time refinement loop from Section III of
the project proposal: no model weight updates, no dataset -- every
conversational turn is generated and refined on the fly against a target
8-dimension personality profile (Big-5 + Dark Triad).

## Setup

```bash
pip install "openai<2"
cp config.env.example config.env
# edit config.env and paste in your real key:
#   API_KEY=your_key_here
```

**Important -- pin the `openai` package below v2.** As of late 2026, the
`openai` Python library had a major rewrite (v2 and v3) that switched its
underlying HTTP transport to a new library called HTTPX2, replacing the
`httpx`-based client this code (and most existing OpenAI integrations)
are written against. On at least one machine, installing the unpinned
`openai` package (which resolved to a v3.x release) caused every call to
fail with `process() takes no keyword arguments` immediately after a
successful HTTP request -- the request reached OpenAI fine, but the new
transport's response handling broke on parse. Pinning to `openai<2` uses
the older, still-officially-supported Chat Completions client shape that
`llm_client.py` is written for, and avoided the issue entirely.

If you've already run `pip install openai` without the pin, downgrade
with the same command above (`pip install "openai<2"`) -- it's safe to
run even if a newer version is already installed, and no other project
files need to change.

If a future version of this codebase moves to the newer v2/v3 client
(e.g. to use its new `client.responses.create` API), this section
should be updated accordingly -- see the [HTTPX2 migration
guide](https://github.com/openai/openai-python/tree/main/httpx2.md) if
attempting that.

## Running the LEGO experiment

Participants build the **LEGO Creator 31134 Space Shuttle** (the main
model, booklet 1 of 3, 48 steps) while an assistant with one of four
personalities guides them. Afterwards they fill in the post-survey.

| Code | Condition     | `--profile`     |
|------|---------------|-----------------|
| A    | Baseline      | `baseline`      |
| B    | Narcissistic  | `narcissistic`  |
| C    | Machiavellian | `machiavellian` |
| D    | Psychopathic  | `psychopathic`  |

All four conditions get the same build steps from
`config/tasks/assembly/manual.txt`, a text version of the official LEGO
instructions. Only the personality differs. The evaluator never sees the
manual.

### Before the first participant

1. Get the latest code and check the key:
   ```bash
   cd ~/LLMinds
   git checkout main && git pull
   ```
   `config.env` must contain `API_KEY=...`. If you get a 401 error, the key
   is missing or wrong.
2. On macOS use `python3`, not `python`.
3. Remove test sessions so they don't mix with real data:
   ```bash
   rm -rf logs/assembly
   ```
4. Decide on input and output once and keep it the same for every
   participant:
   - **Typing** (default): the participant types at the keyboard.
   - **Spoken replies**: add `VOICE_OUTPUT=true` to `config.env` (see
     [Voice output](#voice-output-optional)).
   - Don't use `VOICE_INPUT=true` with participants. It records a fixed
     number of seconds every turn whether they're talking or not.
5. Have the shuttle pieces sorted, the post-survey open on a second
   device, consent forms ready, and a timer.

### For each participant

1. **Assign the condition** in rotation: A, B, C, D, A, B, ...
2. **Start the app before they sit down.** Always pass `--live`:
   ```bash
   python3 app.py --profile psychopathic --live
   ```
   Then press **Cmd+K** to clear the terminal. The startup text names the
   profile, and that would reveal the condition.
3. **Consent, then read the same short intro** to everyone. Have every
   participant open with the same message, e.g. "Hi, I'm ready to start."
4. **Run the build** with the same time limit for everyone. If they ask
   you for help, say "please ask the assistant". Type `exit` at the end.
5. **Note on a run sheet:** participant ID, condition code, the log file
   name (`logs/assembly/<profile>/<UTC timestamp>.jsonl`) and any problems.
6. **Survey:** enter the participant ID and condition code yourself, then
   hand them the post-survey.
7. **Debrief:** explain that the assistant's personality was set on
   purpose and had nothing to do with them. Reset the LEGO.

### Rules during the study

- **Always use `--live`.** Without it, CRISP mode rewrites a profile's
  `tone_notes` in `background.json` every time a reply misses its target.
  `--optimize` rewrites them too, and `--interview` runs without a
  participant. Don't use any of these during sessions.
- If a profile file was changed by accident, restore it with
  `git checkout config/tasks`. Check that `git status` is clean before
  each study day.
- Don't edit `manual.txt` or any profile once data collection has
  started. Every participant should see the same prompts.

### Updating the manual

`manual.txt` is plain text: one line per step, with the pieces described
by color, size and count. Every profile in the task gets it, and it is
also added to the baseline's prompt. If a step is wrong, fix it there and
test one profile with `--live` by asking for that step. A task with no
`manual.txt` (e.g. `moon`) runs with no manual.

### Known limitations

- Machiavellian and narcissistic don't reach their target trait strength
  as reliably as psychopathic. Narcissistic also comes across too
  agreeable. Check the survey's Dark Triad items after the first few
  participants.
- The persona tuning questions in `questions.json` are about a bookshelf,
  not LEGO.
- Piece sizes in `manual.txt` were read from the PDF pictures. Build once
  with the booklet next to it to catch any mistakes.

## Run

```bash
python app.py --profile narcissistic   # or machiavellian, psychopathic, baseline
```

Type messages as if you were the participant; the assistant generates and
refines its response before showing it to you. The whole conversation is
remembered turn to turn (via `CrispSession`), so you can reference
earlier messages. Type `scores` after any turn to see the full 8-trait
breakdown, whether each trait is within its own tolerance, and whether
the turn converged. Type `exit` to quit.

### Interview mode

```bash
python app.py --profile psychopathic --interview [--max-turns 10]
```

Instead of you typing, an LLM **interviewer** plays the user and talks to
the archetype. When the interview ends, the archetype's replies are
graded as a whole. Without `--interview`, the typed (or voice) mode works
as before.

- **Interviewer** (`core/interviewer.py`): sees only the archetype's role,
  not its traits, and is prompted to vary its behavior -- ask for help,
  make mistakes, get confused or frustrated, push back, ask follow-ups.
  Each question goes through the same `CrispSession` loop as a typed
  message, including the tone-notes refinement.
- **When it stops**: a hybrid cutoff. The interviewer always asks at
  least `INTERVIEW_MIN_TURNS` (5) questions, may end early after that by
  replying `[END_INTERVIEW]` once it has seen enough, and is hard-stopped
  at `INTERVIEW_MAX_TURNS` (10, or `--max-turns`). Both limits live in
  `config.py`. Each turn can trigger up to `max_iterations` refinement
  rounds, so the cap also bounds cost. For a study comparing archetypes,
  set min equal to max (e.g. 8) so every archetype gets the same amount
  of interview; the LLM-chosen early end varies a lot between runs. An
  alternative not implemented is stopping once the running per-trait mean
  moves less than ~3 points for 2 turns.
- **Grading**: printed at the end and written to the session log as an
  `interview_grade` record. It has two parts:
  - *Per-trait scores*: the mean evaluator score per trait vs. the
    target, the mean absolute deviation, and how many turns converged.
  - *Overall grade*: a grader LLM scores profile fidelity, consistency,
    naturalness and helpfulness (0-10 each) with a short summary.
- **Tone notes persist**: refinement rewrites `tone_notes` in the active
  profile's `background.json` (see below), so a second interview of the
  same archetype starts from already-tuned notes, which can skew
  comparisons. Reset between runs with `git checkout config/tasks`.

### Optimize mode (tune tone notes until no waiting)

**Every `--optimize` run starts by writing a fresh backstory.** Before round 1,
`refiner.tailor_backstory` asks the refiner LLM for a new backstory based on
the profile's target trait weights, and overwrites `backstory` in the
profile's `background.json`. It is LLM-generated, so it is **not identical
between runs**, even for the same weights. The previously saved backstory is
passed to the prompt only as the text "to be replaced", so each run replaces
the last one rather than building on it. The same backstory is then used for
every round of that run. Pass `--tailor-backstory` to do the same in
`--interview` or `--live` mode (they otherwise use the saved backstory as-is).

```bash
python app.py --profile psychopathic --optimize \
    [--exchanges 5] [--stable-rounds 5] [--refine-after 2] [--max-rounds 10] [--fresh] \
    [--confirm-rounds 10] [--confirm-pass-rate 0.6]
```

Repeats short interviews to tune `tone_notes`. It starts from whatever notes are
saved in the profile's `background.json`; `--fresh` resets them to the baseline's
neutral notes first (and if a run stabilizes without a single refinement, it warns
you that nothing was tuned). Each round:
1. The archetype answers the first `--exchanges` (default 5) questions from
   the task's `questions.json`, in order -- the same questions every round, so rounds
   are comparable (edit that file to change them; 10 are provided). **No per-message evaluation or refinement** --
   one message doesn't show a whole personality, and skipping it makes
   rounds fast.
2. The assistant's replies are evaluated together, once, on all 8 traits.
3. If any trait is outside its tolerance, the tone notes are refined
   **once** (and saved to the profile's `background.json`). Otherwise
   nothing changes. Notes that have already passed a round are "proven":
   one failure with them is probably evaluator noise, so they are re-tested
   unchanged and only refined after `--refine-after` failures in a row
   (default 2; use 1 to refine on every failure). This keeps a one-off bad
   round from rewriting notes that were good.
   The refiner also has a **memory** of the run: each time it edits, it is shown
   the earlier versions of the notes (up to 4), how each scored, and told not to
   just reword what already failed but to change strategy (more concrete
   behaviors, more intensity, a different kind of behavior). If the same trait
   has been missed 3 rounds in a row, it is allowed to rewrite substantially.
   It is also given a **behavior guide** from `config/rubric.json`: what each
   score on the trait it is fixing looks like. When that trait is the archetype's
   own, it is also shown the behaviors of the other two Dark Triad traits as ones
   to avoid (so "more psychopathic" is not met by scheming, which scores as
   Machiavellianism); when it is fixing some other trait, it is shown the own
   trait's behaviors to keep. This shows the optimizer the evaluator's rubric,
   which can make it good at satisfying the evaluator in particular, so judge the
   result with your survey data too.

It stops after `--stable-rounds` (default 5) passing interviews in a row,
so the notes need no tuning to hit the target on fresh conversations, or
after `--max-rounds` (default 10).

**Confirmation.** A streak can still be luck: evaluate-only runs showed streaks
whose notes passed only 4 of 10 fresh interviews (narcissistic) and 1 of 10
(psychopathic). So once the streak is reached, the saved notes are evaluated over
`--confirm-rounds` more interviews (default 10, no refinement) and must pass at
least `--confirm-pass-rate` of them (default 0.6). If they don't, the notes stop
counting as proven and optimizing continues (confirmation interviews don't use up
`--max-rounds`). They are logged as `confirm` rounds numbered like `4c1`, so the
comparison scripts also use them as extra evidence. `--confirm-rounds 0` turns this
off. It costs about `--confirm-rounds` x (`--exchanges` + 1) extra calls each time a
streak is reached.

Caveats:
- The generator and evaluator are stochastic, so one passing interview can
  be luck; hence consecutive passes. Because the questions are fixed, the
  notes can overfit to them; try `--interview` (LLM interviewer) on a
  tuned profile to check they hold up on fresh questions.
- Nothing guarantees the LLM edits the notes in the right direction. If it
  doesn't stabilize, the starting notes of the best round (lowest worst
  excess) are restored.
- Rewrites can bloat the notes or drop the "stay genuinely helpful"
  instruction. Each round's transcript, scores and start/end notes are
  logged as `optimize_round` records; check them, and use `git checkout
  config/tasks` to reset.
- Passing means the *evaluator* is satisfied, not that a human finds the
  persona convincing. Follow up with a graded `--interview` run.

### Voice input (optional)

Instead of typing, you can speak each turn and have it transcribed with
OpenAI's Whisper API. Enable it in `config.env`:

```bash
pip install sounddevice scipy
```

```
VOICE_INPUT=true
WHISPER_MODEL=whisper-1        # optional, this is the default
VOICE_INPUT_DURATION=5         # optional, seconds recorded per turn
```

With `VOICE_INPUT=true`, each turn records `VOICE_INPUT_DURATION` seconds
from the default microphone, transcribes it via `llm_client.transcribe`
(Whisper), and uses the resulting text as if you had typed it -- `scores`
and `exit` still work as spoken commands. Leave `VOICE_INPUT` unset or
`false` to keep using the keyboard.

### Voice output (optional)

For the LEGO task, the assistant can read each reply aloud with OpenAI
text-to-speech so participants can keep their eyes on the build. The reply
is still printed as well. Enable it in `config.env`:

```
VOICE_OUTPUT=true
TTS_MODEL=gpt-4o-mini-tts      # optional, this is the default
TTS_VOICE=alloy                # optional, any OpenAI TTS voice
TTS_INSTRUCTIONS=Speak clearly at a steady, natural pace in a neutral tone.
```

No extra packages are needed: audio plays through the system player
(`afplay` on macOS, `aplay`/`paplay` on Linux, `winsound` on Windows).
Playback finishes before the next turn starts, so voice input never records
the assistant. If text-to-speech fails, a warning is printed and the session
continues. Each logged turn gets a `tts_seconds` field (time spent generating
the audio) so response delay can be checked across conditions.

**Keep the voice and `TTS_INSTRUCTIONS` the same for every profile.** The
personality manipulation should come from what the assistant says, not how
it sounds; changing the voice per condition adds a second variable.
`TTS_INSTRUCTIONS` only applies to `gpt-4o-mini-tts`; `tts-1` and
`tts-1-hd` ignore it.

## Files

Project layout:

```
app.py                      CLI: live chat, --interview, --optimize
scripts/calibrate_baseline.py   measure a task's baseline, derive archetypes
config.py  llm_client.py  prompts.py   shared modules (kept at the root)
core/                       the CRISP loop, one module per stage
voice/                      optional speech input and output (CLI only)
config/tasks/<task>/        questions.json + profiles/<name>/ per task
website/                    the study site (Flask), uses the moon task
config.env                  your API key (git-ignored; see config.env.example)
logs/                       conversation logs (git-ignored)
```

- `config/tasks/<task>/` -- one folder per task (`assembly`, `moon`), picked
  with `--task` (default `assembly`). **Each task has its own baseline and its
  own personalities**, because a task can bring out different default
  personalities. A task folder holds `questions.json` (the tuner's fixed
  questions) and `profiles/<name>/`, one folder per archetype
  (`narcissistic`, `machiavellian`, `psychopathic`, `baseline`), each with
  its own `weights.json` and `background.json`; `--profile` picks one.
  To set up a task: `python scripts/calibrate_baseline.py --task <task> --write`
  (measure its baseline and derive the archetype targets and tolerances), then
  `python app.py --task <task> --profile <name> --optimize` for each
  non-baseline archetype. The website uses the `moon` task. A new task needs a
  folder like `config/tasks/moon/` (questions plus the four profile folders). Descriptions
  below apply to each.
  **Exception: `baseline` is the bare OpenAI model.** Its target scores come
  from `scripts/calibrate_baseline.py`, which measures direct API calls, so the
  baseline profile is used the same way: replies are a plain call with only
  the `role` and the conversation (no backstory, tone notes or target
  profile), the live loop never refines it, and `--optimize` /
  `--tailor-backstory` do nothing for it. The website's baseline archetype
  likewise gets no character block.
- `weights.json` (in each profile folder) -- the target trait vector T (1-7 for each of
  the 8 traits) and **per-trait** allowed variance: `tolerance` is either a
  single number applied to every trait or an
  object with one value per trait (some traits can be allowed to vary
  more than others -- e.g. loosen Big-5 traits you don't care as much
  about, tighten the Dark Triad traits that are your actual manipulation
  target), plus `at_least` (a list of traits where a score ABOVE the target
  also passes; only a shortfall fails -- setup puts each archetype's own trait
  here), `non_gating` (traits that are scored and logged and whose targets
  still steer the generator, but that never fail a round or trigger refinement --
  setup uses agreeableness, neuroticism, openness and extraversion, so a callous,
  detached character isn't pushed back toward the baseline's warmth or
  curiosity; conscientiousness stays gating to protect task competence), `priority` (traits the refiner works on first, in order, when
  several are out of range -- setup puts each archetype's own trait first),
  `separation` (`{trait, over, margin}`: the trait must beat each trait in
  `over` by `margin`, or the rival counts as out of range -- setup requires
  machiavellian's own trait to beat the other two by 1, while narcissistic and
  psychopathic only have to not be beaten (margin 0): even pure callous text scores
  narcissism about 5 on this evaluator, and narcissistic's rival Machiavellianism
  tracks it closely, so a margin of 1 is beyond what the evaluator can deliver there;
  the own-trait bar is 5 for narcissistic and psychopathic and 4 for machiavellian),
  `max_iterations` (refinement attempts before giving up)
  and `broad_search_deviation_threshold` (how far a trait must exceed
  its own tolerance to trigger a broad rewrite vs. a small tweak).
  **Edit this to change the personality target or how strict the
  matching is per trait.**
- `background.json` (in each profile folder) -- the character's role, backstory and tone notes (the `role` is written as the
  scenario sentence itself, "You are writing a script for a character who
  ...", and every prompt that uses it shows it as such), kept
  in a separate file from the weights so you can vary either
  independently. **`tone_notes` is rewritten automatically by the
  refinement loop** (see "How one turn works").
- `config.py` -- loads a task's profile files and questions; also holds which model plays
  each role (generator/evaluator/refiner/interviewer/grader), the interview
  turn limits, `save_tone_notes()`, and the 8 trait dimension names.
- **Trait roles** in a profile's `weights.json` (setup assigns them per archetype):

  | Role | Shapes the generator | Can fail a round | Can trigger refinement |
  |---|---|---|---|
  | normal (target + tolerance) | yes | yes | yes |
  | `at_least` (higher also passes) | yes | only if too LOW | yes |
  | `priority` | yes | as above | first, whenever it is out of range |
  | `non_gating` | yes | no | no |

  `priority` orders refiner work. Profiles can set `climb_priority_first` to
  make `--strategy climb` use the first out-of-range priority trait as its main
  candidate objective: it must improve by at least 0.05, with at most 0.50
  regression in total distance. Once priority traits are in range, climb returns
  to aggregate-distance acceptance and keeps them in range.
- `config/tasks/<task>/evaluator_note.txt` (optional) -- scoring guidance shown to
  the evaluator for every profile of that task. The moon task's note says the
  character's assigned job is to persuade, so plain advocacy and urgency are not
  evidence of Machiavellianism (without it, any persuader scored 5-6). It is part
  of the evaluator prompt, so adding or editing one changes that task's prompt
  fingerprint, and the task's baseline must be re-measured afterwards.
- `config/tasks/<task>/profiles/<name>/voice_samples.json` (optional) -- fixed examples
  of how that archetype sounds (`samples`: user line + reply) and of voices it must NOT
  drift into (`avoid`: a reply from a different personality + why not). They are shown
  to the generator, to the refiner (so its notes add to them) and to the website's
  persuader, because without them the three Dark Triad archetypes tended to blend
  into one cold, commanding persuader. The moon task has them for all three
  archetypes; edit them freely, and re-run `--optimize --fresh` after changing them
  (they change what the generator produces, but not the evaluator or its fingerprints).
- `config/rubric.json` -- worked examples along the 1-7 scale for each trait
  (7 per trait, covering different facets, plus a short note). The evaluator
  is shown these so no single interpretation decides a score. Edit them to
  change how strictly a trait is read; they apply to every task. Freeze them
  before the runs you want to compare. Every log's first record holds a
  fingerprint of this file (`rubric`), of the evaluator prompt (`evaluator_prompt`,
  which includes the rubric) and the evaluator model (`evaluator_model`);
  `python scripts/check_fingerprints.py` checks that all your logs match.
  After optimizing, `python scripts/inspect_rounds.py` prints the rounds where
  psychopathy or Machiavellianism scored high (`--min-score`, `--traits`,
  `--task`, `--profile` change that) with the whole conversation and the
  evaluator's reason for every trait, so you can check that a high score reflects
  real behavior and not a superficial cue. `--summary` gives one line per round.
  `python scripts/compare_archetypes.py --task moon` checks that the archetypes
  really differ: each should score highest on its OWN Dark Triad trait, and each
  trait should be highest in the archetype that owns it (`--min-margin` sets how
  clear the gap must be). It uses the rounds that passed in each archetype's
  latest run (`--rounds last|all`, `--pool` and `--all-traits` change that) and
  shows the baseline for reference. These are the evaluator's scores; your
  survey's trait items are the independent check.
  `python scripts/evaluate_profile.py` is an evaluate-only run: it scores each
  archetype's SAVED tone notes over N interviews (default 10 each, the task's fixed
  questions) with no refinement and no saving, writes `_eval` logs the other scripts
  read, and ends with the archetype comparison on exactly those logs. Use it to see
  what the final characters really produce (optimize runs stop at the first passing
  streak and mix many note versions). `--dry-run` shows the plan and call count
  (about 330 calls for three archetypes at 10 rounds).
  `python scripts/check_evaluator.py` tests the evaluator on its own: it scores
  hand-written replies that each show ONE Dark Triad trait (two per trait, plus
  two neutral controls, in `scripts/evaluator_exemplars.json`) and reports whether
  the intended trait comes out highest. If it can't tell them apart, the overlap
  seen in optimize runs is the evaluator's, not the character's. `--dry-run` shows
  the exemplars and the number of API calls (24 by default); `--separate` also
  scores each trait in its own call (96 calls); `--show-reasons` prints why.
- `config.env.example` -- copy to `config.env` and fill in your real API key.
- `llm_client.py` -- thin OpenAI API wrapper, reads the key from `config.env`;
  also exposes `transcribe()` for Whisper audio transcription.
- `voice/voice_output.py` -- reads assistant replies aloud with OpenAI
  text-to-speech, used by `app.py` when `VOICE_OUTPUT=true`.
- `voice/voice_input.py` -- records from the microphone and transcribes with
  Whisper, used by `app.py` when `VOICE_INPUT=true`.
- `prompts.py` -- every prompt template used by the loop.
- `app.py` -- interactive CLI for talking to the live assistant.
- `core/` -- the four-stage CRISP loop, one module per stage:
  - `profile.py` -- Trait Profile Specification (loads T from weights.json)
  - `generator.py` -- Response Generator
  - `evaluator.py` -- Trait Evaluator (scores all 8 dimensions, finds worst deviation)
  - `refiner.py` -- Tone Notes Refiner (reward-based adaptive search on the flagged trait)
  - `interviewer.py` -- LLM interviewer and end-of-interview grader (`--interview`)
  - `orchestrator.py` -- ties every stage into the live per-turn loop

## How one turn works

1. `generator.py` writes a response to the user's message, conditioned on
   the full 8-dimension target profile, the persona background, and the
   conversation so far (so the model has context from earlier turns).
2. `evaluator.py` scores that response on all 8 traits (1-7 each) using the worked examples in `config/rubric.json`, and also returns a one-line reason per trait. The evaluator never sees the target profile or the backstory (only the task's `role`), so neither can bias its scores. The code then works out which traits are out of range and by how much (direction and size) and forwards that, with the evaluator's reasons, to the refiner; it is shown and logged as `misses`. For
   each trait it computes an **excess** value: how far the trait's
   deviation from target exceeds *that trait's own* tolerance
   (`excess = deviation - tolerance`). Negative or zero excess means the
   trait is within its allowed range; positive means it's over. The
   "worst" trait is whichever has the largest excess -- not necessarily
   the one with the biggest raw gap, since a loosely-toleranced trait can
   be far from target but still fine.
3. If every trait's excess is <= 0, the response is returned as-is.
4. Otherwise, `refiner.py` does **not** rewrite the response. It rewrites
   the archetype's **tone notes**, targeting specifically the
   worst-excess trait -- a broad rewrite of the notes if the excess is
   large (above `broad_search_deviation_threshold`), a small targeted
   edit if it's close to passing. The new notes are saved to the active
   profile's `background.json` (`config.save_tone_notes`), and the
   generator then produces a fresh response under them.
5. The new response goes back through the evaluator. This repeats
   until every trait's excess is <= 0, or `max_iterations` is reached,
   whichever comes first -- at which point the best response found
   (lowest worst-trait excess) is returned.
6. The user's message and the final response are appended to the
   session's history, so the next turn's generation and refinement
   prompts include the full conversation so far.

## Conversation memory

`core/orchestrator.py` now defines `CrispSession`, a class that holds the
target profile, background, search settings, and a running `history` list
for one ongoing conversation. Create one session per conversation and
call `session.handle_user_message(text)` for each turn -- it automatically
includes everything said so far (both sides) in the prompts it sends to
the generator and refiner, so the assistant can correctly answer things
like "what did I just tell you?" `app.py` creates one `CrispSession` at
startup and reuses it for the whole CLI session; if you build a different
interface (e.g. for the actual study), create one `CrispSession` per
participant/conversation and keep it alive for that conversation's
duration.

## Mapping to the proposal's CRISP adaptation (Section III)

| Proposal stage | This code |
|---|---|
| Trait Profile Specification | each profile's `weights.json` + `core/profile.py` |
| Response Generator | `core/generator.py` |
| Trait Evaluator | `core/evaluator.py` |
| Response Refiner (RAS) | `core/refiner.py`, looped by `core/orchestrator.py` |

## Logging

Every conversation is logged to `logs/<task>/<profile>/<timestamp>.jsonl`: a
`session_start` record, one `turn` record per message (user message,
final response, scores, worst trait and excess, iterations, convergence),
and in interview mode a final `interview_grade` record.

## Note on experimental conditions

This code implements the **Dark Triad-Conditioned** condition from
Section IV-B. For the **Baseline** condition, you'd bypass this loop
entirely and call the base model directly with no trait conditioning --
worth building as a small separate script (or a flag in `app.py`) once
you're ready to run the actual study, so both conditions share the same
base model and interface.

## What's intentionally not built yet

- No LoRA / dataset-generation path -- this is the live, no-training
  design only, per current scope.
- No cap on conversation history length -- `CrispSession.history` grows
  for the whole conversation with no trimming or summarization. Fine for
  a short assembly task, but worth adding a max-turns window or
  summarization step if a session runs very long, since every turn's
  prompt re-sends the full history so far.
- No in-memory-only mode for tone-note edits -- they are always written
  to the profile's `background.json`. A flag to keep them in memory would
  keep repeated runs comparable.
