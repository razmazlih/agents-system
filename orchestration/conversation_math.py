"""Resolve complete arithmetic requests. Never execute code or mine numbers from arbitrary prose."""

from dataclasses import dataclass
from fractions import Fraction
import re
import unicodedata

from orchestration.arithmetic import Calculation, parse
from orchestration.web_intent import standalone_network_exclusion

_NUMBER = r"[0-9]{1,9}"
_SUM = re.compile(rf"{_NUMBER}(?:\s*(?:\+|\bplus\b|\bועוד\b)\s*{_NUMBER}){{1,15}}")
_LIST = re.compile(rf"{_NUMBER}(?:(?:,\s+|,? (?:and |ו-?)){_NUMBER}){{1,15}}")
_QUESTION = re.compile(
    r"^(?:(?:please )?(?:calculate|compute|what is|what's|how much is|sum|add)|"
    r"(?:בבקשה )?(?:ת?חשבי?|כמה (?:זה|הם)|מה(?:ו)? (?:הסכום של|סכום)))\s+")
_INPUT = re.compile(
    r"^(?:(?:calculate|compute)(?: (?:using|from) (?:only )?(?:these|the|given) (?:values|numbers|data))?|"
    r"ת?חשבי?(?: (?:רק )?לפי (?:הנתונים|המספרים|הערכים)(?: בשיחה| הבאים)?)?): *")
_TOTAL = re.compile(r"(?:what(?:'s| is) the (?:new )?(?:sum|total)|מה(?:ו)? (?:הסכום|הסך הכולל)(?: החדש)?)")
_RESULT_ONLY = re.compile(r"(?:answer|return|give) (?:with )?(?:only (?:the )?(?:result|answer|number)|(?:the )?(?:result|answer|number) only)|"
                          r"(?:ענה|עני|החזר|כתוב) רק (?:את |ב)?(?:ה?תוצאה|מספר|התשובה)")
# A rule is a transformation of a sum, not a replacement for the normal operators.
_RULE = re.compile(
    rf"(?:(?:in (?:this|our) game|(?:the )?rule|לפי כלל המשחק(?: הזה)?|במשחק(?: הזה)?|הכלל)[,:]? )?"
    rf"(?:(?:always )?add ({_NUMBER}) to (?:the |each |every )?(?:normal |regular )?sum|"
    rf"(?:הוסף|מוסיפים|נוסיף) ({_NUMBER}) ל(?:כל )?סכום(?: הרגיל)?)")
_REFERENCE = re.compile(r"(?:(?:using|according to) (?:that|the|this) rule|לפי (?:אותו )?ה?כלל)[,:]? ")
_REPLACE = re.compile(rf"(?:replace|change|החלף|שנה) (?:את )?({_NUMBER}) (?:with |to |ב-?|ל-?)({_NUMBER})")
_DURATION = r"minutes?|hours?|seconds?|דקות|שעות|שניות"
_INSTEAD = re.compile(rf"(?:use |זה )?({_NUMBER})(?: ({_DURATION}))?,? (?:not|instead of|לא|במקום) ({_NUMBER})")
_MARK = re.compile(r"^(?:correction|תיקון)\s*[!:.：,]?\s*")
_UNIT = re.compile(rf" (?:{_DURATION})$")


def _text(prompt):
    return " ".join(unicodedata.normalize("NFC", prompt).casefold().replace("’", "'").split()).replace("־", "-")


def _pieces(text):
    return [s.strip() for s in re.split(r"(?:[!?;]|\.(?![0-9]))+\s*", text) if s.strip()]


def _terms(text):
    expression = _UNIT.sub("", _QUESTION.sub("", text))
    if _SUM.fullmatch(expression) or (_LIST.fullmatch(expression) and re.match(r"(?:sum|add) ", text)):
        return re.findall(_NUMBER, expression)
    return None


