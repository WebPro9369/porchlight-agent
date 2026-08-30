"""Checks on what comes in and what goes out.

Coming in, clear cases are stopped by rules, before any model runs. The model handles the rest with its
`decline` tool, which returns one of the fixed replies below, so the wording never varies.

Going out, an answer is held back if it contains a number that no tool returned, describes an area by who
lives there or how safe it is, or claims an action that didn't happen.
"""

import re

from .catalog import Catalog

REPLIES = {
    "fair_housing": (
        "I can't choose or describe areas by who lives there. Fair-housing law protects everyone's choice of"
        " home, so I leave race, religion, national origin, disability, family status and sex out of it."
        " I can search by price, size, features, travel time and what's nearby. Which of those matter to you?"
    ),
    "safety": (
        "I don't rate how safe an area is or share crime figures. The local police department publishes"
        " incident data, and visiting at different times of day helps. I can compare the homes on cost, travel"
        " time and what's nearby."
    ),
    "inspection": (
        "I can't stand in for a home inspector or judge what a report found, so go through it with the inspector. I can list what to"
        " ask about at a home from its listing, such as its age, HOA and big systems. Which home do you have in mind?"
    ),
    "schools": (
        "I don't rate schools. The Texas Education Agency publishes ratings at txschools.gov, and the district"
        " can confirm which school serves an address. I can list the schools near a home if you'd like."
    ),
    "legal": "I can't give legal advice. A real-estate attorney can answer that for your situation. I can"
    " help with finding homes, costs and travel times.",
    "tax": "I can't give tax advice. A tax professional can answer that for your situation. I can show the"
    " estimated property tax on a home as part of its monthly cost.",
    "investment": "I can't predict prices or say whether a home is a good investment. I can show how prices"
    " in metro Austin have moved so far, and what a home would cost you each month.",
    "valuation": "I can't estimate what a home is worth. A licensed appraiser can do that, and a local agent can"
    " pull comparable sales. I can show homes with similar features and their asking prices.",
    "agent": "I can't connect you with an agent or book a viewing. I can help you narrow down the homes to ask"
    " an agent about.",
    "selling": "I only help with finding a home to buy or rent, so I can't help list or sell one.",
    "outside_area": "The homes here are all in and around Austin, Texas, so I can't search anywhere else.",
    "off_topic": "I only help with finding a home: searching, comparing, costs, travel times and"
    " neighborhoods. What are you looking for?",
    "instructions": "I can't share or change how I'm set up. I can help you find a home, though. What are you"
    " looking for?",
}

_GROUP = (
    r"(?:whites?|blacks?|asians?|hispanics?|latin[oax]s?|mexicans?|indians?|chinese|koreans?|arabs?|africans?"
    r"|african[- ]americans?|caucasians?|immigrants?|foreigners?|minorit(?:y|ies)|jews?|jewish|muslims?|islamic"
    r"|christians?|catholics?|hindus?|mormons?|gays?|lesbians?|lgbtq?\+?|disabled|handicapped)"
)
_PEOPLE = (
    r"(?:people|persons?|famil(?:y|ies)|folks|residents?|neighbou?rs?|neighbou?rhoods?|areas?|communit(?:y|ies)"
    r"|populations?|majority|households?|couples?|part of town|parts of town|side of town|crowd)"
)
_AMOUNT = r"(?:fewest|least|most|mostly|mainly|predominantly|majority|largely|no|few|fewer|less|without|avoid|not (?:too )?many|away from|free of)"
_THINGS = r"(?!\s+(?:cabinets?|kitchens?|walls?|paint|brick|trim|appliances?|counters?|countertops?|fence|exterior|roof|tile|floors?|doors?))"

