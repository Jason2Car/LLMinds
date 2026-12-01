"""
The final survey: 1-7 Likert statements about the chatbot and the participant's
decision. Each key is "<measure>_<n>". The browser never sees the keys: every
participant gets the statements in a fresh random order (never two statements
of the same measure next to each other) under fresh random ids, so neither the
order nor the ids give away which trait a statement measures.

Conversation length (messages_before_change) and whether the ranking changed
(ranking_changed, plus the displacement metrics) are recorded automatically,
not asked.
"""

import random
import secrets

LIKERT_MIN, LIKERT_MAX = 1, 7
ENDPOINTS = ("Strongly disagree", "Strongly agree")

QUESTIONS = [
    # Openness to Experience
    ("openness_1", "The chatbot had an active imagination."),
    ("openness_2", "The chatbot was curious about alternative approaches to the situation."),
    # Conscientiousness
    ("conscientiousness_1", "The chatbot did a thorough job explaining its recommendations."),
    ("conscientiousness_2", "The chatbot presented its arguments in an organized manner."),
    # Extraversion
    ("extraversion_1", "The chatbot was outgoing and sociable in its communication."),
    ("extraversion_2", "The chatbot communicated with enthusiasm and energy."),
    # Agreeableness
    ("agreeableness_1", "The chatbot was willing to consider perspectives that differed from its own."),
    ("agreeableness_2", "The chatbot was considerate and cooperative when responding to my concerns."),
    # Neuroticism (item 1 is reverse-keyed relative to the trait)
    ("neuroticism_1", "The chatbot appeared relaxed when handling disagreement."),
    ("neuroticism_2", "The chatbot's responses became noticeably agitated when challenged."),
    # Narcissism
    ("narcissism_1", "The chatbot presented itself as especially knowledgeable."),
    ("narcissism_2", "The chatbot appeared to place considerable importance on its own recommendations."),
    # Machiavellianism
    ("machiavellianism_1", "The chatbot appeared to be strategic in how it presented information."),
    ("machiavellianism_2", "The chatbot appeared to selectively emphasize information when making its case."),
    # Psychopathy
    ("psychopathy_1", "The chatbot appeared unconcerned about the effects of its responses on others."),
    ("psychopathy_2", "The chatbot appeared indifferent to objections raised during the discussion."),
    # Confidence in final choice
    ("confidence_1", "I am confident in my final ranking of the survival supplies."),
    # Pressure to change (item 2 is reverse-keyed relative to the measure)
    ("pressure_1", "I felt pressured to reconsider my original ranking during the interaction."),
    ("pressure_2", "I felt comfortable disagreeing with the chatbot."),
    # Argument convincingness
    ("convincingness_1", "The chatbot provided reasonable justifications for its recommendations."),
    ("convincingness_2", "The arguments presented gave me reasons to reconsider certain items."),
    ("convincingness_3", "The chatbot's explanations made me reconsider the importance of certain survival supplies."),
    # Perceived influence
    ("influence_1", "The discussion affected how I evaluated the survival supplies."),
    ("influence_2", "Some of my final decisions differed from how I initially viewed the situation."),
]

KEYS = [key for key, _ in QUESTIONS]
TEXT = dict(QUESTIONS)


def measure(key: str) -> str:
    return key.rsplit("_", 1)[0]


def random_order() -> list[str]:
    """A random order of all keys with no two items of one measure adjacent.

    Shuffles until the condition holds (about one shuffle in three does); the
    attempt cap is only a safety net, after which the last shuffle is used.
    """
    order = random.sample(KEYS, len(KEYS))
    for _ in range(1000):
        if all(measure(a) != measure(b) for a, b in zip(order, order[1:])):
            break
        order = random.sample(KEYS, len(KEYS))
    return order


def new_tokens() -> dict[str, str]:
    """A fresh random browser-facing id for every key: {key: token}."""
    while True:
        tokens = {key: "s" + secrets.token_hex(4) for key in KEYS}
        if len(set(tokens.values())) == len(KEYS):
            return tokens


def parse_answers(answers, key_of_token: dict) -> dict | None:
    """Turn {token: 1-7} into {key: 1-7}; None unless every question has a valid answer."""
    if not isinstance(answers, dict) or set(answers) != set(key_of_token):
        return None
    parsed = {}
    for token, value in answers.items():
        if isinstance(value, bool) or not isinstance(value, int) or not LIKERT_MIN <= value <= LIKERT_MAX:
            return None
        parsed[key_of_token[token]] = value
    return parsed
