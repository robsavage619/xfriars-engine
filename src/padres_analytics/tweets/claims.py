"""What each sentence asserts, checked against the structured facts it rests on.

``verify.digit_audit`` asks whether a number exists. This module asks whether the
sentence around it is true of the right subject, period, direction, scope and unit,
and whether the facts carry the evidence a cause, a change or a "no difference"
needs. Nothing here calls a model.

Every sentence ends in one of four states:

- ``supported``: a check bound it to the facts and no word was left unexplained.
- ``contradicted``: the facts say something else.
- ``unlicensed``: it asserts a kind of claim the facts carry no evidence for.
- ``unverified``: free prose nothing here can check. It is reported, never passed off
  as verified.

A dataset licenses the stronger kinds through ``facts["supports"]``, a list drawn from
:data:`LICENSES` and set by the detector or export that ran the test.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from padres_analytics.tweets.verify import _claims_in

SUPPORTED, CONTRADICTED = "supported", "contradicted"
UNLICENSED, UNVERIFIED = "unlicensed", "unverified"

#: Evidence a dataset can state it has. "no_difference" means an equivalence test
#: passed; a difference that merely failed to reach significance is "cannot_tell".
LICENSES = frozenset({"change", "cause", "no_difference", "cannot_tell", "skill", "forecast"})


@dataclass(frozen=True)
class Claim:
    """One sentence and what the facts say about it."""

    sentence: str
    status: str
    reason: str = ""


@dataclass
class _Entity:
    """A named row or player: the names it answers to and the numbers that are its own."""

    label: str
    values: set[float] = field(default_factory=set)
    kinds: set[str] = field(default_factory=set)  # "row" of the table, or a "name" key
    rank: int | None = None

    @cached_property
    def full(self) -> str:
        return _fold(re.sub(r"\s*\([^)]*\)", "", self.label)).strip()

    def same_as(self, other: _Entity) -> bool:
        """The player's table row and his name key are one entity; two rows never are."""
        return self.full in other.full or other.full in self.full

    @cached_property
    def aliases(self) -> set[str]:
        full = self.full
        words = [
            w for w in re.findall(r"[a-z'.-]+", full) if w.strip(".") not in {"jr", "sr", "ii"}
        ]
        out = {full}
        # "after June 24" must not answer to "24", which its neighbor shares.
        if len(words) > 1 and full.endswith((words[-1], "jr.", "sr.", "ii")):
            out.add(words[-1])
        return {a for a in out if len(a) > 2 or a.isdigit()}


def _fold(text: str) -> str:
    text = text.replace("\u2019", "'").replace("\u2212", "-")
    return "".join(
        c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)
    ).lower()


_NUM = re.compile(r"(?<![\w.])[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?=(?:st|nd|rd|th|[xmk])?\b|\W|$)")
_ISO = re.compile(r"\d{4}-\d\d-\d\d")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_SENTENCE = re.compile(r"(?<=[.!?])[\"')]*\s+|\n+")
_ABBREV = re.compile(r"\b(Jr|Sr|St|vs|No|[A-Z])\.(?=\s)")
_NAME = re.compile(
    r"\b(?:[A-Z]\.\s?)+[A-Z][\w'-]+|\b[A-Z][\w'-]+(?:\s(?:[A-Z][\w'-]+|de|del|la|van|von))*"
    r"\s[A-Z][\w'-]+(?:\sJr\.?)?"
)
_WORDS = {
    word: n
    for n, word in enumerate(
        re.findall(r"\w+", "two three four five six seven eight nine ten eleven twelve"), start=2
    )
}

# What a sentence would need evidence for. Matched on folded text.
_CAUSE = re.compile(
    r"\b(?:because|thanks to|due to|credit(?:s|ed)? (?:to|goes|for)|owe[sd]? (?:it|this|that) to|"
    r"caused?|causing|led to|leads to|driven by|drove|is why|that's why|the reason|"
    r"(?:is|are) the (?:proof|difference)|result of|sparked|unlocked|transformed|"
    r"changed everything|turned (?:him|them|it|things|this \w+) (?:around|into)|"
    r"made (?:him|them) (?:a |into |better|worse)|paid off|is working|worked wonders|"
    r"(?:since|under|after) (?:the |a |his |their )?(?:new |\w+ )?"
    r"(?:coach|manager|hitting staff|staff|swing|stance|grip|pitch mix|approach|mechanics)\w*)\b"
)
_AGENT = re.compile(
    r"\b(?:coach(?:es|ing)?|hitting staff|manager|front office|mechanics|stance|chemistry|"
    r"clubhouse|leadership|confidence|motivat\w+|swing change|rebuilt|retooled|overhaul\w*)\b"
)
_CHANGED = re.compile(
    r"\b(?:fixed|fixing|figured (?:it|something) out|flipped (?:a |the )?switch|turned (?:a |the )?"
    r"corner|turned (?:it|things) around|turnaround|breakout|broke out|broken out|"
    r"(?:has|have|had) (?:fallen|risen|dropped|jumped|climbed|slipped|improved|declined|"
    r"cooled|heated|changed|become|gotten|collapsed|surged|(?:lost|found)(?! \d))|"
    r"fell out|fallen out|dropped out|no longer|not the (?:same )?\w+ he was|"
    r"(?:is|are|getting) (?:better|worse) (?:than|now)|a different (?:hitter|pitcher|team|club)|"
    r"(?:twice|double|triple|half) the \w+ he was|adjusted to)\b"
)
_SKILL = re.compile(
    r"\b(?:(?:scouts?|develops?|evaluates?|drafts?|coach(?:es)?) better|better (?:scout\w*|"
    r"develop\w*|evaluat\w*)|get better here|skill, not|(?:it's |is |are )?not (?:just )?luck|"
    r"(?:is|are|it's) for real|the real deal|knows? how to win|(?:out)?smart\w* the league)\b"
)
_FORECAST = re.compile(
    r"\b(?:will|going to|gonna|bound to|due for|set to|about to|on pace|on track|"
    r"destined|by season's end|guaranteed? to|sure to|is coming|under way|underway)\b"
)
_SAME = re.compile(
    r"\b(?:(?:about|just|roughly|nearly|essentially|exactly) as (?:often|much|many|good|well|bad)|"
    r"no (?:different|difference|change|effect|impact)|unchanged|identical|"
    r"didn't (?:change|move|budge|matter)|did not (?:change|move|matter)|"
    r"(?:is|are|was|were|stayed|remained|looks?|held|the) (?:\w+ )?(?:the )?(?:same|steady|flat)|"
    r"same (?:swings?|hitters?|pitchers?|team|approach|rate|results?))\b"
)
_SAME_FRAME = re.compile(
    r"\bsame (?:window|season|stretch|span|games?|period|years?|date|night|day|time|number|total)\b"
)
_CANNOT_TELL = re.compile(
    r"\b(?:no sign|no evidence|can't (?:tell|say|separate|call)|cannot (?:tell|say|separate)|"
    r"too (?:few|small|close|early) (?:\w+ )?to|not settled|within chance|inconclusive|"
    r"could be (?:chance|noise|luck)|doesn't prove|does not prove)\b"
)

