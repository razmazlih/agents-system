"""Compile explicit append-and-mark checklists and their browser witnesses."""

from dataclasses import dataclass
import re


_WORD = r"[a-z][a-z-]{1,22}"
_CAPTION = r"[a-z][a-z -]{1,22}?"
_MARKABLE_LIST = re.compile(
    rf"\s*(?:build|create|make)\s+an?\s+(?:interactive\s+)?"
    rf"(?P<title>[a-z][a-z -]{{0,35}}?)(?:checklist|list)\s+(?:web app|browser app|website)[.!]\s+"
    rf"(?:enter|type)\s+a\s+new\s+(?P<item>{_WORD})\s+and\s+click\s+(?P<add>{_CAPTION})\s+"
    rf"to\s+(?:append|add)\s+it\s+to\s+the\s+list[.!]\s+"
    rf"each\s+(?P<row>{_WORD})\s+(?:needs|has)\s+its\s+own\s+(?P<mark>{_CAPTION})\s+button\s+"
    rf"that\s+marks\s+only\s+that\s+(?P<marked_item>{_WORD})\s+as\s+(?P<status>{_WORD})[.!]\s+"
    rf"show\s+how\s+many\s+(?P<plural>{_WORD})\s+are\s+(?P<counted>{_WORD})\s+"
    rf"and\s+keep\s+both\s+(?P<visible>{_WORD})\s+visible\s+when\s+one\s+is\s+marked\s+"
    rf"(?P<visible_status>{_WORD})[.!]\s+start\s+with\s+an\s+empty\s+list[.!]?\s*",
    re.I,
)


@dataclass(frozen=True)
class MarkableListBrief:
    title: str
    item: str
    add_label: str
    mark_label: str
    status: str

    @property
    def inactive(self):
        return f"Not {self.status}"

    @property
    def active(self):
        return self.status.capitalize()

    def browser_plan(self):
        first, second = ("Canvas pouch", "Travel journal") if self.item == "item" else (
            f"First {self.item}", f"Second {self.item}",
        )

        def row(index, field):
            return f"#items > li:nth-child({index}) .{field}"

        return {
            "design": f"Add {self.item} entries and mark each independently as {self.status}.",
            "browser": {"actions": [
                ["expect_text_exact", "#items", ""],
                ["expect_text_exact", "#packed-count", "0"],
                ["fill", "#item", first],
                ["expect_text_exact", "#add", self.add_label],
                ["click_expect_change", "#add", row(1, "item-name"), first],
                ["expect_text_exact", row(1, "item-status"), self.inactive],
                ["fill", "#item", second],
                ["click_expect_change", "#add", row(2, "item-name"), second],
                ["expect_text_exact", row(2, "item-status"), self.inactive],
                ["expect_text_exact", row(1, "mark"), self.mark_label],
                ["click_expect_change", row(1, "mark"), row(1, "item-status"), self.active],
                ["expect_text_exact", row(2, "item-status"), self.inactive],
                ["expect_text_exact", "#packed-count", "1"],
                ["expect_text_exact", row(1, "item-name"), first],
                ["expect_text_exact", row(2, "item-name"), second],
                ["expect_text_exact", row(2, "mark"), self.mark_label],
                ["click_expect_change", row(2, "mark"), row(2, "item-status"), self.active],
                ["expect_text_exact", row(1, "item-status"), self.active],
                ["expect_text_exact", "#packed-count", "2"],
            ]},
        }

    def source(self):
        from .browser_markable_list_source import render_markable_list_source

        return render_markable_list_source(self.title, self.item.capitalize(), self.add_label, self.mark_label,
                                           self.inactive, self.active, f"{self.active} count")


