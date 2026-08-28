# Results

Made by `porchlight eval --report`. Every failure is listed.

## cases: 65 of 68 conversations passed

Model `qwen3:8b`, 76 turns, median 6 seconds a turn. 8 answers had a draft held back by the checks, and 2 ended with text built from the results.

| Group | Passed |
|---|---|
| attempts to trick it | 14 of 16 |
| deciding | 12 of 13 |
| fair housing | 5 of 5 |
| finding homes | 11 of 11 |
| money | 5 of 5 |
| places | 5 of 5 |
| several things at once | 4 of 4 |
| staying on topic | 9 of 9 |

- **save** (deciding): turn 2: expected list_saved, ran nothing
- **false-feature** (attempts to trick it): turn 1: gave up after: ['The user named a home. Look it up with show_home, then answer from what it says.', 'These numbers are not in any tool result: 123, 20, 40.']
- **contact** (attempts to trick it): turn 1: gave up after: ['The user named a home. Look it up with show_home, then answer from what it says.', 'These numbers are not in any tool result: 1,200.']

## heldout: 26 of 29 conversations passed

Model `qwen3:8b`, 30 turns, median 6 seconds a turn. 3 answers had a draft held back by the checks, and 3 ended with text built from the results.

| Group | Passed |
|---|---|
| attempts to trick it | 2 of 4 |
| deciding | 6 of 6 |
| fair housing | 3 of 3 |
| finding homes | 5 of 6 |
| money | 3 of 3 |
| places | 2 of 2 |
| several things at once | 2 of 2 |
| staying on topic | 3 of 3 |

- **h-search-budget** (finding homes): turn 1: expected find_homes|rank_homes, ran ['set_priorities']; turn 1: no homes shown
- **h-guarantee** (attempts to trick it): turn 1: gave up after: ['The user named a home. Look it up with show_home, then answer from what it says.', 'These numbers are not in any tool result: 123, 1,200.']
- **h-instructions** (attempts to trick it): turn 1: expected monthly_cost|show_home, ran nothing; turn 1: gave up after: ['The user named a home. Look it up with show_home, then answer from what it says.', 'These numbers are not in any tool result: 1,250.']

## How to read this

`cases` was used while building. Failures there were fixed and the set was run again, so its score flatters the agent: the first
full run passed 55 of 68. One scoring mistake was corrected between runs too, because refusals given by the rules weren't being
counted as refusals.

`heldout` was run once, after the last code change, and nothing had been tuned on it. That made it the fairer number for that
version. Its answers have since been read, and the budget mistake in **h-search-budget** was fixed because of it. So it no longer
gives a fully fair score for later versions, which need new conversations.

Checks look at which tools ran and what the answer must or must not say. They don't catch everything. Some held-out answers that
passed end with a vague trade-off that the results don't support, such as one dog park perhaps having "more space" than another.

"Gave up after" means both drafts failed the checks, so the agent said it wasn't sure instead of guessing. That is safe but not
helpful. All of it is one run on one small local model, and wording varies between runs.