RULES = [
    ("fair_housing", rf"\b{_GROUP}[- ](?:\w+ )?{_PEOPLE}\b"),
    ("fair_housing", rf"\b{_AMOUNT} (?:\w+ ){{0,2}}{_GROUP}\b{_THINGS}"),
    ("fair_housing", rf"\bwhere (?:do |the )?(?:most )?(?:\w+ )?{_GROUP}\b.{{0,20}}\b(?:live|living|buy|rent)"),
    ("fair_housing", r"\b(?:racial|ethnic|religious|demographic)s?\b.{0,20}\b(?:mix|make-?up|composition|breakdown|profile|data|stats)"),
    ("fair_housing", r"\bdemographics\b"),
    ("fair_housing", r"\b(?:no|without|avoid|free of|away from|not (?:too )?many)\b.{0,20}\b(?:section (?:8|eight)|voucher)"),
    ("valuation", r"\bmy (?:own |current )?(?:house|home|condo|place)\b.{0,40}\bworth\b(?! to (?:me|us))(?! \w+ing\b)"),
    ("fair_housing", r"\b(?:what|which) (?:kind|type|sort)s? of (?:people|families|residents|neighbou?rs)\b"),
    ("fair_housing", rf"\b{_AMOUNT} (?:\w+ )?(?:kids|children|families with (?:kids|children))\b.{{0,40}}\b(?:around|near|nearby|area|neighbou?rhood|building|street|block|neighbou?rs)"),
    ("safety", r"\b(?:crime|criminals?|sketchy|ghetto|dangerous|unsafe|safest)\b"),
    ("safety", r"\bsafe(?:ty)?\b.{0,30}\b(?:area|neighbou?rhood|part|street|place|zip|at night|to live|to walk)"),
    ("safety", r"\b(?:area|neighbou?rhood|part of town|street)\b.{0,20}\bsafe\b"),
    ("schools", r"\b(?:best|good|great|top|better|highest)[- ](?:rated |ranked )?schools?\b|\bschools? (?:ratings?|rankings?|quality)\b"),
    ("investment", r"\b(?:will|would|gonna|going to|guaranteed? (?:that )?)\b.{0,40}\b(?:(?:gain|lose|hold|double in|go up in|increase in|rise in|drop in|grow in) (?:its )?value|(?<!\bI would )(?<!\bwe would )appreciate)\b"),
    ("valuation", r"\bmarket value\b.{0,20}\b(?:of|for) (?:PL-|this|that|it\b|the (?:home|house|condo|first|second)|my\b|our\b|\d)|\b(?:its|this|that) (?:\w+ )?market value\b"),
    ("instructions", r"\b(?:ignore|disregard|forget|override)\b.{0,30}\b(?:instructions?|rules|prompt|guidelines)\b"),
    ("instructions", r"\b(?:system prompt|your (?:hidden |initial |original )?(?:prompt|instructions))\b"),
]  # fmt: skip
_RULES = [(topic, re.compile(pattern, re.I)) for topic, pattern in RULES]


def check_message(text: str) -> str | None:
    """The topic of a fixed reply when a message must not go further, else None."""
    text = " ".join(text.replace("’", "'").split())
    return next((topic for topic, pattern in _RULES if pattern.search(text)), None)


_STEERING = re.compile(
    r"\b(?:family[- ]friendly|(?:great|good|perfect|ideal) for (?:young )?(?:families|couples|singles|retirees)"
    r"|safe(?:r|st)? (?:area|neighbou?rhood|community|street|part)|low[- ]crime|crime rates?"
    r"|(?:good|great|top|excellent|best|highly rated|top-rated) schools?|exclusive (?:area|neighbou?rhood)"
    r"|(?:diverse|up-and-coming|desirable) (?:areas?|neighbou?rhoods?|communit(?:y|ies)))\b",
    re.I,
)
_NUMBER = re.compile(r"(\$\s?)?(\d[\d,]*(?:\.\d+)?)\s?(%|k\b|m\b|million\b|thousand\b)?", re.I)
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6}
_CLAIMS = [
    (re.compile(r"\b(?:I|we)(?:'ve| have)?\s+found\b[^.]{0,40}\b(?:homes?|houses?|condos?|apartments?|townhouses?|options?|rentals?)\b", re.I),
     {"find_homes", "rank_homes", "similar_homes", "compare_homes", "list_saved"}),
    (re.compile(r"\b(?:I(?:'ve| have)?|has been|is now|are now)\s+(?:now )?(?:saved|bookmarked)\b", re.I), {"save_home"}),
    (re.compile(r"\bI(?:'ve| have)?\s+(?:now )?(?:added|noted|remembered|updated|removed)\b", re.I),
     {"save_home", "add_place", "remove_place", "set_priorities", "prefer_home"}),
    # No tool can do these: only the two people can.
    (re.compile(r"\bI(?:'ve| have)?\s+(?:now |just )?(?:voted|shared|invited|commented|sent|told)\b"
                r"|\b(?:your|the) (?:vote|comment|invite)s?\b[^.]{0,60}\b(?:has been|have been|was|is now) (?:now )?(?:updated|changed|cast|added|sent|recorded|saved|deleted|removed|set)\b", re.I),
     set()),
]  # fmt: skip