# Wider than one season. Each needs the window or the population to reach that far.
_EVER = re.compile(
    r"\b(?:ever|never|nobody (?:has|else)|no one (?:has|else)|no (?:other )?(?:padre|player|hitter|"
    r"pitcher|team|club)s? (?:has|have|had)|all-?\s?time|of all time|in history|in \w+ history|"
    r"history|historic(?:ally)?|(?:the |a |franchise |club |league |mlb )record(?! of)|"
    r"unprecedented|first (?:padre|player|hitter|pitcher|team|club|time)|in a generation|"
    r"greatest|best we've seen)\b"
)
_LEAGUE_EVER = re.compile(
    r"\b(?:(?:baseball|mlb|major[- ]league|league|the sport's|the game's) history|"
    r"(?:mlb|major[- ]league|league) record|in the history of (?:baseball|the game|the sport)|"
    r"(?:any|every|no) (?:player|hitter|pitcher|team) (?:ever|in history))\b"
)
_LEAGUE = re.compile(
    r"\b(?:in (?:all of )?(?:mlb|baseball|the majors|the major leagues|the league|the sport)|"
    r"mlb-?(?:wide|leading|best)|league-?(?:wide|leading|best)|leads (?:mlb|baseball|the (?:majors|"
    r"league))|most hitters in|than any(?:one| hitter| pitcher| team) in)\b"
)
_SINCE = re.compile(r"\b(?:since|back to|dating to|from) (?:the )?((?:18|19|20)\d\d)\b")

_UP = (
    r"up|rose|risen|climbed|gained|jumped|increased|more|higher|better|improved|above|ahead|"
    r"over|grew|surged|added|wider|faster|longer"
)
_DOWN = (
    r"down|fell|fallen|dropped|declined|lost|decreased|less|fewer|lower|worse|below|behind|"
    r"under|shrank|cooled|back|short|red|deficit|slower|trail(?:s|ed|ing)?|minus|negative|cost|"
    r"off|narrower|shorter"
)
_LEADS = re.compile(
    r"\b(?:leads|leader|led|tops|owns|holds|first|no\. ?1|#1|the (?:most|best|highest)|ranks first|"
    r"best (?:mark|total|figure)|king|record[- ]holder)\b"
)
_SECOND = re.compile(r"\b(?:second|runner-?up|next (?:is|at|up)|is next|sits second)\b")
_SIGNED_KEY = re.compile(r"delta|change|diff|gap|net|swing|gain|margin|minus|back|shift")
_COUNT_KEY = re.compile(r"total|population|size|count|(?:^|_| )n(?:$|_| )|_n\b|teams|hitters|games")

# Words that add no assertion of their own. Anything outside this list and the facts'
# own vocabulary leaves the sentence unverified.
_NEUTRAL = frozenset(
    re.findall(
        r"[a-z]+",
        """
        a an and or but nor so as at by for from in into of off on out over per to up with
        within about above after again against ahead all almost already also among another
        any are around away back be been before behind being below between both came comes
        counting counts did do does done each either else even every few finished first gets
        go goes got had has have he held her here him his hit how i if is it its itself just
        last later least left less like made make makes many may me more most much my near
        nearly next no not now number numbers once one only other our own part past plus
        puts ranked ranks rank same season seasons second she since sit sits some still
        stands stood such take than that the their them then there these they this those
        three through time today total two under until us was we went were what when where
        which while who whole whose why without year years yet you your baseball ball club
        clubs game games hitter hitters league leaders leader leads led mlb padre padres
        pitcher pitchers plate player players points point san diego team teams percent mark
        career franchise history record records counted fans remember anyone starts start
        innings
        """,
    )
)


