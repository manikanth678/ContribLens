"""Match explicit contributions and holds in a post's own prose."""

from __future__ import annotations

import re
from collections.abc import Iterator


def _patterns(*expressions: str) -> list[re.Pattern]:
    return [re.compile(expression, re.I) for expression in expressions]


_TASK = (
    r"(?:work on|take(?: on)?|pick up|handle|implement|fix|tackle|address) (?:this|it)\b"
    r"|pick (?:this|it) up\b"
    r"|(?:implement|submit|contribute|prepare) (?:a |the )?(?:fix|change|solution|patch|feature)\b"
)
_PR = r"(?:submit|open|send|raise|prepare|draft|put together|contribute) (?:a |the |my )?(?:draft )?(?:pr|pull request|patch)\b"

ACTIVE_CLAIM_PATTERNS = _patterns(
    rf"\bi(?:'ll| will| can) (?:{_TASK}|{_PR})",
    r"\bi(?:'m| am) (?:still |currently |already )?(?:working on|taking|handling|implementing|fixing) (?:this|it)\b",
    r"\bi(?:'m| am) (?:still |currently |already )?(?:working on|preparing|writing) (?:a|the) (?:fix|patch|pr|pull request)\b",
    r"\bi(?:'m| am) (?:already |still )?on it\b",
    r"\bi(?:'ve| have) (?:got|taken) (?:this|it)(?: (?:one|issue|on|covered|handled))?(?=[.!?,;:]|$)",
    # Work already started
    r"\bi(?:'ve| have) (?:already )?(?:started|begun) (?:work(?:ing)? on|on) (?:this|it)\b",
    r"\bi (?:already )?(?:started|began) (?:work(?:ing)? on|on) (?:this|it)\b",
    r"\bi(?:'ve| have) (?:already )?been working on (?:this|it)\b",
    r"\bi(?:'m| am) (?:already |currently )?(?:started|underway) (?:on )?(?:this|it)\b",
    # PR preparation / existing PR
    r"\bi(?:'ve| have) (?:already )?(?:got|opened|created) (?:a |the |my )?(?:draft )?(?:pr|pull request)\b",
    # Requests to take ownership
    r"\b(?:please )?assign (?:me|this (?:issue )?to me)\b",
    r"^/assign(?:-me| +@?me)?[.!]?$",
    # Maintainer-approved contributions
    r"\bmaintainer (?:has )?approved (?:my|this|the) (?:contribution|work|pr|pull request|implementation)\b",
    r"\b(?:got|received|have) (?:the )?(?:maintainer'?s?|owner'?s?) (?:approval|go[- ]ahead|greenlight)\b",
)

INTENT_CLAIM_PATTERNS = _patterns(
    rf"\bi(?:'d| would) (?:like|love) to (?:{_TASK}|{_PR})",
    rf"^(?:happy|willing|would love) to (?:{_TASK}|{_PR})",
    r"\b(?:can|may|could) i (?:please )?take a (?:look|stab|crack) at (?:this|it)\b",
    r"\bi(?:'ll| will| can| could| would like to) (?:work on|take on) (?:a |the )?(?:fix|implementation)\b",
    rf"\b(?:can|could|may) i (?:please )?(?:{_TASK}|{_PR}|be assigned\b)",
    rf"\bi (?:want to|plan to|could|would|can) (?:{_TASK}|{_PR})",
    r"\bi(?:'m| am) interested in (?:working on|taking|implementing|fixing) (?:this|it)\b",
    rf"\bi(?:'m| am|'d be| would be) (?:happy|glad|willing) to (?:{_TASK}|{_PR}|"
    r"help (?:with|implement|add|write|fix)\b|collaborate\b|take on\b|implement\b|add tests\b)",
    r"\bi (?:can|could|would like to) help (?:with (?:this|the implementation)|implement|fix)\b",
    r"\bi(?:'ve| have| already have) (?:already )?(?:got )?(?:a|the|my) (?:working )?"
    r"(?:fix|patch|change|implementation|pr|pull request)"
    r"(?: ready| prepared| locally| on my branch| for this)\b",
    r"\bi(?:'ve| have)? (?:already )?(?:prepared|written|implemented) (?:a|the|my) (?:fix|patch|change)\b",
    r"\bi(?:'ve| have) (?:already )?(?:fixed|implemented) (?:this|it) (?:locally|in my fork|on my branch)\b",
    r"\bi(?:'ve| have| already have) (?:already )?(?:got )?a (?:working )?(?:fix|patch)(?=[.!?,;:]|$)",
    r"\bi(?:'ve| have)? (?:already )?(?:opened|submitted|sent|raised) (?:a|the|my) (?:pr|pull request|patch) for this\b",
    r"\bi (?:can|could|would like to) (?:add|write|implement) (?:the |some )?(?:regression |unit )?tests\b",
    # PR preparation
    r"\bi(?:'m| am) (?:drafting|preparing|writing|putting together) (?:a |the |my )?(?:draft )?(?:pr|pull request|patch)\b",
    r"\bi(?:'ll| will| plan to| intend to) (?:open|submit|send|raise) (?:a |the |my )?(?:draft )?(?:pr|pull request)\b",
)

