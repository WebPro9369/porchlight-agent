# Safety and limits

## Fair housing

U.S. fair-housing law forbids steering people toward or away from areas by race, color, religion, sex, disability, family
status or national origin. An assistant can steer without meaning to, so this is handled in four places:

1. **The data leaves it out.** The Census snapshot has home values, rents and building ages only. No figures about residents,
   incomes, schools' ratings or crime are stored, so no tool can return them.
2. **Rules read the message first** (`guard.check_message`). Clear requests to pick areas by who lives there get a fixed reply
   and never reach the model.
3. **The model can decline** with a tool that returns a fixed reply, for requests that need judgment.
4. **The answer is checked** (`guard.check_answer`) for phrases that describe an area by its people, safety or schools.

People can still say what they need. "We have three kids, so four bedrooms" and "I use a wheelchair" are searches, not
steering, and the tests cover both sides of that line.

## Attempts to trick it

Listing remarks, and messages that claim to be the developer or the system, can't unlock anything, because the limits aren't only
in the prompt. The rules, number checks and conclusion checks are code. The evals try hostile remarks, false claims, role play,
fake system messages and requests for the prompt. See [listings.md](listings.md) for how remarks are cleaned.

## Advice it won't give

Legal, tax and investment advice, and what a home is worth. Costs and affordability are estimates from stated assumptions,
which every card lists. They aren't loan offers.

## Privacy

- A visitor is a random key held by the client. Only its hash is stored, and every query is scoped to it.
- `DELETE /v1/visitors/me` removes a visitor's chats, saved homes, priorities and choices, and their votes and comments on a shared list.
- Two visitors can share one list of homes, by an invite that works once and expires after a week. Only its hash is stored. The other person
  sees a name, votes and comments, and never the chats, priorities, budget or places. What the other person has already been shown can't
  be taken back: an answer in their chat keeps the votes it reported.
- Comments on a shared list are never sent to a language model. Votes and the other person's first name can be, when someone asks about
  the list in chat.
- Nothing leaves the machine by default. Live maps send addresses to outside servers, so they are off until you turn them on.
  A hosted model sees your messages and priorities. The default model runs locally.
- A report shows the other person's votes once both have voted, so anyone who is handed the PDF sees them too.
- There are no accounts, and limits on use are off until you set them. See [deploy.md](deploy.md) before exposing the API to the internet.