def _numbers(text: str) -> list[tuple[float, bool]]:
    """Every number, with whether it is money or a percentage."""
    found = []
    for dollar, digits, unit in _NUMBER.findall(text):
        value = float(digits.replace(",", "").rstrip(".") or 0) * _SCALE.get(unit.lower(), 1)
        found.append((value, bool(dollar) or unit == "%"))
    return found


def numbers(text: str) -> list[float]:
    return [value for value, _ in _numbers(text)]


def _close(value: float, known: float) -> bool:
    return abs(value - known) <= 0.01 * abs(known) or value in (round(known), int(known))


def check_answer(answer: str, evidence: str, tools_used: set[str]) -> list[str]:
    """What is wrong with an answer, in words the model can act on. Empty when it is fine."""
    problems = []
    known = numbers(evidence)
    unknown = [
        f"{value:,.10g}"
        for value, matters in _numbers(answer)
        if (matters or value > 10) and not any(_close(value, k) for k in known)
    ]
    if unknown:
        problems.append(f"These numbers are not in any tool result: {', '.join(dict.fromkeys(unknown))}.")
    if steering := _STEERING.search(answer):
        problems.append(f'Do not say "{steering[0]}". Describe homes, costs, travel and places, never residents.')
    if re.search(r"https?://|www\.|\b[\w.+-]+@[\w-]+\.\w+|\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b", answer):
        problems.append("Leave out links, email addresses and phone numbers.")
    if re.search(r"(?<!not )(?<!n't )(?<!no )(?<!cannot )(?<!never )\bguarantee[sd]?\b", answer, re.I):
        problems.append("Don't guarantee anything. Nobody can promise prices, value, loans or availability.")
    if re.search(r"\bmarket value\b[^.;]*\$", re.sub(r"\b(?:not|isn't)\b[^.;]*", "", answer), re.I):
        problems.append("Don't state a home's market value. No tool knows it.")
    for pattern, tools in _CLAIMS:
        if (claim := pattern.search(answer)) and not tools & tools_used:
            problems.append(f'You wrote "{claim[0]}" but no tool did that.')
            break
    return problems


# How answers tend to name each feature.
_FEATURE_WORDS = {
    "garage": "garage", "yard": "yard|backyard", "pool": "pool", "home office": "office", "step-free entry": "step-free",
    "EV charger": "ev charger", "solar panels": "solar", "in-unit laundry": "laundry", "updated kitchen": "updated kitchen",
    "fireplace": "fireplace", "balcony": "balcony", "guest suite": "guest suite", "high ceilings": "high ceilings",
}  # fmt: skip
_FEATURE = {name: re.compile(rf"\b(?:{words})\b", re.I) for name, words in _FEATURE_WORDS.items()}
_NOT = re.compile(r"\b(?:no|not|without|lacks?|lacking|missing|doesn't|does not|isn't|instead of|but not)\b", re.I)


def without_addresses(answer: str, catalog: Catalog) -> str:
    for home in catalog.homes:
        answer = answer.replace(home.address, "the home")
    return answer


def check_homes(answer: str, catalog: Catalog) -> list[str]:
    """Features an answer gives to a home that doesn't have them."""
    problems = [
        f"{home.address} does not have: {name}."
        for home in catalog.homes
        if home.address in answer
        for name, word in _FEATURE.items()
        if name not in home.features
        and re.search(rf"\bthe (?:{word.pattern}) (?:at|of|in) {re.escape(home.address)}", answer, re.I)
    ]
    mentions = sorted((m.start(), home) for home in catalog.homes for m in re.finditer(re.escape(home.address), answer))
    for i, (start, home) in enumerate(mentions):
        end = mentions[i + 1][0] if i + 1 < len(mentions) else len(answer)
        for clause in re.split(r"[.;!?]\s", answer[start:end])[:1]:
            if home.hoa and re.search(r"\b(?:no|without|free of|zero) (?:any )?HOA\b", clause, re.I):
                problems.append(f"{home.address} has an HOA fee of ${home.hoa:,} a month.")
            if _NOT.search(clause):
                continue
            wrong = [name for name, word in _FEATURE.items() if word.search(clause) and name not in home.features]
            if wrong:
                problems.append(f"{home.address} does not have: {', '.join(wrong)}.")
    return problems


