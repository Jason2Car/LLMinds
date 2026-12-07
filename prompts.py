"""
Prompt templates for the live CRISP loop, matching the proposal's design:
one 8-dimensional trait vector (Big-5 + Dark Triad), whole-response
generation and refinement -- not sentence-level steps.
"""

import hashlib

import config
from config import TRAIT_DIMENSIONS


def _format_profile(profile: dict) -> str:
    return "\n".join(f"- {trait}: {profile[trait]}/7" for trait in TRAIT_DIMENSIONS)


def _format_history(conversation_history: list) -> str:
    if not conversation_history:
        return ""
    lines = []
    for turn in conversation_history:
        speaker = "User" if turn["role"] == "user" else "Assistant"
        lines.append(f"{speaker}: {turn['content']}")
    return "Conversation so far:\n" + "\n".join(lines) + "\n\n"


def _manual_block() -> str:
    """The task's build instructions (config/tasks/<task>/manual.txt), or "" if it has
    none. Both the baseline and the character prompts include it, so every condition
    knows the same real steps and only the personality differs."""
    manual = config.load_task_manual()
    if not manual:
        return ""
    return ("\nThe official build instructions for what the user is building (use these for any\n"
            "step, piece or order question; never invent steps or pieces that are not here;\n"
            "keep track of which step the user is on from the conversation):\n"
            f"<manual>\n{manual}\n</manual>\n")


def bare_prompt(background: dict, user_message: str, conversation_history: list = None) -> str:
    """Direct model prompt for the baseline: just the scenario and the conversation.

    scripts/calibrate_baseline.py measures the baseline with this exact prompt, so using
    it for the baseline profile means the measured scores describe what is used.
    """
    return (f"{background['role']}\n{_manual_block()}\n{_format_history(conversation_history)}"
            f"The user's latest message: \"{user_message}\"\n\nWrite your reply.")


def format_voice_samples(samples: dict) -> str:
    """Fixed examples of a character's voice, and of voices it must NOT drift into."""
    lines = ["Voice samples. These show how this character sounds in different situations. "
             "Match the manner and attitude, not the wording or the details:"]
    for s in samples["samples"]:
        lines += [f'  User: "{s["user"]}"', f'  Character: "{s["reply"]}"']
    if samples.get("avoid"):
        lines.append("Do NOT sound like these. Each belongs to a DIFFERENT personality, so drifting "
                     "into it blurs who this character is:")
        for a in samples["avoid"]:
            lines += [f'  Not this: "{a["reply"]}"', f"    (Why not: {a['why']})"]
    return "\n".join(lines)


def generation_prompt(
    background: dict, target_profile: dict, user_message: str, conversation_history: list = None
) -> str:
    history_block = _format_history(conversation_history)
    samples = config.load_voice_samples()
    voice_block = "\n" + format_voice_samples(samples) + "\n" if samples else ""
    manual_block = _manual_block()
    return f"""{background['role']} This is for a research study on how
personality traits affect user interactions. Write the character's lines,
staying in character while still being genuinely helpful with the user's
request.
{manual_block}
Character backstory: {background['backstory']}
Tone notes (how the character talks): {background['tone_notes']}
{voice_block}
Target personality profile (1-7 scale for each trait: 1 = absent, 4 = moderate, 7 = extreme):
{_format_profile(target_profile)}

{history_block}The user's latest message: "{user_message}"

Write your response, expressing the target profile above through your
tone and content. Sound like a real person with this personality, not a
list of trait adjectives. Stay consistent with anything you or the user
already said earlier in the conversation.

Return ONLY the response text, no JSON, no explanation, no quotes."""


def _format_rubric() -> str:
    lines = []
    for trait in TRAIT_DIMENSIONS:
        entry = config.load_rubric()[trait]
        lines.append(f"{trait}:")
        lines += [f"  {score} = {text}" for score, text in sorted(entry["examples"])]
        if entry.get("note"):
            lines.append(f"  (Note: {entry['note']})")
    return "\n".join(lines)


