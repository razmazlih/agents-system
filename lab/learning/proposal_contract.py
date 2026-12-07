"""Data-only vocabulary for generated evaluation case descriptors."""

from lab.dynamic.contract import DIFFICULTIES

from .contracts import LearningError, bounded, json_object, matching

VERSION = 1
VARIATIONS = ("partial_correction", "ignored_draft")


def descriptor(value):
    json_object(value, 512)
    required = {"family", "variation", "difficulty"}
    allowed = required | {"composition"} if value.get("family") == "new" else required
    if not required <= value.keys() <= allowed or value["difficulty"] not in DIFFICULTIES:
        raise LearningError("invalid_input")
    if value["family"] == "new":
        matching(value["variation"], r"[a-z][a-z_]{1,39}")
        if "composition" in value:
            composition = value["composition"]
            if (
                type(composition) is not dict
                or composition.keys() != {"families", "operation"}
                or composition["operation"] not in ("compare", "reconcile", "prioritize")
                or type(composition["families"]) is not list
                or len(composition["families"]) != 2
            ):
                raise LearningError("invalid_input")
            a, b = (bounded(family, 1, 30) for family in composition["families"])
            if a == b:
                raise LearningError("invalid_input")
    elif type(value["family"]) is not int or value["family"] != 2 or value["variation"] not in VARIATIONS:
        raise LearningError("invalid_input")
    return dict(value)