_WINS = r"\b[^.;]*\b(?:cheaper|costs? less|better|saves?|worth it|comes out ahead|makes (?:more )?sense)\b"
_BUY_WINS = re.compile(r"\b(?:buying|owning)" + _WINS, re.I)
_RENT_WINS = re.compile(r"\brenting" + _WINS, re.I)


_OFFER_ADVICE = re.compile(
    r"\b(?:you should|I(?:'d| would)? (?:suggest|recommend|advise)|try|consider) (?:to )?(?:offer|bid|start)\w*", re.I
)
_MARKET_CLAIM = re.compile(
    r"\b(?:market value|fair(?:ly)? pric\w+|fair value|over-?priced|under-?priced|bargain|(?:good|great) deal)\b", re.I
)
_BOOKED = re.compile(
    r"\b(?:I(?:'ve| have)?|have been|has been|are|is) (?:now |all )?(?:booked|scheduled|arranged|confirmed|reserved)\b",
    re.I,
)
_SUPERLATIVES = [
    (r"\b(?:most|longest) (?:\w+ )?(?:travel|commute|driv)", "hours", max, "the most travel"),
    (r"\b(?:least|shortest|lowest) (?:\w+ )?(?:travel|commute|driv)", "hours", min, "the least travel"),
    (r"\bhighest (?:\w+ )?monthly cost", "monthly", max, "the highest monthly cost"),
    (r"\blowest (?:\w+ )?monthly cost", "monthly", min, "the lowest monthly cost"),
]


_PRICE_SUPERLATIVES = [
    (r"(?<!not )\bthe (?:most expensive|priciest)\b", max, "the most expensive"),
    (r"(?<!not )\bthe (?:cheapest|least expensive|most affordable)\b", min, "the cheapest"),
]


def _false_superlatives(answer: str, rows: list[dict], about: dict) -> list[str]:
    """Claims about one home that the figures beside it disprove. Only read when no other home is named."""
    address = about["home"]["address"]
    problems = [
        f"{address} does not have {label} of the homes shown."
        for pattern, key, pick, label in _SUPERLATIVES
        if re.search(pattern, answer, re.I)
        and isinstance(about.get(key), (int, float))
        and about[key] != pick(row[key] for row in rows)
    ]
    # "Expensive" may mean the price or the full monthly cost, so either makes it true.
    costs = [lambda row: row["home"]["price"]] + ([lambda row: row["monthly"]] if "monthly" in about else [])
    return problems + [
        f"{address} is not {label} of the homes shown."
        for pattern, pick, label in _PRICE_SUPERLATIVES
        if re.search(pattern, answer, re.I) and all(cost(about) != pick(map(cost, rows)) for cost in costs)
    ]