def parse_markable_list(goal):
    match = _MARKABLE_LIST.fullmatch(goal)
    if not match:
        return None
    item, status = match["item"].casefold(), match["status"].casefold()
    plural = item[:-1] + "ies" if item.endswith("y") and item[-2] not in "aeiou" else item + "s"
    title = match["title"].strip()
    if (not title or re.search(r"\b(?:and|with|using|plus)\b", title, re.I)
            or {match["row"].casefold(), match["marked_item"].casefold()} != {item}
            or {match["plural"].casefold(), match["visible"].casefold()} != {plural}
            or match["counted"].casefold() != status
            or match["visible_status"].casefold() not in {status, "done"}
            or match["add"].casefold() == match["mark"].casefold()):
        return None
    return MarkableListBrief(title.capitalize() + " checklist", item, match["add"], match["mark"], status)


_FILTERED_LIST = re.compile(
    rf"\s*(?:build|create|make) an? (?:interactive )?(?:browser app|web app|website) for "
    rf"(?:(?:a|an) )?(?P<title>[a-z][a-z -]{{1,40}}?)[.!]\s+"
    rf"(?:let me|let users|allow users to) add an? (?P<item>{_WORD})(?: title| name)?,\s*"
    rf"filter between all (?P<all>{_WORD}) and (?P<inactive>{_WORD}) (?P<filtered>{_WORD}),\s*"
    rf"and mark an? (?P<marked>{_WORD}) as (?P<active>{_WORD})[.!]\s+"
    rf"(?:show|display) how many (?P<counted>{_WORD}) (?P<counted_items>{_WORD}) remain[.!]?\s*",
    re.I,
)
_COMPLEMENTARY_STATES = {("read", "unread"), ("done", "open"), ("completed", "incomplete")}


@dataclass(frozen=True)
class FilteredListBrief:
    title: str
    item: str
    plural: str
    active: str
    inactive: str

    def browser_plan(self):
        first, second = f"First {self.item}", f"Second {self.item}"
        first_row = "#items > li:nth-child(1)"
        second_row = "#items > li:nth-child(2)"
        only_name = "#items > li:only-child .item-name"
        active, inactive = self.active.capitalize(), self.inactive.capitalize()
        return {
            "design": f"Add {self.plural}, mark each as {self.active}, and filter without changing the remaining count.",
            "browser": {"actions": [
                ["expect_text_exact", "#items", ""],
                ["expect_text_exact", "#packed-count", "0"],
                ["fill", "#item", first],
                ["click_expect_change", "#add", first_row + " .item-name", first],
                ["fill", "#item", second],
                ["click_expect_change", "#add", second_row + " .item-name", second],
                ["expect_text_exact", "#packed-count", "2"],
                ["click_expect_change", first_row + " .mark", first_row + " .item-status", active],
                ["expect_text_exact", second_row + " .item-status", inactive],
                ["expect_text_exact", "#packed-count", "1"],
                ["click_expect_change", "#show-unmarked", only_name, second],
                ["expect_text_exact", "#packed-count", "1"],
                ["click_expect_change", "#show-all", first_row + " .item-name", first],
                ["expect_text_exact", first_row + " .item-status", active],
                ["expect_text_exact", second_row + " .item-name", second],
                ["expect_text_exact", "#packed-count", "1"],
            ]},
        }

    def source(self):
        from .browser_markable_list_source import render_markable_list_source

        return render_markable_list_source(
            self.title, self.item.capitalize(), f"Add {self.item}", f"Mark as {self.active}",
            self.inactive.capitalize(), self.active.capitalize(), f"{self.inactive.capitalize()} {self.plural}",
            filters=(f"All {self.plural}", f"{self.inactive.capitalize()} {self.plural}"),
        )