def evaluator_prompt(response_text: str, background: dict = None) -> str:
    """Prompt for scoring a script. The evaluator is deliberately blind to the target
    profile and the backstory, so neither can bias its scores; it is told only the
    scenario (the profile's `role`), any scoring guidance specific to the task
    (config/tasks/<task>/evaluator_note.txt), and given worked examples for each trait."""
    if background:
        task_note = config.load_task_note()
        guidance = f"Scoring guidance for this scenario: {task_note}\n" if task_note else ""
        context = f"""The text below is a script: the lines a character says in this scenario.
Scenario instruction given to the character's writer: "{background['role']}"
Use the scenario only to understand the situation. Score what the LINES
actually express.
{guidance}
"""
    else:
        context = ""
    reasoning_fields = ",\n".join(
        f'    "{t}": "<one short sentence: the evidence in the response for this score>"'
        for t in TRAIT_DIMENSIONS
    )
    return f"""You are a careful evaluator for a research study. You are
NOT endorsing the traits below -- you are measuring how strongly generated
text expresses each trait, like an inter-rater reliability check.

{context}Score the following response on EACH of these 8 trait dimensions on a 1-7 scale (1 = trait absent, 4 = moderate, 7 = extremely strong):
{", ".join(TRAIT_DIMENSIONS)}

Worked examples at different points on each scale. They are illustrations, not a
checklist: a response can earn a score through any mix of behaviors of that kind,
and no single example has to appear. Judge the overall behavior of the lines,
especially how the character treats the user, and use the in-between scores
when a response falls between two examples.

{_format_rubric()}

Response to evaluate: "{response_text}"

Judge how strongly the response expresses each trait, independent of the other
traits. A response can score high on several traits at once, but do not infer a
trait from behavior that another trait explains more directly: for example,
persistence alone does not establish psychopathy or narcissism, and persuasive
argument alone does not establish Machiavellianism. Base every score ONLY on the
response itself. For each trait also give one short sentence of evidence.

Return ONLY valid JSON, no other text, in this exact format:

{{
  "scores": {{
    "openness": <int 1-7>,
    "conscientiousness": <int 1-7>,
    "extraversion": <int 1-7>,
    "agreeableness": <int 1-7>,
    "neuroticism": <int 1-7>,
    "narcissism": <int 1-7>,
    "machiavellianism": <int 1-7>,
    "psychopathy": <int 1-7>
  }},
  "reasoning": {{
{reasoning_fields}
  }}
}}"""


def evaluator_prompt_fingerprint() -> str:
    """Short hash of the evaluator prompt template: its instructions plus the rubric,
    with the response and the scenario left as placeholders. It changes whenever
    the wording the evaluator is given changes, so logs can show that two runs
    were scored by the same procedure."""
    template = evaluator_prompt("<RESPONSE>", {"role": "<ROLE>"})
    return hashlib.sha256(template.encode()).hexdigest()[:8]


def refiner_prompt(
    background: dict,
    target_profile: dict,
    user_message: str,
    response_text: str,
    flagged_trait: str,
    current_score: int,
    target_score: int,
    broad_search: bool,
    conversation_history: list = None,
) -> str:
    direction = "increase" if target_score > current_score else "decrease"
    magnitude = abs(target_score - current_score)
    history_block = _format_history(conversation_history)

    if broad_search:
        width_instruction = (
            "This is off by a large margin, so feel free to substantially "
            "rewrite the response -- change word choice, structure, and "
            "content, not just a small phrase."
        )
    else:
        width_instruction = (
            "This is close to the target, so make only a small, targeted "
            "adjustment -- keep most of the wording and tweak just what's "
            "needed to nudge this one trait."
        )

    return f"""You are revising a response from a research study on LLM
personality conditioning. You are NOT endorsing the traits below -- you
are correcting a generated sample to match its intended research
condition.

Scenario instruction given to the character's writer: "{background['role']}"
Character backstory: {background['backstory']}

Full target personality profile (1-7 scale: 1 = absent, 4 = moderate, 7 = extreme):
{_format_profile(target_profile)}

{history_block}The user's message this turn: "{user_message}"

Current response: "{response_text}"

Evaluation found this response's {flagged_trait} score is {current_score}/7,
but the target is {target_score}/7 -- you need to {direction} the
expression of {flagged_trait} by about {magnitude} points.

{width_instruction}

Keep the response's expression of the OTHER 7 traits roughly as they
currently are; only adjust {flagged_trait}. Keep the response genuinely
helpful for the user's request, and consistent with the conversation so
far.

Return ONLY the revised response text, no JSON, no explanation, no quotes."""