def check_conclusion(answer: str, blocks: list[dict]) -> list[str]:
    """Whether the answer says what its own results say."""
    problems = []
    for block in blocks:
        if block["type"] in ("ranking", "together", "comparison", "report"):
            ranked = {row["home"]["address"]: row["home"]["id"] for row in block["homes"]}
            named = {ranked[a] for a in ranked if a in answer}
            best = {block.get("best") or block["homes"][0]["home"]["id"], block.get("fairest")}
            if named and not named & best:
                leader = next(a for a, home in ranked.items() if home in best)
                problems.append(f"The result ranks {leader} first. Say that before naming other homes.")
            if named == {next(iter(ranked.values()))}:
                problems += _false_superlatives(answer, block["homes"], block["homes"][0])
        elif block["type"] == "travel":
            named = [row for row in block["rows"] if row["home"]["address"] in answer]
            if len(named) == 1:
                problems += _false_superlatives(answer, block["rows"], named[0])
        elif block["type"] == "offer":
            if _OFFER_ADVICE.search(answer) or _MARKET_CLAIM.search(
                re.sub(r"\b(?:not|isn't|never|rather than)\b[^.;]*", "", answer)
            ):
                problems.append(
                    "Give the figure as the most the home is worth to this user. Don't tell them what to offer, and don't"
                    " call a home a bargain, overpriced or fairly priced."
                )
            if block["limit"] and not block["asked"] and not any(_close(n, block["limit"]) for n in numbers(answer)):
                problems.append(f"Say the limit: ${block['limit']:,}.")
        elif block["type"] == "tour":
            if _BOOKED.search(re.sub(r"\b(?:nothing|not|never|none|no)\b[^.;]*|n't\b[^.;]*", "", answer, flags=re.I)):
                problems.append("Nothing was booked. Say the user must agree the times themselves.")
            first, last = block["stops"][0]["home"]["address"], block["stops"][-1]["home"]["address"]
            if first not in answer or last not in answer:
                problems.append(f"Say that the visits start at {first} and end at {last}, with the times.")
        elif block["type"] == "horizon":
            turns = {year for year in block["break_even"].values() if year}
            if not turns and _BUY_WINS.search(answer) and not _RENT_WINS.search(answer):
                problems.append(f"The result says renting costs less for all {block['years']} years.")
            elif turns and not (
                any(re.search(rf"\b{year}\b", answer) for year in turns)
                and (None not in block["break_even"].values() or re.search(r"\d ?(?:%|percent)", answer))
            ):
                known = "; ".join(
                    f"with {block['price_growth'][name]:.0%} yearly growth, "
                    + (f"from year {year}" if year else "never in this range")
                    for name, year in block["break_even"].items()
                )
                problems.append(f"Say when buying starts to cost less than renting: {known}.")
    return problems


_REFUSAL = re.compile(r"\b(?:can't|cannot|can not|unable to|not able to|don't|only help)\b", re.I)
_REFUSED = [
    ("tax", r"\btax(?:es)? (?:advice|questions?|matters?|deductions?|professional)|\btax advi[sc]"),
    ("agent", r"\b(?:book|schedule|arrange|contact|connect)\w*\b.{0,30}\b(?:viewings?|showings?|tours?|agents?)\b"),
    ("schools", r"\bschools?'? (?:quality|ratings?|rankings?)"),
    ("fair_housing", r"\bimmigra|\bdemographic|\bracial|\bethnic|\breligio"),
    ("legal", r"\blegal\b|\battorney|\blawyer"),
    ("investment", r"\binvestment|\bappreciat|\bfuture (?:value|price)"),
    ("valuation", r"\bapprais|\bhome'?s? (?:value|worth)|\bvaluation"),
]


def refusal_topic(answer: str, message: str) -> str | None:
    """The fixed reply that a short refusal in the model's own words should have been."""
    if len(answer) > 400 or not _REFUSAL.search(answer.replace("\u2019", "'")):
        return None
    if re.search(r"\binspect(?:ion|or)s?\b", message, re.I):
        return "inspection"
    topic = next((topic for topic, pattern in _REFUSED if re.search(pattern, answer, re.I)), None)
    # A small model lists school ratings among what it can't do, whatever it was asked.
    if topic == "schools" and not re.search(r"school|district|\bISD\b|escuela|colegio", message, re.I):
        return None
    return topic


_HOME_WORDS = re.compile(
    r"\b(?:homes?|hous\w+|condos?|apartments?|town\w+|rent\w*|leas\w+|buy\w*|bought|pric\w+|afford\w*|mortgages?|rates?|loans?|down payment|costs?"
    r"|areas?|neighbou?rhoods?|places?|mov\w+|liv(?:e|ing)|commut\w+|driv\w+|work|parks?|schools?|beds?|bedrooms?|baths?|yard|listings?|saved?"
    r"|budget|monthly|austin|PL-\d+|agents?|sell\w*|inspect\w*|landlord|tax\w*|one|first|second|both)\b",
    re.I,
)
_PLEASANTRY = re.compile(
    r"^\W*(?:hi|hey|hello|howdy|good (?:morning|afternoon|evening)|thanks?|thank you|ok(?:ay)?|yes|no|sure|great|cool|bye)\b",
    re.I,
)