_ORDINAL_WORDS = ("third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
_PLACE_WORD = re.compile(
    rf"\b({'|'.join(_ORDINAL_WORDS)})(?=[,.]|$| (?:with|in|on|all-time|among|behind)\b)"
)


def _digits_for_places(sentence: str) -> str:
    """Write "third in" as "3rd in", so a spelled place meets the same checks as a digit."""
    return _PLACE_WORD.sub(
        lambda m: f"{(n := _ORDINAL_WORDS.index(m.group(1)) + 3)}{'rd' if n == 3 else 'th'}",
        sentence,
    )


_TENS = {
    w: 10 * n
    for n, w in enumerate(
        ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"], start=2
    )
}
_TEENS = {
    w: n
    for n, w in enumerate(
        ["thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"],
        start=13,
    )
}
_UNITS = {"one": 1, **_WORDS}
_BELOW_100 = (
    rf"(?:(?:{'|'.join(_TENS)})(?:[\s-](?:one|two|three|four|five|six|seven|eight|nine))?"
    rf"|{'|'.join(_TEENS)}|{'|'.join(_UNITS)})"
)
#: Counts spelled out above twelve. "twenties" and "twenty-something" are not counts.
_SPELLED = re.compile(
    rf"\b(?:(?:(?:{'|'.join(_UNITS)}|a)\s)?hundred(?:\s(?:and\s)?{_BELOW_100})?"
    rf"|(?:{'|'.join(_TENS)})(?:[\s-](?:one|two|three|four|five|six|seven|eight|nine))?"
    rf"|{'|'.join(_TEENS)})\b(?!-)",
    re.IGNORECASE,
)


def _digits_for_counts(sentence: str) -> str:
    """Write "forty-two homers" as "42 homers", so a spelled count meets the same checks."""

    def value(m: re.Match[str]) -> str:
        words = re.split(r"[\s-]+", m.group(0).lower())
        total = 0
        for w in words:
            if w == "hundred":
                total = 100 * (total or 1)
            elif w not in {"a", "and"}:
                total += _TENS.get(w) or _TEENS.get(w) or _UNITS[w]
        return str(total)

    return _SPELLED.sub(value, sentence)


def _values_in(text: str) -> list[float]:
    return [float(m.group(0)) for m in _NUM.finditer(_THOUSANDS.sub("", text))]


def _scalars(facts: dict[str, Any]) -> dict[str, Any]:
    inner = facts.get("facts")
    return inner if isinstance(inner, dict) else facts


def _prose(node: Any, key: str = "") -> list[str]:
    """Every string the engine wrote, in reading order."""
    if isinstance(node, dict):
        return [s for k, v in node.items() if k != "supports" for s in _prose(v, k)]
    if isinstance(node, list):
        return [s for v in node for s in _prose(v, key)]
    return [node] if isinstance(node, str) else []


def _keyed(node: Any, path: str = "") -> list[tuple[str, float]]:
    """Every stored number with the key path (or column) that names it."""
    out: list[tuple[str, float]] = []
    if isinstance(node, dict):
        cols = node.get("columns")
        for k, v in node.items():
            if k == "rows" and isinstance(cols, list) and isinstance(v, list):
                names = [
                    f"{c.get('key', '')} {c.get('label', '')}" if isinstance(c, dict) else str(c)
                    for c in cols
                ]
                for row in v:
                    cells = row if isinstance(row, list) else [row]
                    for name, cell in zip(names, cells, strict=False):
                        out += _keyed(cell, f"{path} {name}".lower())
            elif k not in {"row_index", "_no_rank", "_show_all"}:
                out += _keyed(v, f"{path} {k}".lower())
    elif isinstance(node, list):
        for v in node:
            out += _keyed(v, path)
    elif (isinstance(node, int | float) and not isinstance(node, bool)) or (
        isinstance(node, str) and re.fullmatch(r"[+-]?\d*\.?\d+", node.strip())
    ):
        out.append((path, float(node)))
    return out


def _entities(facts: dict[str, Any]) -> list[_Entity]:
    """Named rows, and players named by ``<prefix>_name`` keys with their own scalars."""
    found: dict[str, _Entity] = {}

    def entity(label: str, kind: str) -> _Entity:
        e = found.setdefault(_fold(label), _Entity(label))
        e.kinds.add(kind)
        return e

    scalars = _scalars(facts)
    ranked = not (scalars.get("_no_rank") or scalars.get("row_ranks"))
    rows = facts.get("rows")
    if isinstance(rows, list) and len(rows) > 1:
        cells = [r for r in rows if isinstance(r, list) and r and isinstance(r[0], str)]
        firsts = [r[1] for r in cells if len(r) > 1 and isinstance(r[1], int | float)]
        ranked = ranked and len(firsts) == len(rows) and firsts == sorted(firsts, reverse=True)
        for i, row in enumerate(cells):
            e = entity(row[0], "row")
            for cell in row[1:]:
                held = _values_in(str(cell)) if cell is not None else []
                e.values.update(held, (round(v * 100, 1) for v in held if 0 < v < 1))
            if ranked and firsts.count(firsts[i]) == 1:
                e.rank = i + 1
    names = {
        k: str(v)
        for k, v in scalars.items()
        if isinstance(v, str) and re.fullmatch(r"(?:\w+_)?(?:name|player|gm|leader)", k)
    }
    for key, name in names.items():
        stem = re.sub(r"_?(?:name|player|gm|leader)$", "", key)
        e = entity(name, "name")
        for k, v in scalars.items():
            if isinstance(v, bool) or not isinstance(v, int | float | str) or k in names:
                continue
            owner = max(
                (s for s in _stems(names) if s and k.startswith(f"{s}_")), key=len, default=""
            )
            if owner == stem or (not owner and key in {"player_name", "leader", "lead_player"}):
                nums = _values_in(str(v)) if not _ISO.search(str(v)) else []
                e.values.update(nums)
                if "rank" in k and "target" not in k and len(nums) == 1:
                    e.rank = int(nums[0])
    return list(found.values())


def _stems(names: dict[str, str]) -> set[str]:
    return {re.sub(r"_?(?:name|player|gm|leader)$", "", k) for k in names}


def _mentions(sentence: str, entities: list[_Entity]) -> list[tuple[int, _Entity]]:
    low, out = _fold(sentence), []
    for e in entities:
        # "zone" names neither "in the zone" nor "out of the zone".
        spots = [
            m.start()
            for a in e.aliases
            if a in low
            and (a == e.full or not any(a in o.aliases and not e.same_as(o) for o in entities))
            for m in re.finditer(rf"(?<!\w){re.escape(a)}(?!\w)", low)
        ]
        out += [(p, e) for p in set(spots)]
    return sorted(out, key=lambda t: t[0])


def _strangers(sentence: str, known: str) -> list[tuple[int, str]]:
    """People-shaped names the facts never mention."""
    out = []
    for m in _NAME.finditer(sentence):
        name = re.sub(r"^(?:The|A|And|But|Only|Since|With|After|Is|Was|When|For)\s", "", m.group(0))
        last = _fold(name).replace(" jr.", "").replace(" jr", "").split()[-1]
        place = re.search(r"\b(?:Park|Field|Stadium|League|Series|West|East|Central|Diego)\b", name)
        if " " in name and not place and not re.search(rf"(?<!\w){re.escape(last)}(?!\w)", known):
            out.append((m.start(), name))
    return out


def _scope_of(facts: dict[str, Any]) -> tuple[int | None, bool, bool]:
    """(first season covered, reaches the franchise's or league's start, covers MLB)."""
    scalars = _scalars(facts)
    scope = str(facts.get("claim_scope") or "").lower()
    text = " ".join(
        str(facts.get(k) or "") for k in ("population_label", "framing", "headline", "subtitle")
    )
    years = [int(y) for y in re.findall(r"(?:18|19|20)\d\d", scope)]
    window = re.match(r"\s*((?:18|19|20)\d\d)\s*[-\u2013]", str(facts.get("coverage") or ""))
    start = min(years) if years else int(window.group(1)) if window else None
    # A single-season dataset stays single-season however far its source reaches.
    seasons = {
        int(v)
        for k, v in scalars.items()
        if re.search(r"(?:^|_)(?:season|year)$", k) and isinstance(v, int) and v > 1870
    }
    if len(seasons) == 1 and not re.search(r"since|all-time|career|ever|franchise", text.lower()):
        start = max(start or 0, next(iter(seasons)))
    if re.search(r"last \d+ days", scope):
        start = 9999
    full = start is not None and start <= 1969
    label = str(facts.get("population_label") or "")
    league = bool(re.search(r"\bMLB\b|\bNL\b|\bAL\b|major", f"{label} {text}")) and not re.search(
        r"not the full league|padres (?:franchise|farm|july)", label.lower()
    )
    return start, full, league


def _unit(text: str, end: int) -> str | None:
    m = re.match(r"\s?(%|percent\b)|[\s-](?:percentage[\s-])?(points?)\b", text[end:])
    return None if not m else "%" if m.group(1) else "point"


_STOP = frozenset(
    re.findall(
        r"[a-z]+",
        """
        a an and or but nor so as at by for from in into of off on out over per to up with
        is are was were be been the this that his her its their he she it they since through
        until under back behind ahead shy after before while when than then more less fewer
        straight
        """,
    )
)
_ORDINAL = re.compile(r"(?:st|nd|rd|th)\b")
# "47 back" and "the 30 days before" measure between rows, so no single row owns them.
_RELATIVE = re.compile(
    r"[\s-]*(?:\w+[\s-])?(?:days?|weeks?|months?|years?|back|behind|ahead|shy|clear|away|cushion|lead|margin|gap)\b"
)
_MONTH_BEFORE = re.compile(
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? $", re.IGNORECASE
)


def _near_words(text: str, start: int, end: int) -> list[str]:
    """The word after a number and the word before it, each naming what it counts."""
    after = re.match(r"[\s-]+([a-z]+)", text[end:].lower())
    before = re.search(r"([a-z]+)[\s+#-]*$", text[:start].lower())
    words = [m.group(1).rstrip("s") for m in (after,) if m and m.group(1) not in _STOP]
    if not words and before and before.group(1) not in _STOP:
        words = [f"<{before.group(1)}"]
    return words


def _reals(sentence: str) -> list[re.Match[str]]:
    dated = [m.span() for m in _ISO.finditer(sentence)]
    return [m for m in _NUM.finditer(sentence) if not any(a <= m.start() < b for a, b in dated)]


def _binding(
    sentence: str, facts: dict[str, Any], carried: _Entity | None
) -> tuple[str | None, bool]:
    """Whether the sentence's numbers belong to who, what and which unit it says they do.

    Returns:
        (the contradiction if any, whether at least one number or name was bound).
    """
    entities = _entities(facts)
    prose = _THOUSANDS.sub("", " \n ".join(_prose(facts)))
    known = _fold(prose)
    keyed = _keyed(facts)
    neutral = {
        abs(v) for k, v in _keyed({k: v for k, v in _scalars(facts).items() if k != "rows"})
    } - {abs(v) for e in entities for v in e.values}
    mentions = _mentions(sentence, entities)
    strangers = _strangers(sentence, known)
    bound = bool(mentions)
    units: dict[float, set[str]] = {}
    counted: dict[str, set[float]] = {}
    ordinals: set[float] = set()
    phrased: set[tuple[float, str, str]] = set()
    tabled = {abs(v) for e in entities for v in e.values}
    for text in _prose(facts):
        text = _THOUSANDS.sub("", text)
        said = _mentions(text, entities)
        for m in _reals(text):
            size = abs(float(m.group(0)))
            phrased.add((size, *_beside(text, m)))
            if size not in tabled:  # the engine's own sentence binds what no row does
                for e in _owners_near(text, m, said):
                    e.values.add(size)
            if u := _unit(text, m.end()):
                units.setdefault(size, set()).add(u)
            if _ORDINAL.match(text, m.end()):
                ordinals.add(size)
            else:
                for w in _near_words(text, m.start(), m.end()):
                    counted.setdefault(w, set()).add(size)

    for m in _reals(sentence):
        value = float(m.group(0))
        size = abs(value)
        if _MONTH_BEFORE.search(sentence[: m.start()]):
            continue
        ordinal = _ORDINAL.match(sentence, m.end())
        if ordinal and (ordinals or any(e.rank for e in entities)):
            ranks = ordinals | {abs(v) for k, v in keyed if re.search(r"rank|percentile|nth", k)}
            near_rank = _owners_near(sentence, m, mentions)
            who = near_rank[0] if len(near_rank) == 1 else None
            if size not in ranks | {float(e.rank) for e in entities if e.rank}:
                return f"no fact ranks anything {m.group(0)}{ordinal.group(0)}", bound
            place = re.match(
                r"(?:st|nd|rd|th)(?:\)|,|\.|$| all-time| in | on )", sentence[m.end() :]
            )
            aim = re.search(r"\b(?:for|would be|to|reach|the)\s(?:the )?$", sentence[: m.start()])
            if (
                who
                and who.rank
                and who.rank != size
                and place
                and not aim
                and "percentile" not in sentence
            ):
                return f"{who.label} ranks {who.rank} in the facts, not {m.group(0)}", bound
        year = 1870 < size < 2100 and value == size
        owners = [e for e in entities if size in {abs(v) for v in e.values}]
        left, right = _beside(sentence, m)
        as_written = bool(left or right) and any(
            n == size and left in {"", a} and right in {"", b} for n, a, b in phrased
        )
        near = _owners_near(sentence, m, mentions) or ([carried] if carried else [])
        last = max((p for p, _ in mentions if p < m.start()), default=-1)
        stranger = [n for p, n in strangers if last < p < m.start()]
        if owners and size not in neutral and not year and not ordinal:
            # A player's name owns every number on his card, so rows answer to rows when both do.
            here, theirs = ([e for e in g if "row" in e.kinds] for g in (near, owners))
            sides = (here, theirs) if here and theirs else (near, owners)
            apart = not any(e.same_as(o) for e in sides[0] for o in sides[1])
            loose = _RELATIVE.match(sentence, m.end()) or re.search(
                r"\b(?:year|season|month) before\b|\bthe other\b", sentence.lower()
            )
            # "down from 29.1%" quotes the other side of the comparison on purpose.
            loose = loose or re.search(
                r"\b(?:from|than|against|vs\.?|versus|compared (?:to|with)) [$]?$",
                sentence[: m.start()].lower(),
            )
            # "56.1% in the zone and 31.4% outside it" names the other row by pointing at it.
            loose = loose or re.match(
                r"%? (?:outside|off|out of|away from) (?:it|there)\b|%? (?:elsewhere|otherwise)\b",
                sentence[m.end() :].lower(),
            )
            if stranger:
                return f"{m.group(0)} belongs to {owners[0].label}, not {stranger[-1]}", bound
            # A metric row and the player it describes are not rivals for a number.
            rivals = {k for e in near for k in e.kinds} & {k for e in owners for k in e.kinds}
            if near and apart and rivals and not loose and not as_written:
                return (
                    f"{m.group(0)} belongs to {sides[1][0].label}, not {sides[0][0].label}",
                    bound,
                )
        bound = bound or bool(owners) or size in neutral

        unit, held = _unit(sentence, m.end()), units.get(size, set())
        if unit and held and unit not in held:
            named = [k for k, v in keyed if abs(v) == size]
            if not (unit == "%" and any(re.search(r"pct|percent|rate|share|%", k) for k in named)):
                return f"{m.group(0)} is stated in {unit}s; the facts give {'/'.join(held)}s", bound

        for word in [] if ordinal or year or unit else _near_words(sentence, m.start(), m.end()):
            if word in counted and size not in counted[word]:
                bare = word.lstrip("<")
                claims = _claims_in(bare)
                named = {abs(v) for k, v in keyed if bare in k or claims & _claims_in(k)}
                if size not in named:
                    return f"no fact holds {m.group(0)} with '{bare}'", bound

        signs = {v > 0 for k, v in keyed if v and _same_size(v, size) and _SIGNED_KEY.search(k)}
        if len(signs) == 1:
            clause = re.split(r"[;:]|, (?:and|but|while)\b", _fold(sentence))
            here = next((c for c in clause if m.group(0).lstrip("+-") in c), _fold(sentence))
            up = (value > 0 and m.group(0).startswith("+")) or bool(
                re.search(rf"\b(?:{_UP})\b", here)
            )
            down = value < 0 or bool(re.search(rf"\b(?:{_DOWN})\b", here))
            positive = signs == {True}
            if not positive and up and not down:
                return f"{m.group(0)} is a loss in the facts, stated as a gain", bound
            if (
                not positive
                and not down
                and "net" in " ".join(k for k, v in keyed if abs(v) == size)
            ):
                return f"{m.group(0)} is negative in the facts, stated without its sign", bound
            if positive and value < 0:
                return f"{m.group(0)} is positive in the facts", bound
    wrong = _order(sentence, mentions, strangers, entities, carried) or _versus(sentence, mentions)
    return wrong or _pair(sentence, facts), bound


# Circumstances a number is measured under. A number kept for one side of a pair says nothing
# about the other, and nothing about the two together.
_SIDES: tuple[tuple[str, str, str], ...] = (
    (
        "place",
        r"at home\b|\bhome (?:games?|park|dates?|crowd|split)\b|\b(?:at|in) petco\b"
        r"|\bhome_(?!runs?)",
        r"on the road\b|\broad\b|\baway (?:games?|from (?:home|petco|san diego))\b|\baway_",
    ),
    (
        "zone",
        r"\b(?:in|inside|within) the (?:strike )?zone\b|\bin-zone\b",
        r"\b(?:out of|outside(?: of)?|off) the (?:strike )?(?:zone|plate)\b|\bout-of-zone\b",
    ),
    (
        "hand",
        r"\b(?:left-?hand\w*|lefty|lefties|southpaws?|lhp|vs_l)\b",
        r"\b(?:right-?hand\w*|righty|righties|rhp|vs_r)\b",
    ),
    ("half", r"\bfirst[- ]half\b", r"\bsecond[- ]half\b"),
    ("light", r"\bday games?\b|\bin the daytime\b", r"\bnight games?\b|\bunder the lights\b"),
    ("result", r"\bin (?:\w+ )?wins\b", r"\bin (?:\w+ )?losses\b"),
)
_OTHER_SIDE = re.compile(
    r"\b(?:away from|outside|out of|off) (?:it|there)\b|\b(?:elsewhere|otherwise)\b"
)


_MONTH_BEFORE = re.compile(
    r"\b(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.? $", re.IGNORECASE
)
_ACROSS_AFTER = re.compile(
    r"%?[\s-]*(?:percentage[\s-])?points?\b(?: \w+){0,2} (?:gap|difference|split|edge)\b"
    r"|%? of (?:all |the )?(?:\d+ )?(?:\w+ ){0,3}(?:hitters|batters|pitchers|players)\b",
    re.IGNORECASE,
)
_ACROSS_KEY = re.compile(r"(?:^|[ _])(?:gap|diff|difference|delta|percentile)(?:$|[ _])")


def _has_no_side(text: str, m: re.Match[str]) -> bool:
    """A day of the month, a gap between two sides, or a share of players has no side."""
    return bool(_MONTH_BEFORE.search(text[: m.start()]) or _ACROSS_AFTER.match(text, m.end()))


def _side_marks(text: str) -> list[tuple[int, int, str, int]]:
    """Every circumstance a text names, as (start, end, pair, which side)."""
    low = _fold(text)
    marks = [
        (m.start(), m.end(), pair, side)
        for pair, *patterns in _SIDES
        for side, pattern in enumerate(patterns)
        for m in re.finditer(pattern, low)
    ]
    for m in _OTHER_SIDE.finditer(low):  # "56.1% in the zone and 31.4% out of it"
        if before := [k for k in marks if k[0] < m.start()]:
            _, _, pair, side = max(before)
            marks.append((m.start(), m.end(), pair, 1 - side))
    return sorted(marks)


def _sides_at(text: str, m: re.Match[str]) -> dict[str, list[int]]:
    """The side of each pair a number is said under, nearest first.

    A mark across another number belongs to that number. Without one beside it, the number
    takes the last mark before it, as in "On the road, he swings 31.4% of the time".
    """
    reals = _reals(text)
    lo = max((r.end() for r in reals if r.end() <= m.start()), default=0)
    hi = min((r.start() for r in reals if r.start() >= m.end()), default=len(text))
    marks = _side_marks(text)
    out: dict[str, list[int]] = {}
    for pair in {k[2] for k in marks}:
        mine = [k for k in marks if k[2] == pair]
        near = sorted(
            (min(abs(m.start() - e), abs(a - m.end())), s)
            for a, e, _, s in mine
            if e <= hi and a >= lo
        )
        last = [s for a, _, _, s in mine if a < m.start()][-1:]
        if found := [s for _, s in near] or last:
            out[pair] = list(dict.fromkeys(found))
    return out


def _stored_sides(facts: dict[str, Any]) -> dict[float, list[dict[str, set[int]]]]:
    """For each number in the facts, the circumstances at every place it is stored."""
    held: dict[float, list[dict[str, set[int]]]] = {}

    def keep(size: float, sides: dict[str, set[int]]) -> None:
        for v in {size, round(size * 100, 1) if size < 1 else size}:
            held.setdefault(v, []).append(sides)

    def named(text: str) -> dict[str, set[int]]:
        out: dict[str, set[int]] = {}
        for _, _, pair, side in _side_marks(text):
            out.setdefault(pair, set()).add(side)
        return out

    # A card about one side says so once, in its title or subtitle.
    whole = {
        pair: sides
        for pair, sides in named(
            " ".join(str(facts.get(k) or "") for k in ("title", "subtitle", "population_label"))
        ).items()
        if len(sides) == 1
    }
    rows = facts.get("rows")
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, list) and row and isinstance(row[0], str):
            own = whole | named(row[0])
            names = [
                f"{c.get('key', '')} {c.get('label', '')}" if isinstance(c, dict) else str(c)
                for c in facts.get("columns") or []
            ]
            for i, cell in enumerate(row[1:], start=1):
                for _, v in _keyed(cell):
                    keep(abs(v), own | named(names[i] if i < len(names) else ""))
    for path, v in _keyed({k: v for k, v in facts.items() if k not in {"rows", "columns"}}):
        across = _ACROSS_KEY.search(path)
        keep(abs(v), {} if across else whole | named(path.replace(" ", " | ")))
    for text in _prose({k: v for k, v in facts.items() if k not in {"rows", "columns"}}):
        plain = _THOUSANDS.sub("", text)
        for m in _reals(plain):
            sides = {p: {s[0]} for p, s in _sides_at(plain, m).items()}
            across = _has_no_side(plain, m)
            keep(abs(float(m.group(0))), {} if across else whole | sides)
    return held


