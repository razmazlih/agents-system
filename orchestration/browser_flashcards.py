"""Plan the checks and structured content for a small local flashcard deck."""

from dataclasses import dataclass
import re
from typing import Annotated

from pydantic import Field

from execution.protocol import Strict


_COUNT = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_FLASHCARDS = re.compile(
    r"\s*(?:build|create|make)\s+an?\s+(?:interactive\s+)?flashcard\s+(?:web|browser)\s+app\s+"
    r"with\s+(?P<count>two|three|four|five|six|[2-6])\s+(?:flash)?cards\s+about\s+"
    r"(?P<topic>[\w -]{1,64})[.!]\s+"
    r"start\s+with\s+a\s+question,\s+click\s+Flip\s+to\s+reveal\s+(?:its|the)\s+answer,\s+"
    r"click\s+Next\s+to\s+show\s+the\s+next\s+question,\s+and\s+click\s+Previous\s+to\s+"
    r"return\s+to\s+the\s+previous\s+question[.!]?\s*",
    re.I,
)


class Card(Strict):
    question: Annotated[str, Field(min_length=3, max_length=140)]
    answer: Annotated[str, Field(min_length=1, max_length=140)]


class DeckContent(Strict):
    cards: list[Card] = Field(min_length=2, max_length=6)


@dataclass(frozen=True)
class FlashcardBrief:
    count: int
    topic: str

    def browser_plan(self, cards):
        def click(label, text):
            return ["click_expect_change", f'button[aria-label="{label}"]', "#card-text", text]

        actions = [["expect_text_exact", "#card-text", cards[0][0]]]
        for index, (question, answer) in enumerate(cards):
            if index:
                actions.append(click("Next", question))
            actions.append(click("Flip", answer))
        actions.append(click("Previous", cards[-2][0]))
        return {
            "design": f"Show {self.count} flashcards about {self.topic}, with flip and navigation.",
            "browser": {"actions": actions},
        }

    def source(self, cards):
        from .browser_flashcard_source import render_flashcard_source

        return render_flashcard_source(f"Flashcards · {self.topic}", cards)


def parse_flashcards(goal):
    match = _FLASHCARDS.fullmatch(goal)
    if not match or re.search(r"\b(?:with|using|include|plus)\b", match["topic"], re.I):
        return None
    count = match["count"].casefold()
    return FlashcardBrief(_COUNT[count] if count in _COUNT else int(count), match["topic"].strip())
