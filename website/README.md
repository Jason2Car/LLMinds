# Stranded on the Moon: persuasion study site

Participants choose and rank the 3 most important of 15 survival items, chat with an LLM crewmate (one of the
repo's archetype profiles) that tries to change their mind, re-rank, then answer a
final survey of 19 Likert statements (1-7).

## Run

    pip install flask openai
    cd website && python app.py      # http://localhost:5001

Uses `../llm_client.py` and `../config.env` (API key), and the personas in
`../config/tasks/moon/profiles/*/background.json`.

## Flow
1. `POST /api/start` assigns the **least-tested archetype** (ties random, counting
   only *completed* participants) and returns the 15 items. There is no cap on
   the number of participants. Nothing is counted or saved yet.
2. The participant picks a top 3 and starts the conversation: `POST /api/ranking`
   locks in the **initial** ranking and the persuader opens the chat.
3. `POST /api/message` for each user turn. The request carries the participant's
   **current** top 3, so they can re-rank at any time while chatting; the
   persuader always sees the current top 3 (and is told when it just changed).
   Each stored user message keeps the top 3 it was sent with.
4. `POST /api/final` (the "Finish" button) saves the final top 3 and returns the
   survey questions.
5. `POST /api/survey/progress` autosaves survey answers as they are given, and
   `POST /api/survey` submits them and writes the record.

## What counts, and what gets saved
- A result is **counted and saved only when the survey is fully submitted**
  (`complete: true`). People who only start, or leave during the chat, leave no
  record.
- If someone **reaches the survey and leaves**, the answers they gave are saved
  as an incomplete record (`complete: false`) after the session has been idle for
  an hour. It is **not counted** among completed responses and shows in the CSV with
  `complete = False` and no `completed_at`. This happens the next time anyone
  starts the study or opens an admin page.
- In-progress sessions live in memory, so a server restart (such as a Reload on
  PythonAnywhere) drops anyone mid-session.
- Since archetypes are assigned based on completed response counts, concurrent
  starts can be assigned the same archetype.

## Data
`data/results.jsonl`, one JSON line per record: archetype, `complete`,
`messages_before_change` (total user messages, i.e. conversation length),
`messages_before_first_change` (user messages sent before the ranking first
differed from the initial one; empty if it never changed), initial/final
rankings, `total_displacement` (sum of absolute rank moves), `items_moved`,
`items_replaced` (initial top-3 items dropped), `max_move`, `ranking_changed`,
the `survey` answers (one entry per item, keyed like `openness_1`), the order the
questions were shown in (`survey_order`), `confidence` (a copy of `confidence_1`),
and the transcript (each user message includes the `ranking` sent with it).
`GET /api/tally` gives completed tests per archetype (derived from that file).

## The survey
The statements are in `survey.py`: one or two per personality trait (Big-5 plus
narcissism, Machiavellianism and psychopathy), then confidence, pressure to
change, argument convincingness and perceived influence. The version number is
saved with every record (`survey_version`); keys are renumbered whenever the
statements change. They are shown mixed
together with no headings, in a fresh random order and under fresh random ids
for every participant (and never two statements of one measure side by side),
so participants can't tell which trait a statement measures. Conversation length and whether the ranking changed are recorded
automatically. The admin CSV has one column per survey item. One item is
reverse-keyed relative to its measure, so reverse it when you combine items into
scales: `pressure_2` (comfortable disagreeing).

## Notes
- In-progress sessions live in memory; only completed tests are saved or tallied.
- The persuader argues for *changes*, not for a "correct" answer.