def _circumstance(sentence: str, facts: dict[str, Any], before: str) -> tuple[str, str] | None:
    """Whether each number is stated for the side of a split it was measured on.

    Args:
        sentence: The sentence judged.
        facts: The facts behind it.
        before: What the caption said earlier, which may have set the scene.
    """
    held = _stored_sides(facts)
    words = {pair: patterns for pair, *patterns in _SIDES}
    doubt: tuple[str, str] | None = None

    def said_as(pair: str, side: int) -> str:
        text = " ".join(_prose(facts)) + " " + sentence
        m = re.search(words[pair][side], _fold(text))
        return f"'{m.group(0).strip('_')}'" if m else f"the other side of its {pair} split"

    for m in _reals(sentence):
        size = abs(float(m.group(0)))
        if (
            size not in held
            or _has_no_side(sentence, m)
            or _ORDINAL.match(sentence, m.end())
            or 1870 < size < 2100
        ):
            continue
        stated, places = _sides_at(sentence, m), held[size]
        for pair in stated.keys() | {p for place in places for p in place}:
            kept = [place[pair] for place in places if pair in place]
            own = set().union(*kept) if kept else set()
            said = stated.get(pair, [])
            if said and own and said[0] not in own:
                if any(s in own for s in said[1:]):
                    doubt = doubt or (UNVERIFIED, f"{m.group(0)} sits between two sides of a split")
                    continue
                theirs, mine = said_as(pair, next(iter(own))), said_as(pair, said[0])
                return CONTRADICTED, f"{m.group(0)} is kept for {theirs}, not {mine}"
            if said and not own:
                where = said_as(pair, said[0])
                doubt = doubt or (UNVERIFIED, f"the facts don't say {m.group(0)} is {where}")
            # Every place that holds it is one side, so quoting it bare widens the claim.
            if not said and len(own) == 1 and len(kept) == len(places):
                scene = {s for _, _, p, s in _side_marks(before)[-1:] if p == pair}
                if scene != own:
                    where = said_as(pair, next(iter(own)))
                    doubt = doubt or (UNVERIFIED, f"{m.group(0)} is kept only for {where}")
    return doubt


