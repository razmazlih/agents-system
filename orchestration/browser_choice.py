"""Derive an exact selection app and verification from a complete pricing brief."""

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


@dataclass(frozen=True)
class MonthlyChoice:
    options: tuple[tuple[str, str], ...]

    def browser_plan(self):
        actions = [["expect_text_exact", "#summary", "No plan selected"]]
        for index in (1, 2, 1):
            label, price = self.options[index - 1]
            selector = f"#option-{index}"
            actions.extend((
                ["expect_text_exact", selector, label],
                ["click_expect_change", selector, "#summary", f"{label} — {price} per month"],
            ))
        return {
            "design": "Choose between the requested plans and show the selected monthly price.",
            "browser": {"actions": actions},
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