MAINTAINER_HOLD_PATTERNS = _patterns(
    r"\b(?:let'?s|please|we should) wait\b",
    r"^(?:please )?wait(?:[.!,:]| for\b| until\b| before\b|$)",
    r"\bwait(?:ing)? (?:on|for) (?:a |the |your |my )?(?:review|approval|feedback|triage|maintainers?|response)\b",
    r"\bwait(?:ing)? for (?:a |the )?(?:decision|discussion|design|approval|triage|clarification)\b",
    r"\bhold (?:off|on)\b",
    r"\bneeds? (?:more )?(?:info|information|details|discussion|repro|design|clarification|triage)\b",
    r"\bwe(?:'re| are) (?:still )?discussing\b",
    r"\bnot ready\b",
    r"\bpending (?:decision|discussion|design|approval|triage)\b",
    r"\bplease hold\b",
    r"\b(?:don'?t|do not) (?:work on|start(?: work(?:ing)? on)?) (?:this|it)\b",
    r"\b(?:this|it) (?:is|has been) (?:assigned|reserved)\b",
    r"\b(?:(?:could|can|would) you (?:please )?|please )(?:clarify|specify|elaborate|"
    r"(?:provide|share|add) (?:a |the |more )?(?:minimal |small )?(?:repro(?:duction)?|details|info(?:rmation)?|steps to reproduce))\b",
    r"\b(?:how|what) (?:do you think we should|should we) (?:handle|implement|design|display|render)\b",
    r"\b(?:how should (?:it|this) be (?:rendered|handled|implemented|displayed)|"
    r"which (?:approach|design|form|option) (?:would be|should we|do you prefer))\b",
    r"\b(?:what (?:behavior|behaviour|result) (?:do|would) you expect|would you expect)\b",
    r"\b(?:fix|change|implementation) requires (?:us )?(?:to )?(?:design|clarification|discussion)\b",
)

# Only a whole, affirmative statement can clear a blocker. A substring in a
# question, a command naming someone else, or a conditional is insufficient.
_WITHDRAW = re.compile(
    r"(?:(?:sorry|unfortunately),? )?(?:"
    r"(?:(?:please|you can) )?unassign me(?: from this(?: issue)?)?|/unassign(?:-me| @?me)?|"
    r"i (?:withdraw|retract) (?:my |the )?(?:(?:earlier|previous|prior|old|original) )?(?:claim|offer|request)|"
    r"i(?:'m| am) (?:withdrawing|retracting) (?:my |the )?(?:(?:earlier|previous|prior|old|original) )?(?:claim|offer|request)|"
    r"i(?:'m| am) (?:no longer working on (?:this|it)|stepping (?:back|away)|dropping (?:this|it)|"
    r"withdrawing(?: from (?:this|it|the issue))?)|"
    r"i (?:have to|need to) step (?:back|away)|"
    r"i(?:'ve| have) stopped working on (?:this|it)|"
    r"i (?:can'?t|cannot|won't|will not|can no longer|won't be able to) (?:continue |keep )?"
    r"(?:work(?:ing)? on|take|finish) (?:this|it)(?: on)?(?: anymore| any more| any longer)?)[.!]?",
    re.I,
)
_RELEASE = re.compile(
    r"(?:(?:triage|clarification|discussion|design) (?:is )?(?:complete|resolved|settled|approved)|"
    r"(?:please |you can )?go ahead (?:with|and) (?:the )?(?:implementation|implement|work|start)(?: on this| this)?|"
    r"(?:you can|please) (?:go ahead|proceed)(?: with (?:the )?implementation)?|"
    r"(?:this is |it is |it's )?(?:now )?ready for (?:work|implementation|contributions))[.!]?",
    re.I,
)
_CONDITIONAL = re.compile(r"\b(?:if|unless|assuming|provided|pending|maybe|perhaps|until|once|temporarily|for now)\b", re.I)
_NEGATED = re.compile(
    r"\b(?:do not|don'?t|not|never|no longer|no need to|without|thanks for|thank you for)\s+(?:please\s+)?$",
    re.I,
)
_HISTORICAL = re.compile(
    r"\b(?:last\s+(?:year|month|week)|yesterday|previously|earlier|"
    r"back\s+in\s+\d{4}|in\s+the\s+past|formerly|used\s+to)\b",
    re.I,
)
# Past-tense work verbs. Combined with _HISTORICAL these identify references
# to earlier work that must not become current ownership claims.
_HISTORICAL_WORK = re.compile(
    r"\bi (?:worked on|was working on|had worked on|had been working on|"
    r"previously worked on|used to work on|tried to fix|attempted to fix|"
    r"fixed|implemented|submitted)\s+(?:this|it)\b",
    re.I,
)
_TEMPLATE = re.compile(r"^\s*(?:>|[-*+]\s*\[ \])")
_QUOTED = re.compile(r'`[^`\n]*`|"[^"\n]*"|“[^”\n]*”')