def _invented_count(sentence: str, facts: dict[str, Any]) -> str | None:
    """A spelled count no fact holds. The digit audit reads only digits, so it is caught here."""
    known = {abs(v) for _, v in _keyed(facts)} | {
        abs(v) for v in _values_in(_THOUSANDS.sub("", " ".join(_prose(facts))))
    }
    for m in _SPELLED.finditer(sentence):
        if float(_digits_for_counts(m.group(0))) not in known:
            return f"no fact holds '{m.group(0)}'"
    return None


_IS_COUNT = re.compile(
    r"(?:^|[ _])(?:hr|home runs?|hits|rbi|sb|wins|losses|games?|pitches|strikeouts|walks|n|"
    r"total|career_total|pa|ab|runs|size|count)(?:$|[ _])"
)


def _count_as_percent(sentence: str, facts: dict[str, Any]) -> str | None:
    """A count written with a percent sign: "up 38%" when 38 is a number of homers."""
    share = re.compile(r"pct|percent|rate|share|%|ratio|avg|average")
    for m in _reals(sentence):
        if _unit(sentence, m.end()) != "%":
            continue
        size = abs(float(m.group(0)))
        named = [k for k, v in _keyed(facts) if _same_size(v, size)]
        written = any(
            float(r.group(0)) == size and _unit(t, r.end()) == "%"
            for t in _prose(facts)
            for r in _reals(t)
        )
        counts = all(_IS_COUNT.search(k) and not share.search(k) for k in named)
        if named and not written and counts:
            return f"{m.group(0)} is a count in the facts, not a percent"
    return None