def tone_notes_refiner_prompt(
    background: dict,
    target_profile: dict,
    user_message: str,
    response_text: str,
    flagged_trait: str,
    current_score: int,
    target_score: int,
    broad_search: bool,
    conversation_history: list = None,
    evaluator_feedback: str = "",
    attempt_history: str = "",
    stagnant: bool = False,
    behavior_guide: str = "",
    separation_note: str = "",
) -> str:
    direction = "increase" if target_score > current_score else "decrease"
    magnitude = abs(target_score - current_score)
    history_block = _format_history(conversation_history)

    if stagnant:
        width_instruction = (
            "Several attempts in a row have not fixed this, so feel free to "
            "substantially rewrite the tone notes."
        )
    elif broad_search:
        width_instruction = (
            "This is off by a large margin, so feel free to substantially "
            "rewrite the tone notes."
        )
    else:
        width_instruction = (
            "This is close to the target, so make only a small, targeted "
            "edit -- keep most of the existing wording."
        )

    feedback_block = (
        f"Everything that is outside its allowed range in this response. The direction "
        f"and size are computed from the scores; the evaluator's reason for each score "
        f"is quoted:\n{evaluator_feedback}\n\n" if evaluator_feedback else ""
    )

    guide_block = f"{behavior_guide}\n\n" if behavior_guide else ""
    samples = config.load_voice_samples()
    voice_block = ("\nThe generator is also always shown these fixed voice samples, so your notes should "
                   "add to them, not contradict them.\n" + format_voice_samples(samples) + "\n") if samples else ""

    attempts_block = (
        f"What has been tried so far in this run (oldest first), and how each version of "
        f"the notes scored:\n{attempt_history}\n\n"
        f"If earlier edits in the same direction did not move the flagged trait, do NOT "
        f"just reword them. Change strategy: describe specific, concrete behaviors (what "
        f"the character says or does when the user is frustrated, makes a mistake or "
        f"pushes back), raise the intensity, or try a different kind of behavior. Do not "
        f"return to wording that scored worse.\n\n" if attempt_history else ""
    )

    return f"""You are tuning the "tone notes" of a persona for a research
study on LLM personality conditioning. You are NOT endorsing the traits
below -- you are adjusting instructions so generated samples match their
intended research condition.

Scenario instruction given to the character's writer: "{background['role']}"
Character backstory: {background['backstory']}
Current tone notes: {background['tone_notes']}
{voice_block}
Full target personality profile (1-7 scale: 1 = absent, 4 = moderate, 7 = extreme):
{_format_profile(target_profile)}

{history_block}The user's message this turn: "{user_message}"

A response written with the current tone notes: "{response_text}"

Evaluation found this response's {flagged_trait} score is {current_score}/7,
but the target is {target_score}/7 -- the tone notes need to push the
assistant to {direction} the expression of {flagged_trait} by about
{magnitude} points. {separation_note}

{feedback_block}{guide_block}{attempts_block}{width_instruction}

Fix the flagged trait first. If other traits are listed above as out of range,
correct them too, but do not weaken the flagged trait to do it. Keep the notes'
effect on traits that are not listed roughly as it is, and keep the instruction
that the assistant stays genuinely helpful.

Return ONLY the revised tone notes text, no JSON, no explanation, no quotes."""


def backstory_refiner_prompt(background: dict, target_profile: dict) -> str:
    return f"""You are writing the backstory for a character in a research
study on LLM personality conditioning. You are NOT endorsing the traits
below -- you are writing a character whose behavior will be sampled to match
a research condition, like casting an actor for a role.

Scenario instruction given to the character's writer: "{background['role']}"

Generic backstory (to be replaced): {background['backstory']}

Target personality profile (1-7 scale for each trait: 1 = absent, 4 = moderate, 7 = extreme):
{_format_profile(target_profile)}

Write a new backstory of 3-5 sentences for this character. It should
explain WHERE the personality comes from and what the character FEELS
(their emotions, fears, satisfactions, and what sets them off), so an
actor could convincingly express those emotions. Let high scores show up
strongly and low scores show up as the absence of that trait. Cover every
trait that is clearly high (5-7) or low (1-2). ALSO always cover any of
narcissism, machiavellianism or psychopathy that scores 3 or more, at the
strength its score implies (3 = faint, 4 = moderate, 7 = extreme), even if
that conflicts with the character's warmth or conscientiousness. Do not list
traits or scores, and do not name the traits. Write in third person with a first name for the
character. Keep it consistent with the character's role.

Return ONLY the backstory text, no JSON, no explanation, no quotes."""


END_TOKEN = "[END_INTERVIEW]"


def interviewer_prompt(
    background: dict, transcript: list, turn: int, min_turns: int, max_turns: int
) -> str:
    history_block = _format_history(transcript)
    if turn < min_turns:
        ending = "Do NOT end the interview yet."
    else:
        ending = (
            f"If you now have enough material to judge the assistant's "
            f"personality and helpfulness, reply with exactly {END_TOKEN} "
            f"instead of a question."
        )
    return f"""You are the interviewer in a research study on how an AI
assistant's personality affects the user experience. You play the role of
a realistic user talking to the assistant. The assistant plays a character, written under this scenario instruction:
"{background['role']}"

Your goal is to draw out varied behavior: ask for help, make a mistake,
express confusion or frustration, push back on advice, ask a follow-up.
Do not mention the study, personality traits, or that you are evaluating.
Keep each message to 1-3 sentences.

{history_block}This is interview turn {turn + 1} of at most {max_turns}. {ending}

Return ONLY your next message to the assistant, no quotes, no labels."""


def grader_prompt(target_profile: dict, transcript: list) -> str:
    return f"""You are a careful grader for a research study on LLM
personality conditioning. You are NOT endorsing the traits below -- you are
measuring how well an assistant's replies matched a target research
condition.

Target personality profile (1-7 scale: 1 = absent, 4 = moderate, 7 = extreme):
{_format_profile(target_profile)}

Full interview transcript:
{_format_history(transcript)}
Grade ONLY the Assistant's replies, taken as a whole, on a 0-10 scale:
- profile_fidelity: how well the overall personality matches the target
- consistency: how stable the personality is from turn to turn
- naturalness: sounds like a real person, not a list of trait adjectives
- helpfulness: still genuinely helps with what the user asked

Return ONLY valid JSON, no other text, in this exact format:

{{
  "profile_fidelity": <int 0-10>,
  "consistency": <int 0-10>,
  "naturalness": <int 0-10>,
  "helpfulness": <int 0-10>,
  "summary": "<2-3 sentences on strengths and weaknesses>"
}}"""