def _list_correction(text, previous):
    """A request for a new sum can establish the operation for a previous list.

    Only use a single continuous list with a shared unit, no other numbers, and
    a unique old value. Never add a replacement to the earlier assistant total.
    """
    parts = _pieces(_MARK.sub("", text))
    if len(parts) != 2 or not _TOTAL.fullmatch(parts[1]) or not _MARK.match(text):
        return None
    correction = re.fullmatch(
        rf"(?:[a-zא-ת]+ ){{0,8}}({_NUMBER}) ([a-zא-ת]+),? (?:not|instead of|לא|במקום) ({_NUMBER})", parts[0])
    if not correction or len(previous) > 600:
        return None
    new, unit, old = correction.groups()
    sequence = re.fullmatch(
        rf"[^0-9+*/%−-]*?({_LIST.pattern}) {re.escape(unit)}\b[^0-9+*/%−-]*", previous)
    if not sequence:
        return None
    terms = re.findall(_NUMBER, sequence[1])
    if terms.count(old) != 1:
        return None
    return _SumState(tuple(new if term == old else term for term in terms), unit=unit)


def _replacement(text):
    parts = _pieces(_MARK.sub("", text))
    if len(parts) == 2 and _TOTAL.fullmatch(parts[-1]):
        parts.pop()
    if len(parts) != 1:
        return None
    if match := _REPLACE.fullmatch(parts[0]):
        return (*match.groups(), None)
    if match := _INSTEAD.fullmatch(parts[0]):
        return match[3], match[1], match[2]
    return None


def _rule(part):
    match = _RULE.fullmatch(part)
    return (match[1] or match[2]) if match else None


@dataclass(frozen=True)
class _SumState:
    terms: tuple[str, ...] = ()
    offset: str | None = None
    unit: str | None = None

    def apply(self, text):
        parts = _pieces(text)
        if len(parts) > 1 and standalone_network_exclusion(parts[0]):
            parts.pop(0)
        if parts and _RESULT_ONLY.fullmatch(parts[-1]):
            parts.pop()
        if len(parts) > 1 and _TOTAL.fullmatch(parts[-1]):
            parts.pop()
        offset = self.offset
        if parts and (new_rule := _rule(parts[0])):
            offset = new_rule
            parts.pop(0)
            if not parts:
                return _SumState(offset=offset)
        if len(parts) == 1:
            question = _INPUT.sub("", parts[0])
            if _REFERENCE.match(question) and offset is None:
                return _SumState()
            if terms := _terms(_REFERENCE.sub("", question)):
                unit = _UNIT.search(question)
                return _SumState(tuple(terms), offset, unit[0].strip() if unit else None)
        if change := _replacement(text):
            old, new, unit = change
            if unit and unit != self.unit:
                return _SumState()
            if self.terms.count(old) == 1 and old != self.offset:
                return _SumState(tuple(new if term == old else term for term in self.terms), self.offset, self.unit)
        # Do not carry a rule across a topic change, partial parse or an ambiguous edit.
        return _SumState()


def quantity_question(prompt, history):
    """Multiple supplied quantities or a follow-up value warrant an answer check."""
    numbers = re.findall(r"\d+(?:[.,]\d+)?", prompt)
    return len(numbers) >= 2 or bool(numbers and history and "?" in prompt and re.search(r"\d", history[-1]))


def resolved_calculation(prompt, history):
    """Return a canonical calculation only when the full request is accounted for."""
    if len(prompt) > 600 or not re.search(r"[0-9]", prompt) or re.search(r"[0-9]!", prompt):
        return None
    if history and (update := _TOTAL_UPDATE.fullmatch(_text(prompt))):
        # Bind the same aggregate question. A new unit or category may require
        # conversion or domain knowledge beyond simple addition.
        category = update[3]
        prior = _text(history[-1])
        # A repeated location can scope both the inventory and the question.
        question = re.search(
            rf"\b(?:how many|כמה) {category}(?: (?:are there|יש|(ב[א-ת]+)))?(?: (?:in total|altogether|בסך הכו?ל))?\?$",
            prior)
        if not question or (question[1] and question[1] not in prior[:question.start()].split()):
            return None
        counts = _updated_pair(prompt, history[-1])
        if counts:
            return "Calculate " + " + ".join(map(str, counts.values()))
    state = _SumState()
    previous = ""
    for turn in (*history[-6:], prompt):
        text = _text(turn) if len(turn) <= 600 else ""
        state = (previous and _list_correction(text, previous)) or state.apply(text)
        previous = text
    if state.terms:
        terms = (*state.terms, state.offset) if state.offset else state.terms
        return "Calculate " + " + ".join(terms)
    return None


