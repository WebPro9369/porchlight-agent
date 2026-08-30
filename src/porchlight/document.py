"""Draws the decision report as a PDF of exactly one Letter page.

It only lays out what `tools.build_report` found and works nothing out itself. If the text is too long for the page, everything
is drawn again a little smaller.
"""

from datetime import date
from pathlib import Path

from fpdf import FPDF
from fpdf.enums import XPos, YPos

from .tour import clock, length

FONTS = Path(__file__).parent / "data" / "fonts"
INK, SOFT, ACTION, LINE, LAMP = (20, 42, 54), (82, 103, 114), (11, 95, 138), (211, 221, 225), (253, 243, 216)
MARGIN = 15  # millimeters
SIZES = (1.0, 0.94, 0.88, 0.82, 0.76, 0.7, 0.64)


def one_page(block: dict, sample: bool = False) -> bytes:
    for size in SIZES:
        page = _Page(block, sample, size)
        if page.fits:
            break
    return bytes(page.pdf.output())


class _Page:
    def __init__(self, block: dict, sample: bool, size: float):
        self.block, self.size = block, size
        self.pdf = pdf = FPDF(format="letter")
        pdf.add_font("Sans", "", FONTS / "PublicSans-Regular.ttf")
        pdf.add_font("Sans", "B", FONTS / "PublicSans-Bold.ttf")
        self._known = set(pdf.fonts["sans"].cmap)
        pdf.set_title("Home decision report")
        pdf.set_lang("en-US")
        pdf.set_margins(MARGIN, MARGIN)
        pdf.c_margin = 0
        pdf.set_auto_page_break(False)
        pdf.add_page()
        self.width = pdf.epw
        self._head()
        self._homes()
        self._section("What would change the answer")
        self._list([c["text"] for c in block["changes"]] or [block["tested"]])
        self._before_you_decide()
        self._foot(sample)
        self.fits = pdf.get_y() <= pdf.h - MARGIN + 3

    def _clean(self, text: str) -> str:
        """Without characters the font can't draw."""
        return "".join(c if ord(c) in self._known else "?" for c in text)

    def _name(self, name: str) -> str:
        return name if all(ord(c) in self._known for c in name) else "Your partner"

    def _style(self, points: float, color: tuple = INK, bold: bool = False) -> float:
        """Sets the font and returns the height of a line in millimeters."""
        self.pdf.set_font("Sans", "B" if bold else "", points * self.size)
        self.pdf.set_text_color(*color)
        return points * self.size * 0.3528 * 1.38

    def _text(self, text: str, points: float = 9.5, color: tuple = INK, bold: bool = False, x: float | None = None,
              width: float | None = None, after: float = 0) -> None:  # fmt: skip
        height = self._style(points, color, bold)
        x = MARGIN if x is None else x
        self.pdf.set_x(x)
        self.pdf.multi_cell(width or self.width, height, self._clean(text), align="L", new_x=XPos.LEFT, new_y=YPos.NEXT)
        self.pdf.set_y(self.pdf.get_y() + after * self.size)

    def _section(self, title: str) -> None:
        self.pdf.set_y(self.pdf.get_y() + 4.5 * self.size)
        self._text(title, 11.5, ACTION, bold=True, after=1)

    def _list(self, items: list[str], x: float = MARGIN, width: float | None = None) -> None:
        width = width or self.width
        for item in items:
            top = self.pdf.get_y()
            self.pdf.set_fill_color(*ACTION)
            self.pdf.circle(x + 1, top + 2.3 * self.size, 0.55, style="F")
            self._text(item, x=x + 4, width=width - 4, after=1)

    def _head(self) -> None:
        block, pdf = self.block, self.pdf
        day = date.fromisoformat(block["date"])
        height = self._style(9, SOFT)
        basis = f"Porchlight decision report, {day:%B} {day.day}, {day.year}"
        pdf.cell(self.width, height, basis, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_y(pdf.get_y() + 2 * self.size)
        self._text(block["headline"], 19, bold=True, after=1)
        self._text(block["why"], 10.5)
        compared = f"Compared: {block['basis']}."
        if block["left_out"]:
            compared += f" Left out: {' and '.join(block['left_out'])}."
        self._text(compared, 9, SOFT, after=3)

    def _rows(self) -> list[tuple[str, list[str]]]:
        """The table under the addresses. A row that would be empty for every home is left out."""
        homes, names = self.block["homes"], self.block["names"]
        rent = homes[0]["home"]["deal"] == "rent"
        rows = [
            ("Rent" if rent else "Asking price", [h["home"]["price_text"] for h in homes]),
            ("Full monthly cost", [_monthly(h) for h in homes]),
            ("Size", [f"{h['home']['beds']} bd, {h['home']['baths']:g} ba, {h['home']['sqft']:,} sqft" for h in homes]),
        ]
        for i, name in enumerate(names):
            if any(h["hours"][i] for h in homes):
                label = (
                    "Travel a month" if len(names) == 1 else "Your travel" if i == 0 else f"{self._name(name)}'s travel"
                )
                rows.append((label, [f"{h['hours'][i]:g} hours a month" for h in homes]))
        if any(h["missing"] for h in homes):
            rows.append(("Wishes not listed", [_capital(", ".join(h["missing"])) or "None" for h in homes]))
        if not rent:
            rows.append(("Price to come first", [_worth(h, h["home"]["id"] == self.block["best"]) for h in homes]))
        if any(h["wins"] is not None for h in homes):
            rows.append(("Came first in tests", [f"{round((h['wins'] or 0) * 100)} of 100" for h in homes]))
        if any(h["votes"] for h in homes):
            rows.append(("Votes", [self._votes(h["votes"]) for h in homes]))
        return rows

    def _votes(self, votes: dict | None) -> str:
        if not votes:
            return "Not voted yet"
        other = self._name(self.block["voter"])
        return f"You {votes['mine']}, {other} {votes['theirs'] or 'not yet'}"

    def _homes(self) -> None:
        pdf, homes = self.pdf, self.block["homes"]
        label = 36.0
        column = (self.width - label) / len(homes)
        top = pdf.get_y()
        best = next(i for i, h in enumerate(homes) if h["home"]["id"] == self.block["best"])
        # Measured first, so that the tint can go under the text.
        rows = self._rows()
        head = self._style(10.5, bold=True)
        titles = [self._clean(h["home"]["address"]) for h in homes]
        title = max(len(self._lines(t, column - 4)) for t in titles) * head
        area = self._style(8.5)
        line = self._style(9)
        tall = [
            max(len(self._lines(self._clean(c), column - 4)) for c in cells) * line + 2 * self.size for _, cells in rows
        ]
        head_height = title + area + 3.5 * self.size
        pdf.set_fill_color(*LAMP)
        pdf.rect(MARGIN + label + best * column, top, column, head_height + sum(tall), style="F")

        for i, h in enumerate(homes):
            x = MARGIN + label + i * column + 2
            pdf.set_y(top + 1.5 * self.size)
            self._text(titles[i], 10.5, bold=True, x=x, width=column - 4)
            pdf.set_y(top + 1.5 * self.size + title)
            self._text(f"{_place(h['place'])}, {h['home']['area']}", 8.5, SOFT, x=x, width=column - 4)
        y = top + head_height
        pdf.set_draw_color(*LINE)
        for (name, cells), height in zip(rows, tall, strict=True):
            pdf.line(MARGIN, y, MARGIN + self.width, y)
            for x, width, words, color in (
                (MARGIN, label, name, SOFT),
                *((MARGIN + label + i * column + 2, column - 4, cell, INK) for i, cell in enumerate(cells)),
            ):
                pdf.set_y(y + self.size)
                self._text(words, 9, color, x=x, width=width, bold=name == "Full monthly cost" and color == INK)
            y += height
        pdf.line(MARGIN, y, MARGIN + self.width, y)
        pdf.set_y(y + 2.5 * self.size)
        self._list([h["against"] for h in homes if h["against"]])

    def _lines(self, text: str, width: float) -> list[str]:
        return self.pdf.multi_cell(width, 1, text, align="L", dry_run=True, output="LINES")

    def _before_you_decide(self) -> None:
        """Checks on the left, visits on the right."""
        pdf, visits = self.pdf, self.block["visits"]
        gap, left = 8, self.width * 0.6
        self.pdf.set_y(pdf.get_y() + 4.5 * self.size)
        top = pdf.get_y()
        self._text(
            f"Check at {self.block['headline'].split(' comes out')[0]}", 11.5, ACTION, bold=True, width=left, after=1
        )
        self._list(self.block["checks"], width=left)
        bottom = pdf.get_y()
        x, width = MARGIN + left + gap, self.width - left - gap
        pdf.set_y(top)
        self._text("See them in one trip", 11.5, ACTION, bold=True, x=x, width=width, after=1)
        for stop in visits["stops"]:
            self._text(f"{clock(stop['arrive'])}  {stop['address']}", x=x, width=width, after=0.6)
        done = f"Done by {clock(visits['finish'])}, with {length(visits['driving'])} of driving. Nothing is booked."
        self._text(done, 8.5, SOFT, x=x, width=width)
        pdf.set_y(max(bottom, pdf.get_y()))

    def _foot(self, sample: bool) -> None:
        pdf, s = self.pdf, self.block["settings"]
        pdf.set_y(pdf.get_y() + 4 * self.size)
        pdf.line(MARGIN, pdf.get_y(), MARGIN + self.width, pdf.get_y())
        pdf.set_y(pdf.get_y() + 2 * self.size)
        facts = []
        if s["places"]:
            facts.append(
                "Trips a week: "
                + ", ".join(f"{p['name']} {p['trips']:g}" for p in s["places"])
                + f". An hour counts as ${s['hour_value']:g}."
            )
        if s["partner_places"]:
            theirs = ", ".join(f"{p['name']} {p['trips']:g}" for p in s["partner_places"])
            facts.append(f"{self._name(self.block['names'][1])}'s trips a week: {theirs}.")
        if s["wishes"]:
            facts.append(f"Wishes: {', '.join(s['wishes'])}.")
        if s["monthly_limit"]:
            facts.append(f"Monthly limit: ${s['monthly_limit']:,}.")
        if s["rate"] is not None:
            down = (
                f"${s['down_payment']:,}" if s["down_payment"] is not None else f"{s['down_percent']:g}% of the price"
            )
            facts.append(f"Down payment: {down}.")
        facts += self.block["notes"]
        if sample:
            facts.append("The homes on this page are made-up samples, not real listings.")
        facts.append("This isn't financial or legal advice.")
        self._text(" ".join(facts), 7.5, SOFT)


def _place(number: int) -> str:
    return {1: "First", 2: "Second", 3: "Third"}.get(number, f"Number {number}")


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _monthly(row: dict) -> str:
    over = f", ${row['over_limit']:,} over your limit" if row["over_limit"] else ""
    return f"${row['monthly']:,}{over}"


def _worth(row: dict, best: bool) -> str:
    if not row["worth"]:
        return "No price would do"
    return f"Up to ${row['worth']:,}" if best else f"${row['worth']:,} or less"