def _top(sentence: str, facts: dict[str, Any], mentions: list[tuple[int, _Entity]]) -> str | None:
    """Hold "top 9" to a rank: a place is not any 9 on the card."""
    prose = _fold(" ".join(_prose(facts)))
    for m in re.finditer(r"\btop[\s-](\d+)\b(?!\s?%| percent)", _fold(sentence)):
        if re.search(rf"\btop[\s-]{m.group(1)}\b", prose):
            continue
        place = int(m.group(1))
        near = [e for p, e in mentions if p < m.start()][-1:] or [e for _, e in mentions[:1]]
        ranks = [e.rank for e in near if e.rank]
        if not ranks:
            return f"no fact ranks anyone for '{m.group(0)}'"
        if ranks[0] > place:
            return f"{near[0].label} ranks {ranks[0]} in the facts, outside the {m.group(0)}"
    return None


def _same_size(stored: float, stated: float) -> bool:
    """Equal in size, or a stored share stated in percentage points."""
    size = abs(stored)
    return size == stated or (size < 1 and round(size * 100, 1) == stated)


def _beside(text: str, m: re.Match[str]) -> tuple[str, str]:
    """The words touching a number inside its own clause."""
    before = re.search(r"([a-z]+)[\s+#$]*$", _fold(text[: m.start()]))
    after = re.match(r"(?:st|nd|rd|th)?%?[\s-]+([a-z]+)", _fold(text[m.end() :]))
    return before.group(1) if before else "", after.group(1) if after else ""


def _owners_near(text: str, m: re.Match[str], mentions: list[tuple[int, _Entity]]) -> list[_Entity]:
    """Whom a sentence gives a number to: names in its own clause, else the last one before it."""
    breaks = [
        b.end() for b in re.finditer(r"[,;:()]\s|\s[\u2014\u2013]\s| while | but | and ", text)
    ]
    start = max((b for b in breaks if b <= m.start()), default=0)
    end = min((b for b in breaks if b > m.end()), default=len(text))
    inside = {id(e): e for p, e in mentions if start <= p < end}
    if inside:
        return list(inside.values())
    before = [e for p, e in mentions if p < m.start()]
    return before[-1:] or [e for _, e in mentions[:1]]


def _order(
    sentence: str,
    mentions: list[tuple[int, _Entity]],
    strangers: list[tuple[int, str]],
    entities: list[_Entity],
    carried: _Entity | None,
) -> str | None:
    """Leader and rank words against the stored order."""
    low = _fold(sentence)
    for pattern, rank in ((_LEADS, 1), (_SECOND, 2)):
        for m in pattern.finditer(low):
            near = [(p, e) for p, e in mentions if p < m.start()]
            if rank == 1 and len(near) > 1 and low.startswith("first and second", m.start()):
                near = near[:-1]
            lone = [n for p, n in strangers if p < m.start()]
            top = next((e for e in entities if e.rank == rank), None)
            if not near and lone and top is not None:
                return f"the facts put {top.label} at {rank}, not {lone[-1]}"
            who = near[-1][1] if near else carried if not mentions else None
            if who is None or who.rank is None or who.rank == rank:
                continue
            between = low[near[-1][0] : m.start()] if near else ""
            if re.search(r"\b(?:behind|from|passing|trails?|chasing|to pass|of|catch)\b", between):
                continue
            return f"{who.label} ranks {who.rank} in the facts, not {rank}"
    return None


_THAN = re.compile(r"\b(more|higher|greater|fewer|less|lower)\b[^.;]*?\bthan\b")


def _versus(sentence: str, mentions: list[tuple[int, _Entity]]) -> str | None:
    """Whether "A has more than B" matches the stored order of A and B."""
    m = _THAN.search(_fold(sentence))
    sides = _than_sides(m, mentions) if m else None
    if not m or not sides or not sides[0].rank or not sides[1].rank:
        return None
    ahead = sides[0].rank < sides[1].rank
    if ahead == (m.group(1) in {"more", "higher", "greater"}):
        return None
    return f"{sides[0].label} is {'ahead of' if ahead else 'behind'} {sides[1].label} in the facts"


def _than_sides(
    m: re.Match[str], mentions: list[tuple[int, _Entity]]
) -> tuple[_Entity, _Entity] | None:
    before = [e for p, e in mentions if p < m.start()]
    after = [e for p, e in mentions if p >= m.end()]
    return (before[-1], after[0]) if before and after else None


def _unchecked(
    sentence: str, facts: dict[str, Any], mentions: list[tuple[int, _Entity]]
) -> str | None:
    """A comparison or a place whose parts are bound but whose claim no check above settles."""
    low = _fold(sentence)
    if m := _THAN.search(low):
        sides = _than_sides(m, mentions)
        if not sides or not (sides[0].rank and sides[1].rank):
            return "no check settles this comparison"
    place = re.search(r"\b\d+(?:st|nd|rd|th) (?:on|in|among|for) (?:the )?(\w+)", low)
    if place and place.group(1) not in _fold(" ".join(_prose(facts))):
        return f"the facts don't say who the place is among ('{place.group(1)}')"
    return None