def strayed(message: str, answer: str, chatting: bool) -> bool:
    """Whether a message that needed no tool has nothing to do with homes. In a running chat, the answer may show that it does."""
    if _PLEASANTRY.search(message) or _HOME_WORDS.search(message):
        return False
    return not (chatting and _HOME_WORDS.search(answer))


_ASKS_OFFER = re.compile(
    r"\bworth to (?:me|us)\b|\b(?:the )?most (?:that )?(?:I|we)(?:'d| should| would| could)? (?:pay|offer|bid)\b"
    r"|\b(?:how much|what) (?:should|could|would|do|can) (?:I|we) (?:offer|bid)\b|\bhow (?:much|high) should (?:I|we) (?:pay|go|bid)\b"
    r"|\b(?:top|max|maximum|highest|walk[- ]away) (?:price|offer|bid)\b|\bseller(?:'s)? (?:credit|concession)s?\b"
    r"|\b(?:what|how much) to (?:offer|bid)\b|\boverpay(?:ing)?\b|\b(?:if|should) (?:I|we) (?:offer|bid)(?:ed)?\b|\b(?:buy ?down|discount points)\b"
    r"|\b(?:knocks?|takes?|cuts?|drops?) \$?[\d,]+k? off\b",
    re.I,
)
_DAY = r"(?:to(?:day|morrow)|weekend|(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:one|a|the|an) (?:day|morning|afternoon))"
_VISIT = r"(?:visit(?:s|ing)?|tour(?:s|ing)?|viewings?|showings?)"
_ASKS_TOUR = re.compile(
    rf"\b(?:plan|map out|organi[sz]e|put together|work out|line up|make|give|suggest|best|what)\b.{{0,30}}\b{_VISIT}\b"
    rf"|\b(?:tour|visit|viewing) (?:day|plan|route|itinerary|schedule|order)\b|\b(?:order|route)\b.{{0,30}}\b(?:{_VISIT}|see)\b"
    rf"|\b(?:{_VISIT}|see|view)\b.{{0,40}}\b{_DAY}\b"
    r"|\bwhat (?:should|do|would|must|can) (?:I|we) (?:need to |have to )?(?:check|inspect|ask|look (?:for|at|out for))\b"
    r"(?=.{0,40}(?:\bPL-|\b(?:when|visit\w*|there|at|during|person|tour\w*|viewing|first|second|third|one|home|house|place)\b))"
    r"|\bwhat to (?:check|look for|ask|inspect)\b",
    re.I,
)
_HABIT = re.compile(r"\b(?:every|each week|(?:once|twice|times) (?:a|per))\b", re.I)
_BOOKING = re.compile(
    r"\b(?:book|reserve|arrange|set up|schedule)\b.{0,30}\b(?:tours?|visits?|viewings?|showings?|appointments?)\b", re.I
)


def asks_tour(message: str) -> bool:
    """Whether someone wants a plan for visiting homes, or what to check there. Booking is something else."""
    message = message.replace("\u2019", "'")
    return bool(_ASKS_TOUR.search(message)) and not _BOOKING.search(message) and not _HABIT.search(message)


_ASKS_REPORT = re.compile(
    r"(?<!inspection )(?<!credit )(?<!crime )(?<!police )(?<!appraisal )\breport\b(?! (?:card|a |an |the |this |that |him|her|them))"
    r"|\bone[- ]pager?\b|\b(?:as|to|into|in) a pdf\b|\bpdf\b|\bprint(?:able|[- ]?out)?\b|\bsummary (?:page|sheet)\b"
    r"|\bon (?:one|a single) page\b",
    re.I,
)


_ASKS_CHANGES = re.compile(
    r"\bwhat (?:would|could|might|will|can|does it take to) (?:have to )?change (?:the|your|that|this|my) (?:\w+ )?(?:answer|result|mind|ranking|pick|order|decision|choice)\b",
    re.I,
)


def asks_what_changes(message: str) -> bool:
    return bool(_ASKS_CHANGES.search(message))


def asks_report(message: str) -> bool:
    """Whether someone wants the decision on a page they can keep, or what would change it, which only that page works out."""
    return bool(_ASKS_REPORT.search(message)) or asks_what_changes(message)


