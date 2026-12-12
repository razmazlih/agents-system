"""Derive selection apps and their checks from complete choice briefs."""

from dataclasses import dataclass
import re


_LABEL = r"[A-Za-z][A-Za-z0-9 -]{0,23}?"
_PRICE = r"[$€£][0-9]{1,5}(?:\.[0-9]{2})?"
_MONTHLY_CHOICE = re.compile(
    rf"\s*(?:build|create|make)\s+an?\s+(?:interactive\s+)?(?:browser app|web app|website)\s+"
    rf"(?:for\s+(?:choosing|picking|selecting)|to\s+(?:choose|pick|select))\s+a\s+monthly\s+"
    rf"(?:subscription|plan)[.!]\s+show\s+(?P<first>{_LABEL})\s+and\s+(?P<second>{_LABEL})\s+"
    rf"(?:options|plans)\s+(?:with prices of|at)\s+(?P<first_price>{_PRICE})\s+and\s+"
    rf"(?P<second_price>{_PRICE})[.!]\s+click\s+(?P<click_first>{_LABEL})\s+"
    rf"(?:or|and)\s+click\s+(?P<click_second>{_LABEL})\s+to\s+(?:show|display)\s+"
    rf"(?:its|the)\s+name\s+and\s+monthly\s+price\s+in\s+(?:a|the)\s+summary[.!]\s+"
    rf"start\s+with\s+no\s+plan\s+selected[.!]?\s*",
    re.I,
)
_SWATCH_CHOICE = re.compile(
    rf"\s*(?:build|create|make)\s+an?\s+(?:interactive\s+)?(?:palette|color|colour)\s+"
    rf"(?:browser app|web app|website)[.!]\s+show\s+two\s+swatches,?\s+"
    rf"(?:labeled|labelled|named)\s+(?P<first>{_LABEL})\s+and\s+(?P<second>{_LABEL})[.!]\s+"
    rf"click\s+(?P<click_first>{_LABEL})\s+to\s+show\s+(?P<shown_first>{_LABEL})\s+selected,?\s+"
    rf"and\s+click\s+(?P<click_second>{_LABEL})\s+to\s+show\s+(?P<shown_second>{_LABEL})\s+selected[.!]\s+"
    rf"show\s+the\s+selection\s+as\s+(?:both\s+)?text\s+and\s+colou?r[.!]\s+"
    rf"start\s+with\s+no\s+swatch\s+selected[.!]?\s*",
    re.I,
)
_SWATCH_COLORS = {
    "black": "#000000", "white": "#ffffff", "gray": "#808080", "grey": "#808080",
    "navy": "#000080", "blue": "#0000ff", "teal": "#008080", "green": "#008000",
    "lime": "#00ff00", "red": "#ff0000", "coral": "#ff7f50", "orange": "#ffa500",
    "yellow": "#ffff00", "gold": "#ffd700", "purple": "#800080", "pink": "#ffc0cb",
}


def _choice_checks(options, empty, *, colors=()):
    actions = [["expect_text_exact", "#summary", empty]]
    for index in (1, 2, 1):
        label, selected = options[index - 1]
        button = f"#option-{index}"
        actions.extend((
            ["expect_text_exact", button, label],
            ["click_expect_change", button, "#summary", selected],
        ))
        if colors:
            actions.append(["expect_background_color", "#selected-swatch", colors[index - 1]])
    return actions


@dataclass(frozen=True)
class MonthlyChoice:
    options: tuple[tuple[str, str], ...]

    def browser_plan(self):
        choices = tuple((label, f"{label} — {price} per month") for label, price in self.options)
        return {
            "design": "Choose between the requested plans and show the selected monthly price.",
            "browser": {"actions": _choice_checks(choices, "No plan selected")},
        }

    def source(self):
        from .browser_choice_source import render_choice_source

        return render_choice_source("Choose a plan", self.options, "No plan selected")


def parse_monthly_choice(goal):
    match = _MONTHLY_CHOICE.fullmatch(goal)
    if not match:
        return None
    labels = [match["first"], match["second"]]
    named_clicks = {match["click_first"].casefold(), match["click_second"].casefold()}
    if len(named_clicks) != 2 or named_clicks != {label.casefold() for label in labels}:
        return None
    return MonthlyChoice(tuple(zip(labels, (match["first_price"], match["second_price"]), strict=True)))


@dataclass(frozen=True)
class SwatchChoice:
    options: tuple[tuple[str, str, str], ...]

    def browser_plan(self):
        choices = tuple((label, selected) for label, _, selected in self.options)
        colors = tuple(color for _, color, _ in self.options)
        return {
            "design": "Choose between the requested swatches and show the selected text and color.",
            "browser": {"actions": _choice_checks(choices, "No swatch selected", colors=colors)},
        }

    def source(self):
        from .browser_choice_source import render_swatch_source

        return render_swatch_source("Choose a color", self.options, "No swatch selected")


def parse_swatch_choice(goal):
    match = _SWATCH_CHOICE.fullmatch(goal)
    if not match:
        return None
    options = []
    for position in ("first", "second"):
        label = match[position]
        shown = match[f"shown_{position}"]
        color = _SWATCH_COLORS.get(label.casefold())
        if not color or label.casefold() != shown.casefold() or label.casefold() != match[f"click_{position}"].casefold():
            return None
        options.append((label, color, f"{shown} selected"))
    if options[0][1] == options[1][1]:
        return None
    return SwatchChoice(tuple(options))