def _pair(sentence: str, facts: dict[str, Any]) -> str | None:
    """Direction of a stated two-number comparison, and the total behind an "X of Y"."""
    low = _THOUSANDS.sub("", _fold(sentence))
    n = r"([+-]?\d*\.?\d+)%?"
    for m in re.finditer(rf"\b({_UP}|{_DOWN})\b[^.;]{{0,30}}?\bfrom \$?{n} to \$?{n}", low):
        rose = float(m.group(3)) > float(m.group(2))
        if rose != bool(re.fullmatch(_UP, m.group(1))) and m.group(2) != m.group(3):
            return f"from {m.group(2)} to {m.group(3)} is not {m.group(1)}"
    # "18.1% in 2026, down from 23.3%": the year is when, not how much.
    undated = re.sub(r"(?:,? (?:in|for|this|since))? \b(?:18[7-9]\d|19\d\d|20\d\d)\b", "", low)
    for m in re.finditer(rf"{n},? (?:which is |is )?(up|down) from \$?{n}", undated):
        rose = float(m.group(1)) > float(m.group(3))
        if rose != (m.group(2) == "up"):
            return f"{m.group(1)} is not {m.group(2)} from {m.group(3)}"
    prose = _THOUSANDS.sub("", _fold(" \n ".join(_prose(facts))))
    stored = {(a, b) for a, b in re.findall(rf"\bfrom \$?{n}[^.;]{{0,20}}? to \$?{n}", prose)}
    told = {
        (b, a) for a, _, b in re.findall(rf"{n}[^.;\d]{{0,40}}? (up|down) from \$?{n}", undated)
    }
    told |= {(a, b) for a, b in re.findall(rf"\bfrom \$?{n}[^.;]{{0,20}}? to \$?{n}", undated)}
    for a, b in told:
        if a != b and (b, a) in stored and (a, b) not in stored:
            return f"the facts go from {b} to {a}, not from {a} to {b}"
    keyed = _keyed(facts)
    pairs = re.compile(r"\b(\d+)(?:st|nd|rd|th)? (?:\w+ )?(?:out )?of (?:the |all )?(\d+)\b")
    held = {m.groups() for m in pairs.finditer(prose)}
    for m in pairs.finditer(low):
        total = float(m.group(2))
        if held and m.groups() not in held and total not in {float(y) for _, y in held}:
            return f"the facts never count {m.group(1)} of {m.group(2)}"
        if not held and not any(v == total and _COUNT_KEY.search(k) for k, v in keyed):
            return f"no total in the facts is {m.group(2)}"
    return None


def _scope(sentence: str, facts: dict[str, Any]) -> str | None:
    """A claim wider in time or population than the data behind it."""
    low, prose = _fold(sentence), _fold(" ".join(_prose(facts)))
    start, full, league = _scope_of(facts)
    if (m := _LEAGUE_EVER.search(low)) and not (full and league) and m.group(0) not in prose:
        return f"'{m.group(0)}' needs a league-wide record; the facts cover {_window(facts)}"
    if (m := _EVER.search(low)) and not full and m.group(0) not in prose:
        return f"'{m.group(0)}' reaches past the data, which covers {_window(facts)}"
    single = start is not None and not full and "career" not in prose
    if single and re.search(r"\bcareer\b", low) and "career" not in str(facts).lower():
        return f"'career' reaches past the data, which covers {_window(facts)}"
    label = _fold(str(facts.get("population_label") or ""))
    among = re.search(r"\b\d+(?:st|nd|rd|th) (?:on|among) the (padres|friars|team|club)\b", low)
    if among and league and "padres" not in label:
        return f"the place is among {facts.get('population_label')}, not the {among.group(1)}"
    if (m := _LEAGUE.search(low)) and not league and m.group(0) not in prose:
        return f"'{m.group(0)}' claims the whole league; the facts cover {_window(facts)}"
    for m in _SINCE.finditer(low):
        if start is not None and int(m.group(1)) < start and m.group(1) not in prose:
            return f"'{m.group(0)}' starts before the data, which covers {_window(facts)}"
    # The day the facts were pulled is not the season they describe.
    named = {str(v) for k, v in _scalars(facts).items() if re.search(r"season|year", k)}
    pulled = str(facts.get("as_of") or "")[:4]
    elsewhere = json.dumps({k: v for k, v in facts.items() if k != "as_of"}, default=str)
    outside = pulled and named and pulled not in named and pulled not in elsewhere
    if outside and (m := re.search(rf"\bin {pulled}\b", low)):
        return f"'{m.group(0)}' is when the facts were pulled; they describe {_window(facts)}"
    if re.search(r"\blast (?:season|year)\b", low):
        year = str(facts.get("as_of") or "")[:4]
        if year.isdigit() and str(int(year) - 1) not in prose and "last" not in prose:
            return f"'last season' is not in the facts, which are for {year}"
    return None


_WON = r"beat|beats|won|topped|defeated|edged|blanked|routed|outlasted|downed"
_LOST = r"lost|fell|dropped|(?:was|were|got) beaten"
#: "won three of four" and "lost six straight" count games; they are not this result.
_OUTCOME = re.compile(
    rf"\b({_WON}|{_LOST})\b(?! (?:\w+|\d+) (?:of|out of|straight|in a row|games|times))"
)
_DECISION = re.compile(r"\b(?:got|took|earned|gets|takes|picked up) the (win|loss|save)\b")


def _result(sentence: str, facts: dict[str, Any]) -> str | None:
    """Who won, by what score, with what record, and which pitcher got the decision."""
    low = _fold(sentence)
    if m := re.search(r"\b(winning|losing) record\b[^.;]*?\b(\d+)-(\d+)\b", low):
        ahead = int(m.group(2)) > int(m.group(3))
        if m.group(2) != m.group(3) and ahead != (m.group(1) == "winning"):
            return f"{m.group(2)}-{m.group(3)} is not a {m.group(1)} record"
    facts = facts if "padres_runs" in facts else _scalars(facts)
    rec = facts.get("record_after") or {}
    padres, other = facts.get("padres_runs"), facts.get("opponent_runs")
    pairs = [(int(a), int(b)) for a, b in re.findall(r"\b(\d+)-(\d+)\b", low)]
    if padres is not None and other is not None:
        opp = facts.get("opponent") or {}
        rival = "|".join(re.escape(_fold(str(v))) for k in ("name", "abbrev") if (v := opp.get(k)))
        teams = re.compile(rf"\b(?:(padres|san diego|friars)|{rival or '(?!)'})\b")
        for m in _OUTCOME.finditer(low):
            before = list(teams.finditer(low, 0, m.start()))
            won = bool(re.fullmatch(_WON, m.group(1)))
            said = (before[-1].group(1) is not None) == won if before else padres > other
            if said != (padres > other):
                return f"the Padres {'won' if padres > other else 'lost'}, {padres}-{other}"
            if won and (min(padres, other), max(padres, other)) in pairs:
                return f"the winner scored {max(padres, other)}, not {min(padres, other)}"
    backwards = rec and rec["w"] != rec["l"] and (rec["l"], rec["w"]) in pairs
    if backwards and {rec["w"], rec["l"]} != {padres, other}:
        return f"the record is {rec['w']}-{rec['l']}"
    letters = {
        _fold(str(d["name"])).split()[-1]: k
        for k, d in (facts.get("decisions") or {}).items()
        if d and d.get("name")
    }
    alone = None
    if (starter := facts.get("pitcher_name")) and "decision" in (facts.get("line") or {}):
        alone = _fold(str(starter)).split()[-1]
        letters[alone] = str(facts["line"]["decision"] or "none")
    for m in _DECISION.finditer(low):
        named = [(low.rfind(n, 0, m.start()), n) for n in letters]
        at, who = max(named, default=(-1, ""))
        who = who if at >= 0 else alone
        if who and letters[who] != m.group(1)[0].upper():
            return f"{who.title()}'s decision in the facts is {letters[who]}, not a {m.group(1)}"
    return None


def _window(facts: dict[str, Any]) -> str:
    return str(facts.get("claim_scope") or facts.get("population_label") or "one season")