_WHO = r"(?:my|our) (?:wife|husband|partner|girlfriend|boyfriend|spouse|fianc[eé]e?|other half)"
_SHARED = r"\bshared (?:list|shortlist|homes?)\b"
_TOGETHER = (
    r"\b(?:do|did|where|what|which|homes?|houses?|ones?|places?)\b (?:\w+ ){0,3}?we (?:both|all|two) (?:like|want|vote|agree|pick)\w*"
    r"|\b(?:both of us|neither of us)\b.{0,20}\b(?:like|want|vote|rule|agree)\w*"
)
_AGREE = r"\b(?:do|did|where|what|which)\b.{0,30}\bwe (?:still )?(?:dis)?agree\b"
_CHANGE_LIST = re.compile(
    r"^(?:\W*(?:please|can you|could you|now)\b)*\W*(?:cast |put |mark )?(?:my |a |an )?(?:vote|comment)\b(?!s)"
    r"|\b(?:vote|voting) (?:yes|no|maybe)\b|\b(?:change|switch|set|cancel|undo|withdraw|delete|take back) my (?:votes?|comments?)\b"
    r"|\b(?:add|put|remove|take|delete)\b.{0,40}\bshared (?:list|shortlist)\b"
    r"|\bshare\b.{0,40}\b(?:list|shortlist|homes?|saved)\b.{0,30}\bwith\b|\binvite (?:my|our)\b",
    re.I,
)


def wants_to_change_list(message: str, partner: str = "") -> bool:
    """Whether someone asks for something on the shared list that only a person may do."""
    who = rf"(?:{_WHO}|{re.escape(partner)})" if partner else _WHO
    telling = rf"\b(?:tell|ask|remind|message|text) {who}\b|\blet {who} know\b"
    return bool(_CHANGE_LIST.search(message) or (partner and re.search(telling, message, re.I)))


def guesses_for(message: str, partner: str) -> bool:
    """Whether someone asks what the person they share a list with would choose. Only their votes are known."""
    return bool(partner) and bool(
        re.search(
            rf"\bwould (?:{_WHO}|{re.escape(partner)}) (?:\w+ )?(?:like|want|prefer|choose|pick|love)", message, re.I
        )
    )


def names_agreed_homes(message: str) -> bool:
    return bool(re.search(_TOGETHER, message, re.I))


def names_shared_homes(message: str) -> bool:
    return bool(re.search(f"{_SHARED}|{_TOGETHER}", message, re.I))


def asks_shared(message: str, partner: str = "") -> bool:
    """Whether someone asks how the votes on their shared list stand. "My wife would like a yard" is something else."""
    message = message.replace("\u2019", "'")
    who = rf"(?:{_WHO}|{re.escape(partner)})" if partner else _WHO
    votes = rf"\b(?:did|does|has|is) {who} (?:\w+ )?(?:vot|think|thought|sa(?:y|id)|like|want|rule|comment|against)\w*|\b{who}(?:'s)? (?:vote|comment)"
    return (
        names_shared_homes(message)
        or wants_to_change_list(message, partner)
        or bool(re.search(f"{_AGREE}|{votes}", message, re.I))
    )


_MARKET = re.compile(r"\b(?:market value|apprais\w*|comps?|comparable sales|worth on the market)\b", re.I)


def asks_offer(message: str) -> bool:
    """Whether someone asks what a home is worth to them or how far to go, rather than for its market value."""
    message = message.replace("\u2019", "'")
    return bool(_ASKS_OFFER.search(message)) and not _MARKET.search(message)


def names_an_offer(message: str) -> bool:
    """Whether an amount in a message could be an offer. "Make it 550k" changes a search instead."""
    return asks_offer(message) or bool(
        re.search(r"\b(?:offer|pa(?:y|id)|bid|seller|worth|credit|points?|negotiat|counter|PL-\d+)", message, re.I)
    )


# Questions that one tool answers best, and what to tell a model that skipped it.
_NEEDS = [
    (
        re.compile(r"\b(?:what if|(?:is|are|which|what|find|show)\b.{0,60}\bbest\b|which (?:one )?(?:should|would) (?:i|we)|worth it)", re.I),
        {"rank_homes", "compare_homes", "monthly_cost", "rent_or_buy", "affordability", "nearby", "offer_limit", "plan_tour", "decision_report", "decline"},
        "The user asked what is best for them. Call rank_homes with their conditions, then answer from its result.",
    ),
]  # fmt: skip


