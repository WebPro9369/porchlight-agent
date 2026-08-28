# Decisions

What the agent does beyond sorting. All of it is plain arithmetic with no language model.

## How solid a ranking is (`robust`)

A ranking rests on guesses: the rate at closing, tax, insurance, upkeep, traffic and what an hour is worth. The ranking is run 400
more times with these drawn at random, and the answer says how often the winner still won: "best in 82 of 100 tests". Guesses
that hit every home alike, such as the rate, are drawn once per run. Others, such as repairs, are drawn for each home.

80 or more is called a clear winner, 60 or more a likely one, and less than that a close call. If one shared guess decides it, the
answer names it. The spreads are judgment calls, listed at the top of `robust.py`.

## Homes for two (`together`)

Two people share the money, but each has their own places, wishes and value of time. For each person the agent finds the home they
would pick alone and measures what every other home costs them against it, in dollars a month. It points out two homes: the one
with the lowest combined cost, and the fairest, where the person who gives up more gives up the least.

## Rent or buy (`horizon`)

Compares the total spent by the end of each year for 15 years, if the home were sold then. Buying counts closing and selling costs,
tax, insurance, upkeep, and what the down payment could have earned elsewhere, less what the sale would return. Nobody knows what
prices will do, so the answer is given for 0%, 2% and 4% yearly growth side by side, and never as one forecast.

## Several requests at once (`planner`)

"I work at the Capitol. Which 3-bed is best? And what are rates today?" is three jobs. Common jobs are spotted by rules. If a
message clearly holds several and the rules can't tell which, the model lists them. Then:

- the steps are sent to the client and ticked off as tools succeed,
- a ranking waits until the places and wishes that affect it are saved,
- an answer with a step missing goes back once,
- and if a step still isn't done, the answer says so.
