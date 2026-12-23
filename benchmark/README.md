# Benchmark

How many of a deck's key figures does the app get right? `truth/` holds 23 to 25 figures for each of
four investor decks, and `score.py` checks a report against them.

| Truth file | Deck | Figures |
|---|---|---|
| `homefirst_q2fy27.json` | Home First Finance, Q2 FY27 (49 pages, 4.6 MB) | 25 |
| `jsw_energy_q2fy26.json` | JSW Energy, Q2 FY26 (49 pages, 7.3 MB) | 24 |
| `ltts_q2fy26.json` | L&T Technology Services, Q2 FY26 (17 pages, 3.2 MB) | 23 |
| `icici_bank_q2fy26.json` | ICICI Bank, Q2 FY26 (59 pages, 1.1 MB) | 25 |

## Run it

The decks are not in the repo (`*.pdf` is ignored). Put the four PDFs in one folder; they are found by
checksum, so the file names do not matter. The key comes from the environment or `.env`.

```bash
python benchmark/score.py --decks ~/decks                       # one report per deck
python benchmark/score.py --decks ~/decks --runs 5 --save out   # five each, keep the JSONs, show the slowest
```

**Before and after a change**, with the same decks and key:

```bash
git worktree add ../before da20ac3          # the last version without the source check
python benchmark/score.py --decks ~/decks --runs 3 --repo ../before
python benchmark/score.py --decks ~/decks --runs 3
```

**Another model or thinking level**, once the baseline is known:

```bash
GEMINI_REASONING_EFFORT=medium python benchmark/score.py --decks ~/decks --runs 5
```

Keep it only if `exact` goes up and the slowest of five runs stays well under 60 seconds.

**A saved report**, with no key: `python benchmark/score.py --report homefirst=report.json`. Add
`--recheck --decks ~/decks` to run the current source checks on it first.

## Reading the result

- **exact**: every place in the report that gives the figure agrees with the deck, allowing for rounding.
- **wrong**: some place gives another value, a right number in the wrong unit, or any value at all for a
  figure the deck does not give. One wrong place outweighs a right one.
- **missing**: the report does not give it. A blank is better than a wrong number, so watch `wrong` first.

Results so far. No model call was involved: these are saved model outputs, scored as they were and again
after this version's checks.

| Saved report | As it was | After the checks |
|---|---|---|
| Home First, live site, 2026-12-22 | 19 exact, 6 wrong, 0 missing | 24 exact, 0 wrong, 1 missing |
| ICICI Bank, `examples/` of July 2026 | 16 exact, 2 wrong, 7 missing | 16 exact, 0 wrong, 9 missing |
| JSW Energy, `examples/` of July 2026 | 10 exact, 5 wrong, 9 missing | 13 exact, 1 wrong, 10 missing |

They show what the checks do. They do not show what the new page text and prompt do to the model's own
answers; that needs the live runs above.

### Live runs, 2026-12-23

gemini-3.5-flash-lite at low effort, both prompts with the same source checks. JSW five runs each; the other decks
one run with the old prompt and two with the new one. No figure was wrong in any of them after the checks.

| Deck | Old prompt, exact | New prompt, exact |
|---|---|---|
| JSW Energy | 93 of 120 | 109 of 120 |
| L&T Technology Services | 22 of 23 | 46 of 46 |
| ICICI Bank | 20 of 25 | 41 of 50 |
| Home First | 23 of 25 | 45 of 50 |

The reports now in `examples/` are from the same day, model and prompt: ICICI Bank 21 of 25 and JSW Energy 22 of 24
exact, none wrong.

One JSW run can differ from the next by five figures, so compare five runs, not one. Reading the reports matters too:
the scorer did not notice a wrong net debt figure in a sentence.

## Checking or adding a truth value

Each figure names its page: `page` is the page of the PDF, and `slide_number` at the top of the file says how
that relates to the number printed on the slide.

- `value: null` marks a figure the deck does not give. The report has to leave it blank. `why` says how to see that.
- `or` is a second right answer, for example the consolidated figure next to the standalone one.
- `how` shows the sum behind a value that is computed rather than printed.

For a new deck, add a JSON file with 15 to 25 figures read off its pages, never from memory. `metric` is one of
the names in `score.py`.