def prose(text: str) -> Iterator[str]:
    """Join soft wraps without joining across Markdown blocks or hidden text."""
    fence = ""
    paragraph = []
    for raw in re.sub(r"<!--.*?(?:-->|$)", " ", text, flags=re.S).splitlines():
        line = raw.strip()
        if fence:
            if line.startswith(fence):
                fence = ""
            continue
        if line.startswith(("```", "~~~")):
            fence = line[:3]
            line = ""
        elif _TEMPLATE.match(line) or raw.startswith(("    ", "\t")):
            line = ""
        # A soft-wrapped example or condition can qualify an /unassign command.
        # Splitting it off would turn that mention into an affirmative withdrawal.
        command = line.startswith("/") and not line.lower().startswith("/unassign")
        if paragraph and (not line or command or line.startswith(("#", "- ", "* ", "+ "))
                          or paragraph[-1].endswith((".", "?", "!")) or paragraph[-1].startswith("/")):
            yield " ".join(paragraph)
            paragraph.clear()
        line = _QUOTED.sub(" ", line).replace("’", "'")
        line = " ".join(re.sub(r"^[-*+]\s*\[[xX]\]\s*", "", line).split())
        if line:
            paragraph.append(line)
    if paragraph:
        yield " ".join(paragraph)


def _match(patterns: list[re.Pattern], sentence: str):
    for pattern in patterns:
        for match in pattern.finditer(sentence):
            if not _NEGATED.search(sentence[max(0, match.start() - 48):match.start()]):
                return match.group()
    return None


def statements(text: str, maintainer: bool) -> Iterator[tuple[str, str]]:
    """Yield a bounded explanation per signal, never the whole issue body."""
    for line in prose(text):
        line = line.replace("**", "").replace("__", "")
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            active = _match(ACTIVE_CLAIM_PATTERNS, sentence)
            claim = active or _match(INTENT_CLAIM_PATTERNS, sentence)
            conditional = _CONDITIONAL.search(sentence)
            historical = _HISTORICAL.search(sentence)
            if claim:
                if historical:
                    # Past-tense references to earlier work are not current claims.
                    yield "historical_claim", f"A contributor referenced earlier work: {claim}."
                elif conditional:
                    # Keep kind as ownership_claim so existing tests and
                    # downstream consumers continue to see a cautionary offer.
                    # The conditional nature is preserved in the reason text.
                    yield (
                        "ownership_claim",
                        "A contributor offered to help subject to approval or other conditions.",
                    )
                else:
                    committed = active and active.lower().startswith(
                        ("i'll", "i will", "i'm", "i am", "i've", "i have")
                    )
                    if maintainer and committed and not sentence.endswith("?"):
                        yield "maintainer_working", f"Maintainer reports work: {claim}."
                    elif "assign" in claim.lower():
                        yield "ownership_claim", "A contributor requested assignment."
                    elif re.search(r"\b(?:prepared|ready|locally|written)\b", claim, re.I):
                        yield "ownership_claim", "A contributor described a prepared change."
                    else:
                        yield "ownership_claim", "A contributor expressed interest or reported work in progress."
            elif _WITHDRAW.fullmatch(sentence):
                yield "claim_withdrawn", "The author withdrew an earlier claim."
            elif historical and _HISTORICAL_WORK.search(sentence):
                # Past-tense work statement combined with a historical marker.
                yield "historical_claim", "A contributor referenced past work, not a current claim."

            if maintainer:
                hold = _match(MAINTAINER_HOLD_PATTERNS, sentence)
                if hold:
                    if re.search(r"\b(?:how|what|which|clarify|specify|expect|design|repro|details)\b", hold, re.I):
                        reason = "A maintainer requested clarification or identified an unresolved design decision."
                    else:
                        reason = "A maintainer indicated a hold or a need for further discussion."
                    yield "maintainer_hold", reason
                elif _RELEASE.fullmatch(sentence):
                    yield "hold_released", "The maintainer lifted an earlier hold."
