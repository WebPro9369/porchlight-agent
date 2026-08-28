# Learning what someone values

"What is an hour of your time worth?" is hard to answer. "Would you take this home or that one?" is easy. Each choice between two
homes says something about the first question, so Porchlight learns from choices.

## The model

Every home has a monthly life cost: money, plus hours times the value of an hour, less what its space and features are worth.
Someone usually picks the home with the lower life cost, and more reliably the bigger the gap:

```
P(pick A over B) = sigmoid((life cost of B - life cost of A) / 120)
```

The unknowns are what an hour, 100 sqft and each feature are worth. They are all positive, so they are fitted as logarithms, with
a prior centered on the defaults. The fit is the most likely value, and the curvature around it gives a range (a Laplace
approximation).

An estimate is used only once its uncertainty has dropped to 60% of where it started. Until then rankings keep the default, and
the agent says it isn't sure yet. Anything the person states outright always wins over what was learned.

## Which question to ask next

`GET /v1/learning/question` picks the pair whose answer would narrow the estimates the most, among the homes most likely to
suit. That matters, because random pairs are often too easy to teach anything.

`python scripts/measure_learning.py` simulates 40 buyers with known values and measures the median error in the value of an hour:

| Choices | Questions picked by the agent | Random pairs |
|---|---|---|
| 5 | 20% | 36% |
| 10 | 15% | 29% |
| 15 | 13% | 33% |
| 25 | 12% | 21% |

The range shown is meant to hold the true value 80% of the time. It did 87% of the time. These buyers choose the way the model
assumes, so real people will be harder to learn.
