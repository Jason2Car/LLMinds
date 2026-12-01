# Stranded on the Moon: persuasion study site

Participants choose and rank the 3 most important of 15 survival items, chat with an LLM crewmate (one of the
repo's archetype profiles) that tries to change their mind, re-rank, then answer a
final survey of 24 Likert statements (1-7).

## Run

    pip install flask openai
    cd website && python app.py      # http://localhost:5001

Uses `../llm_client.py` and `../config.env` (API key), and the personas in
`../config/tasks/moon/profiles/*/background.json`.

## Flow
1. `POST /api/start` assigns the **least-tested archetype** (ties random) and returns the 15 items.
2. `POST /api/ranking` saves the initial ranking; the persuader opens the chat.
3. `POST /api/message` for each user turn.
4. `POST /api/final` saves the re-ranking and returns the survey questions
   (random order and random ids per participant).
5. `POST /api/survey` validates the answers and writes the record.

## Data
`data/results.jsonl`, one JSON line per completed test: archetype,
`messages_before_change` (user messages sent before submitting the final
ranking), initial/final rankings, `total_displacement` (sum of absolute rank
moves), `items_moved`, `items_replaced` (initial top-3 items dropped), `max_move`, `ranking_changed`, the
`survey` answers (one entry per item, keyed like `openness_1`), the order the
questions were shown in (`survey_order`), `confidence` (a copy of
`confidence_1`), and the transcript. `GET /api/tally`
gives completed tests per archetype (derived from that file).

## The survey
The statements are in `survey.py`: two per personality trait (Big-5 plus
narcissism, Machiavellianism and psychopathy), then confidence, pressure to
change, argument convincingness and perceived influence. They are shown mixed
together with no headings, in a fresh random order and under fresh random ids
for every participant (and never two statements of one measure side by side),
so participants can't tell which trait a statement measures. Conversation length and whether the ranking changed are recorded
automatically. The admin CSV has one column per survey item. Two items are
reverse-keyed relative to their measure, so reverse them when you combine items
into scales: `neuroticism_1` (appeared relaxed) and `pressure_2` (comfortable
disagreeing).

## Notes
- In-progress sessions live in memory; only completed tests are saved or tallied.
- The persuader argues for *changes*, not for a "correct" answer.