def _license(sentence: str, facts: dict[str, Any]) -> tuple[str, str] | None:
    """A cause, change, skill or equivalence claim the facts carry no test for.

    The engine's own headline is no evidence: a detector that ran the test says so in
    ``supports``.
    """
    low = _fold(sentence)
    supports = set(facts.get("supports") or _scalars(facts).get("supports") or [])
    if _CANNOT_TELL.search(low):
        return None if "cannot_tell" in supports else (UNVERIFIED, "no test result is on file")
    checks = (
        ("cause", _CAUSE, "names a cause", UNLICENSED),
        ("skill", _SKILL, "credits skill", UNLICENSED),
        ("change", _CHANGED, "says something changed", UNLICENSED),
        ("cause", _AGENT, "brings in a person or mechanism the facts don't measure", UNVERIFIED),
        ("no_difference", _SAME, "says nothing changed", UNLICENSED),
        ("forecast", _FORECAST, "looks ahead", UNVERIFIED),
    )
    for need, pattern, what, status in checks:
        for m in pattern.finditer(low):
            if need == "no_difference" and _SAME_FRAME.search(
                low[max(0, m.start() - 6) : m.end() + 9]
            ):
                continue
            if need in supports:
                continue
            return status, f"'{m.group(0)}' {what}, and the facts carry no {need} evidence"
    return None


def _number_words(sentence: str, facts: dict[str, Any]) -> tuple[str, str] | None:
    """Counts and multiples written as words, which no digit check can see."""
    low = _fold(sentence)
    known = {abs(v) for _, v in _keyed(facts)} | {
        abs(v) for v in _values_in(" ".join(_prose(facts)))
    }
    for m in re.finditer(rf"\b({'|'.join(_WORDS)})\b(?=((?:[\s-]\w+){{0,3}}))", low):
        if _WORDS[m.group(1)] in known:
            continue
        run = re.search(r"straight|consecutive|in a row|seasons?|years?|times", m.group(2))
        return (UNLICENSED if run else UNVERIFIED), f"no fact holds '{m.group(0)}'"
    if m := re.search(
        r"\b(?:twice|doubled?|tripled?|three times|half) "
        r"(?:the|as (?:many|much|often|good)|his|its)\b",
        low,
    ):
        return UNLICENSED, f"no fact holds the multiple in '{m.group(0)}'"
    return None


# Ways a writer says what a column key says. One word of a row in the facts admits the rest.
_SAME_STAT = tuple(
    set(row.split())
    for row in (
        "hr home homer homers homered",
        "sb stolen steal steals stole bases bags swiped",
        "k so strikeout strikeouts struck strike",
        "bb walk walks walked",
        "wins win won w winning",
        "losses loss lost lose l losing",
        "avg average batting ba",
        "chase chases chased swing swings swung swinging outside zone strike",
        "obp reached reaches base onbase",
        "war value",
        "pct percent percentage rate share",
        "payroll spent spend spends spending paid pay pays dollars",
        "trade trades traded deal deals deadline",
        "acquired added adds adding additions",
        "standings race division place",
        "mlb majors",
        "padres_runs opponent_runs beat beats took topped edged",
    )
)


def _vocabulary(facts: dict[str, Any]) -> set[str]:
    raw = json.dumps(facts, default=str, ensure_ascii=False)
    held = set(re.findall(r"[a-z_']+", _fold(raw)))
    held |= {w for h in held for w in h.split("_")}
    held |= {w.rstrip("s") for w in held}
    return held.union(*(row for row in _SAME_STAT if row & held))


def check_claims(text: str, facts: dict[str, Any] | str) -> list[Claim]:
    """Give every sentence in ``text`` a verdict against the facts behind it.

    Args:
        text: Caption, reply or alt text.
        facts: The candidate's facts payload, or its JSON.

    Returns:
        One claim per declarative sentence, in order. Questions assert nothing and are
        skipped unless they presuppose a cause or a change.
    """
    data = json.loads(facts) if isinstance(facts, str) else facts
    vocabulary = _vocabulary(data)
    entities = _entities(data)
    subject = next((e for e in entities if _fold(e.label) == _subject(data)), None)
    out: list[Claim] = []
    said = ""
    guarded = _ABBREV.sub(lambda m: f"{m.group(1)}\u2024", _THOUSANDS.sub("", text))
    for raw in _SENTENCE.split(guarded):
        stated = raw.replace("\u2024", ".").strip()
        sentence = _digits_for_counts(_digits_for_places(stated))
        if not re.search(r"\w", sentence):
            continue
        found = _license(sentence, data)
        if sentence.rstrip("\"')").endswith("?"):
            if found and found[0] == UNLICENSED:
                out.append(Claim(stated, UNVERIFIED, found[1]))
            continue
        if wide := _scope(sentence, data):
            out.append(Claim(stated, UNLICENSED, wide))
            continue
        wrong, bound = _binding(sentence, data, subject)
        wrong = _result(sentence, data) or wrong or _count_as_percent(sentence, data)
        wrong = wrong or _top(sentence, data, _mentions(sentence, entities))
        wrong = wrong or _invented_count(stated, data)
        side = _circumstance(sentence, data, said)
        said += f" {sentence}"
        if side and side[0] == CONTRADICTED:
            wrong = wrong or side[1]
        if wrong:
            out.append(Claim(stated, CONTRADICTED, wrong))
            continue
        found = found or _number_words(sentence, data) or side
        if found:
            out.append(Claim(stated, *found))
            continue
        if named := _mentions(sentence, entities):
            subject = named[0][1]
        signed = [v for k, v in _keyed(data) if v and _SIGNED_KEY.search(k)]
        # A direction word was checked only if the facts hold that number with a sign.
        checked = any(
            _same_size(v, abs(float(m.group(0)))) for m in _reals(sentence) for v in signed
        )
        bound = bound or checked
        # _pair has already held "up from" and "down from" to the two numbers.
        checked = checked or bool(re.search(r"\b(?:up|down) from \$?\d", _fold(sentence)))
        loose = sorted(
            {
                w
                for w in re.findall(r"(?<![a-z\d'])[a-z][a-z']+", _fold(sentence))
                if w not in _NEUTRAL
                and not (checked and re.fullmatch(rf"{_UP}|{_DOWN}", w))
                and w not in vocabulary
                and w.rstrip("s") not in vocabulary
                and re.sub(r"(?:'s|s|ed|ing)$", "", w) not in vocabulary
                and w not in _WORDS
            }
        )
        open_claim = _unchecked(sentence, data, _mentions(sentence, entities))
        if loose or open_claim or not bound:
            why = (
                f"nothing in the facts speaks to: {', '.join(loose)}"
                if loose
                else open_claim or "no fact bound"
            )
            out.append(Claim(stated, UNVERIFIED, why))
        else:
            out.append(Claim(stated, SUPPORTED))
    return out


def _subject(facts: dict[str, Any]) -> str:
    scalars = _scalars(facts)
    for key in ("player_name", "lead_player", "padre_name", "leader", "current_gm"):
        if isinstance(scalars.get(key), str):
            return _fold(scalars[key])
    return _fold(str(facts.get("title") or ""))


def refusals(claims: list[Claim]) -> list[str]:
    """The sentences that may not run, each with its reason."""
    return [
        f'{c.status}: "{c.sentence}" ({c.reason})'
        for c in claims
        if c.status in {CONTRADICTED, UNLICENSED}
    ]


def unverified(claims: list[Claim]) -> list[str]:
    """The sentences no automatic check vouches for, for the referee to judge."""
    return [f'"{c.sentence}" ({c.reason})' for c in claims if c.status == UNVERIFIED]