def parse_filtered_list(goal):
    match = _FILTERED_LIST.fullmatch(goal)
    if match is None:
        return None
    labels = {key: value.casefold() for key, value in match.groupdict().items()}
    item = labels["item"]
    plural = item[:-1] + "ies" if item.endswith("y") and item[-2] not in "aeiou" else item + "s"
    if ({labels[key] for key in ("all", "filtered", "counted_items")} != {plural}
            or labels["marked"] != item or labels["counted"] != labels["inactive"]
            or (labels["active"], labels["inactive"]) not in _COMPLEMENTARY_STATES
            or re.search(r"\b(?:and|with|using|plus)\b", labels["title"])):
        return None
    return FilteredListBrief(match["title"].strip().capitalize(), item, plural, labels["active"], labels["inactive"])


def explicit_persistent_toggle_plan(goal, labels):
    """Compile checks for named rows whose binary state survives a reload."""
    seed = re.search(r"\bstart with (?:two|three|2|3) ([a-z][a-z -]{1,25}):\s*([^.!?]{3,160})[.!?]", goal, re.I)
    transition = re.search(
        r"\beach (?:row|item|entry) has (?:an? )?([A-Z][\w -]{0,23}?) button "
        r"which changes to ([A-Z][\w -]{0,23}?) while that (?:row|item|entry) is ([\w -]{2,28})[.!?]",
        goal, re.I,
    )
    filtered = re.search(r"\binclude (?:an? )?([A-Z][\w -]{0,23}?) checkbox\b", goal, re.I)
    if (not seed or not transition or not filtered
            or not re.search(r"\bshow the number .{2,36} even when filtered\b", goal, re.I)
            or not re.search(r"\bkeep the .{2,36} states? after refreshing the page\b", goal, re.I)
            or re.search(r"\b(?:also|sort|delete|export|history|upload|server|database)\b", goal, re.I)):
        return None
    entries = [part.strip() for part in re.split(r",\s*(?:and\s+)?|\s+and\s+", seed[2])]
    if (len(entries) not in {2, 3} or len(set(entries)) != len(entries)
            or any(not re.fullmatch(r"[\w][\w -]{0,30}", entry) for entry in entries)):
        return None
    idle, active, state = transition.groups()
    if labels != {idle} or idle.casefold() == active.casefold():
        return None
    if not re.search(r"\bnumber " + re.escape(state) + r" even when filtered\b", goal, re.I):
        return None
    count_caption = state.capitalize() + ":"
    actions = [["expect_text_exact", f"#name-{index}", label] for index, label in enumerate(entries, 1)]
    actions.extend([
        ["expect_text_exact", "#toggle-1", idle],
        ["click_expect_change", "#toggle-1", "#toggle-1", active],
        ["click_expect_change", "#toggle-2", "#toggle-2", active],
        ["expect_text_exact", "#count", f"{count_caption} 2"],
        ["navigate", "/"],
        ["expect_text_exact", "#toggle-1", active],
        ["expect_text_exact", "#toggle-2", active],
        ["set_checked", "#filter", True],
        ["expect_hidden", "#name-1"],
        ["expect_hidden", "#name-2"],
        ["expect_text_exact", "#count", f"{count_caption} 2"],
        ["set_checked", "#filter", False],
        ["click_expect_change", "#toggle-2", "#toggle-2", idle],
        ["expect_text_exact", "#count", f"{count_caption} 1"],
        ["navigate", "/"],
        ["expect_text_exact", "#toggle-1", active],
        ["expect_text_exact", "#toggle-2", idle],
    ])
    return {
        "design": (
            f"Render {', '.join(entries)} in order inside list #items. On each row put its name in a separate "
            "element with class item-name and ID name-N and its button with ID toggle-N, numbering from one. "
            f"Keep the button ID unchanged as its label changes from {idle} to {active} and back. "
            f"Start all rows available. Label the native checkbox #filter {filtered[1]}. "
            "When filtering, hide active rows with the hidden attribute without changing their state. "
            f"Always render #count as {count_caption} followed by a space and the number of active rows, including hidden rows. "
            "Persist row states with localStorage and restore them before rendering. Default the filter to unchecked."
        ),
        "browser": {"actions": actions},
    }