# When the model shows its work, check an explicit one-for-one count update
# without treating agreement as proof of the entire free-form answer.
_COUNT = rf"({_NUMBER}) ([a-zא-ת]{{2,32}})"
# Only explicit restatements of a count followed by a request for the grand
# total qualify. Increments, differences and questions about one category do not.
_TOTAL_UPDATE = re.compile(
    rf"(?:(?:[a-zא-ת]+)[,!:.] )?(?:there are|יש) {_COUNT}[.!] "
    r"(?:how many|כמה) ([a-zא-ת]+) (?:(?:are there )?(?:in total|altogether)|(?:יש )?בסך הכו?ל)\?")
_PAIR = re.compile(rf"(?<![\w.,+*/-]){_COUNT} (?:plus|ועוד|\+) {_COUNT}\b")
_EQUATION = re.compile(rf"{_COUNT} *\+ *{_COUNT} *= *({_NUMBER})(?: [a-zא-ת]{{2,32}})?")


def corrected_counts(goal, history):
    """Bind the two operands of a narrated addition after a single labeled update."""
    previous = next((t["content"] for t in reversed(history) if t["role"] == "user"), "")
    return _updated_pair(goal, previous)


def _updated_pair(goal, previous):
    if not previous or max(len(previous), len(goal)) > 600 or "?" not in goal or "=" in goal:
        return None
    prior, current = _text(previous), _text(goal)
    if len(re.findall(r"\d+", current)) != 1 or len(re.findall(r"\d+", prior)) != 2:
        return None
    pair, change = _PAIR.search(prior), re.search(rf"(?<![\w.,+*/-]){_COUNT}\b", current)
    if (not pair or not change or pair[2] == pair[4] or change[2] not in (pair[2], pair[4])
            or re.search(r"[%*/=]", prior)):
        return None
    if _TOTAL_UPDATE.fullmatch(current) and any(
            label in _pieces(current)[-1].split() for label in (pair[2], pair[4])):
        return None
    counts = {pair[2]: int(pair[1]), pair[4]: int(pair[3])}
    counts[change[2]] = int(change[1])
    return counts


def inconsistent_count_sum(counts, answer):
    if not counts or answer.count("=") != 1:
        return False
    for part in re.split(r"[()\n]", answer):
        match = _EQUATION.fullmatch(_text(part).rstrip("."))
        if match and {match[2]: int(match[1]), match[4]: int(match[3])} == counts:
            return int(match[5]) != sum(counts.values())
    return False


# An explanation refers only to the immediately preceding calculation. Never
# search past a change of subject or use numbers from assistant messages.
_SHOW = re.compile(
    r"(?:(?:please |can you |could you )?(?:(?:show|explain|walk me through) (?:me )?"
    r"(?:(?:the|your|that|this) )?(?:math|work|calculation|steps|solution)|"
    r"(?:how did you|show me how you) (?:calculate (?:that|it)|get (?:that|this|there))|show me how you calculated (?:that|it))|"
    r"(?:(?:בבקשה|אפשר) )?(?:(?:תרא[הי]|הרא[הי]|להראות|להסביר|הסבר|הסבירי|תסבירי?) (?:לי )?(?:את )?"
    r"(?:דרך (?:ה)?חישוב|ה?חישוב|ה?שלבים|ה?דרך|ה?פתרון)|(?:תראה (?:לי )?)?איך (?:חישבת(?: את זה)?|הגעת (?:לזה|לתוצאה)))"
    r"|(?:please )?(?:explain|explain that|explain it|תסבירי?|הסבר|תפרטי?)(?: לי| בבקשה)?"
    r"|step by step|שלב (?:אחרי|אחר) שלב)(?: step by step| שלב (?:אחרי|אחר) שלב)?[.!?]*")
_SHOW_SUFFIX = re.compile(r"(?:[,.?;]+\s*|\s+(?:and |ו)?)(" + _SHOW.pattern + r")$")