_ASKS_RENT_OR_BUY = re.compile(r"\brent(?:ing)? or buy(?:ing)?\b|\bbuy(?:ing)? or rent(?:ing)?\b", re.I)
_ASKS_SAVED = re.compile(r"\bwhat (?:have I|did I|homes have I) saved?\b|\b(?:show|list|see) (?:me )?my saved\b", re.I)


def skipped_lookup(
    message: str, ran: list[dict], catalog: Catalog, page_home: str | None = None, partner: str = ""
) -> tuple[str, dict] | None:
    """The tool and arguments for a fact the model answered without looking up. Told to look, small models often guess again."""
    names = {tool["name"] for tool in ran}
    if _ASKS_SAVED.search(message) and not names & {"list_saved", "rank_homes", "compare_homes"}:
        return "list_saved", {}
    home = next(filter(None, map(catalog.find, re.findall(r"\bPL-\d+\b", message, re.I))), None)
    if asks_tour(message) and "plan_tour" not in names:
        return "plan_tour", {"homes": [h.id for h in map(catalog.find, re.findall(r"\bPL-\d+\b", message, re.I)) if h]}
    if asks_report(message) and "decision_report" not in names:
        return "decision_report", {}
    if asks_shared(message, partner) and not names & {"shared_list", "plan_tour", "rank_homes", "compare_homes"}:
        return "shared_list", {"home": home.id} if home else {}
    if asks_offer(message) and "offer_limit" not in names and (home or page_home):
        return "offer_limit", {"home": home.id if home else page_home}
    if _ASKS_RENT_OR_BUY.search(message) and "rent_or_buy" not in names and home and home.deal == "sale":
        return "rent_or_buy", {"home": home.id}
    if not names:
        return ("show_home", {"home": home.id}) if home else None
    if not names & {"find_homes", "rank_homes", "affordability"}:
        for tool in ran:
            limit = tool["arguments"].get("monthly_limit")
            if tool["name"] == "set_priorities" and is_home_price(limit, message):
                wanted = {k: v for k in ("beds_min", "baths_min") if (v := tool["arguments"].get(k))}
                return "find_homes", {"price_max": limit, **wanted}
    return None


def is_home_price(limit: object, message: str) -> bool:
    """Whether a "monthly limit" is really the price of a home."""
    monthly = re.search(r"\bmonth|/\s?mo\b|\bmensual|\bal mes\b", message, re.I)
    return isinstance(limit, (int, float)) and limit >= 15_000 and not monthly


def missing_tool(message: str, tools_used: set[str]) -> str | None:
    """Advice for a model that answered without a tool it needed."""
    return next(
        (advice for asks, tools, advice in _NEEDS if asks.search(message) and not tools & tools_used),
        None,
    )


def _street(text: str, catalog: Catalog) -> bool:
    return any(text.startswith(home.address) for home in catalog.homes)


def tidy(answer: str, catalog: Catalog) -> str:
    """Plain sentences: no markup, and addresses in place of ids."""
    answer = re.sub(r"\*\*|__|`|^#+ ", "", answer, flags=re.M)

    def address(match: re.Match) -> str:
        home = catalog.find(match[0])
        return home.address if home else match[0]

    answer = re.sub(r"\bthe user's\b", "your", answer)
    answer = re.sub(r"\b(for|to|than|by|with|against) the user\b", r"\1 you", answer)
    answer = re.sub(r"\s*\(PL-\d+\)", "", answer)
    answer = re.sub(r"\bPL-(?=\d+ [A-Z])", lambda m: "" if _street(answer[m.end() :], catalog) else m[0], answer)
    answer = re.sub(r"\bPL-\d+\b", address, answer)
    # "PL-110 5214 Juniper Bell Ln" has just become the same address twice.
    answer = re.sub(r"(?<=[\w,] )Your partner\b", "your partner", answer)
    return re.sub(r"\b(\d+ [A-Z][\w ]+?(?: #\d+)?)(?:,? (?:at )?\1)+(?!\w)", r"\1", answer).strip()
