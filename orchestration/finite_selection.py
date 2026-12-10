"""Exact optimization for fully specified, small finite selections."""

from dataclasses import dataclass
from itertools import combinations
import re


MAX_ITEMS = 14
_ITEM = r"[A-Za-z][A-Za-z0-9_-]{0,31}\s*\(\s*[0-9]{1,6}\s*,\s*-?[0-9]{1,6}\s*\)"
_KEY = r'["\x60]([A-Za-z_][A-Za-z0-9_]{0,39})["\x60]'
_REQUEST = re.compile(
    rf"(?:Optimize the selection of distinct items under (?:an? )?(?:overall )?(weight|cost) limit of "
    rf"|Select a subset of items with (?:an? )?(?:total )?(weight|cost) at most )([0-9]{{1,6}})[.!]\s+"
    rf"(?:Each item is listed|Items are listed) as\s*\(\s*(weight|cost)\s*,\s*(value|profit|score)\s*\)\s*:"
    rf"\s*({_ITEM}(?:\s*,\s*{_ITEM}){{0,{MAX_ITEMS - 1}}})[.!]\s+"
    rf"Maximize (?:the )?total (value|profit|score)[.!]\s+"
    rf"Return only (?:an? )?JSON(?: object)? with an array(?: of selected (?:item )?IDs)? named {_KEY}"
    rf"\s+and (?:an? )?integer(?: named)? {_KEY}[.!]?",
    re.ASCII | re.IGNORECASE,
)
_ENTRY = re.compile(r"([A-Za-z][A-Za-z0-9_-]{0,31})\s*\(\s*([0-9]{1,6})\s*,\s*(-?[0-9]{1,6})\s*\)")


@dataclass(frozen=True)
class SelectionProblem:
    capacity: int
    items: tuple[tuple[str, int, int], ...]
    ids_key: str
    value_key: str

    def accepts(self, answer):
        if set(answer) != {self.ids_key, self.value_key}:
            return False
        names, value = answer[self.ids_key], answer[self.value_key]
        if not isinstance(names, list) or any(type(name) is not str for name in names) or type(value) is not int:
            return False
        choices = {name: (cost, score) for name, cost, score in self.items}
        if len(names) != len(set(names)) or not set(names) <= choices.keys():
            return False
        return (sum(choices[name][0] for name in names) <= self.capacity
                and sum(choices[name][1] for name in names) == value == self.solve()[self.value_key])

    def solve(self):
        # The empty subset is feasible and lexicographic order makes ties stable.
        best_ids, best_value = (), 0
        for size in range(1, len(self.items) + 1):
            for group in combinations(self.items, size):
                if sum(cost for _, cost, _ in group) > self.capacity:
                    continue
                value = sum(score for _, _, score in group)
                ids = tuple(name for name, _, _ in group)
                if value > best_value or (value == best_value and ids < best_ids):
                    best_ids, best_value = ids, value
        return {self.ids_key: list(best_ids), self.value_key: best_value}


def selection_problem(goal):
    """Decline ambiguous requests and leave their ordinary model route available."""
    if len(goal) > 2400 or (match := _REQUEST.fullmatch(goal.strip())) is None:
        return None
    limit_weight, limit_cost, capacity, unit, score, items, objective, ids_key, value_key = match.groups()
    if (limit_weight or limit_cost).casefold() != unit.casefold() or score.casefold() != objective.casefold():
        return None
    entries = tuple(sorted((name, int(cost), int(value)) for name, cost, value in _ENTRY.findall(items)))
    if len({name.casefold() for name, _, _ in entries}) != len(entries) or ids_key == value_key:
        return None
    return SelectionProblem(int(capacity), entries, ids_key, value_key)