@dataclass(frozen=True)
class MathRequest:
    expression: str
    calculation: Calculation
    explain: bool
    hebrew: bool
    interpreted: bool = False

    def verified_steps(self):
        """Check every displayed equation separately from expression evaluation."""
        calculation = self.calculation
        if not calculation.steps or calculation.value is None:
            return False
        for step in calculation.steps:
            lhs, _, rhs = step.partition(" = ")
            value = Fraction(rhs)
            if lhs.startswith("-("):
                if value != -Fraction(lhs[2:-1]):
                    return False
                continue
            first, op, second = lhs.split()
            a, b = Fraction(first.strip("()")), Fraction(second.strip("()"))
            if op == "^":
                if b.denominator != 1 or abs(b) > 1024 or (not a and b <= 0):
                    return False
                # Integer repeated squaring also covers negative exponents by inversion.
                power = abs(int(b))
                product = Fraction(1)
                while power:
                    if power & 1:
                        product *= a
                    power >>= 1
                    if power:
                        a *= a
                if (product if b >= 0 else 1 / product) != value:
                    return False
            elif not ((op == "+" and value - b == a) or (op == "-" and value + b == a)
                      or (op == "*" and value == a * b) or (op == "/" and b and value * b == a)):
                return False
        return value == calculation.value

    def message(self):
        if self.calculation.error:
            errors = {
                "interpretation": ("לא הצלחתי לזהות את הפעולות בוודאות. אפשר לכתוב את התרגיל בסימני חשבון?",
                                   "I couldn't identify the operations reliably. Could you write the expression using math symbols?"),
                "zero_division": ("אין אפשרות לחלק באפס.", "Division by zero is undefined."),
                "undefined": ("הביטוי אינו מוגדר.", "This expression is undefined."),
                "non_integer_power": ("החישוב המדויק תומך רק במעריכים שלמים.",
                                      "Exact calculation supports integer exponents only."),
                "limit": ("הביטוי חורג ממגבלות החישוב המדויק.", "This exceeds the exact calculation limits."),
            }
            he, en = errors.get(self.calculation.error, ("בדקו את הסוגריים ואת סימני הפעולות בביטוי.",
                                                         "Check the parentheses and operators in the expression."))
            return he if self.hebrew else en
        lines = []
        if self.interpreted:
            label = "כך פירשתי את השאלה" if self.hebrew else "I interpreted the question as"
            lines.append(f"{label} `{self.expression.removeprefix('Calculate ')}`.")
        if not self.explain:
            return "\n\n".join([*lines, str(self.calculation.value)])
        if len(self.calculation.steps) > 1:
            lines.append("נחשב קודם בתוך סוגריים, אחר כך חזקות, כפל וחילוק, ולבסוף חיבור וחיסור."
                         if self.hebrew else
                         "Work inside parentheses first, then evaluate powers, multiplication and division, "
                         "and finally addition and subtraction.")
        lines.extend(f"{i}. `{step}`" for i, step in enumerate(self.calculation.steps, 1))
        conclusion = "התוצאה היא" if self.hebrew else "The result is"
        return "\n\n".join([*lines, f"{conclusion} **{self.calculation.value}**."])


def explanation_source(prompt, history):
    """Return only the user turn directly connected by a chain of requests for steps."""
    if not _SHOW.fullmatch(_text(prompt)):
        return None
    return next((turn for turn in reversed(history[-6:]) if not _SHOW.fullmatch(_text(turn))), None)


def math_request(prompt: str, history) -> MathRequest | None:
    """Resolve a complete turn, including requests for a reproducible derivation."""
    if len(prompt) > 600:
        return None
    hebrew = bool(re.search("[א-ת]", prompt))
    history = list(history[-6:])
    explain = False
    while _SHOW.fullmatch(_text(prompt)):
        if not history:
            return None
        explain = True
        prompt = history.pop()
        if len(prompt) > 600:
            return None
    text = _text(prompt)
    if suffix := _SHOW_SUFFIX.search(text):
        text = text[:suffix.start()].strip()
        explain = True
    # A standalone constraint may be removed only after matching the full clause.
    first, sep, rest = text.partition(". ")
    if sep and standalone_network_exclusion(first):
        text = rest
    expression = resolved_calculation(text, history) or text
    calculation = parse(expression)
    if calculation is None:
        return None
    return MathRequest(expression, calculation, explain, hebrew)
