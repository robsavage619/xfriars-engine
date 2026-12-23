"""What each sentence asserts, checked against the structured facts it rests on.

``verify.digit_audit`` asks whether a number exists. This module asks whether the
sentence around it is true of the right subject, period, direction, scope and unit,
and whether the facts carry the evidence a cause, a change or a "no difference"
needs. Nothing here calls a model.

Every sentence ends in one of four states:

- ``supported``: a check bound it to the facts and no word was left unexplained.
  It is a hint for the panel, not proof: on a set nobody here had seen, 10 of 109 false
  sentences reached it, mostly records read backward and a part told as the whole.
- ``contradicted``: the facts say something else.
- ``unlicensed``: it asserts a kind of claim the facts carry no evidence for.
- ``unverified``: free prose nothing here can check. It is reported, never passed off
  as verified.

A dataset licenses the stronger kinds through ``facts["supports"]``, a list drawn from
:data:`LICENSES` and set by the detector or export that ran the test.
"""

from __future__ import annotations

import calendar
import json
import re
import unicodedata
from dataclasses import dataclass, field
from functools import cached_property
from itertools import pairwise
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
        # "LAD 95-63" is a row about the Dodgers; "Jackson Merrill (SD)" is not one about a club.
        if (m := re.match(r"([A-Z]{2,3})(?: \d|$)", self.label)) and m.group(1).lower() in _CLUBS:
            out.add(_CLUBS[m.group(1).lower()].replace("-", " "))
        return {a for a in out if len(a) > 2 or a.isdigit()}


#: What a table row calls a club, and what a sentence calls it.
_CLUBS = {
    "ari": "diamondbacks",
    "az": "diamondbacks",
    "ath": "athletics",
    "oak": "athletics",
    "atl": "braves",
    "bal": "orioles",
    "bos": "red-sox",
    "chc": "cubs",
    "cws": "white-sox",
    "cin": "reds",
    "cle": "guardians",
    "col": "rockies",
    "det": "tigers",
    "hou": "astros",
    "kc": "royals",
    "laa": "angels",
    "lad": "dodgers",
    "mia": "marlins",
    "mil": "brewers",
    "min": "twins",
    "nym": "mets",
    "nyy": "yankees",
    "phi": "phillies",
    "pit": "pirates",
    "sd": "padres",
    "sdp": "padres",
    "sfg": "giants",
    "tbr": "rays",
    "kcr": "royals",
    "wsn": "nationals",
    "sf": "giants",
    "sea": "mariners",
    "stl": "cardinals",
    "tb": "rays",
    "tex": "rangers",
    "tor": "blue-jays",
    "wsh": "nationals",
}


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
    r""
    r"(?:is|are|getting) (?:better|worse) (?:than(?! (?:most|average|the league|other))|now)|"
    r"a different (?:hitter|pitcher|team|club)|"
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
        r"[a-z']+",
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
        innings that's it's he's they're there's here's often took takes get percentage pitches owns
        played rose risen clip averages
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


def _years_for_seasons(sentence: str, facts: dict[str, Any]) -> str:
    """Write "last season" as its year when the card has a row for that year and this one."""
    year = str(facts.get("as_of") or "")[:4]
    rows = facts.get("rows")
    labels = (
        {str(r[0]) for r in rows if isinstance(r, list) and r} if isinstance(rows, list) else set()
    )
    if not year.isdigit() or not {year, str(int(year) - 1)} <= labels:
        return sentence
    sentence = re.sub(r"\b[Ll]ast (?:season|year)\b", f"In {int(year) - 1}", sentence)
    return re.sub(r"\b[Tt]his (?:season|year)\b", f"In {year}", sentence)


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
    known += " ".join(
        _CLUBS[w].replace("-", " ") for w in set(re.findall(r"[a-z]{2,3}", known)) & _CLUBS.keys()
    )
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
            alike = all(near_rank[0].same_as(e) for e in near_rank)
            who = next((e for e in near_rank if e.rank), None) if near_rank and alike else None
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
            loose = loose or re.search(
                r"\b(?:out of|outside|away from) (?:it|there),? (?:it's |he's )?$"
                r"|\bin the (?:first|second)\b",
                _fold(sentence[: m.start()]),
            )
            loose = loose or re.match(
                r"%?(?: \w+)? in the (?:first|second)\b(?! half)", sentence[m.end() :].lower()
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

        # "won 88 games" counts wins, whatever else the facts count in games.
        tally = re.search(r"\b(won|lost) $", _fold(sentence[: m.start()]))
        kind = tally and re.compile({"won": r"wins?\b", "lost": r"loss(?:es)?\b"}[tally.group(1)])
        if kind and any(abs(v) == size and kind.search(k) for k, v in keyed):
            bound = True
            continue
        for word in [] if ordinal or year or unit else _near_words(sentence, m.start(), m.end()):
            if word in {"clip", "mark", "figure", "pace"} or (
                word in {"<hit", "<hitting", "<batting"} and size < 1
            ):
                continue
            if word in counted and size not in counted[word]:
                bare = word.lstrip("<")
                claims = _claims_in(bare)
                kin = _alike({bare, f"{bare}s"})
                # "season_total: 41" doesn't say of what, so it can't contradict "41 saves".
                if any(
                    abs(v) == size and (kin & _tokens(k) or re.search(r"total|value|count", k))
                    for k, v in keyed
                ):
                    continue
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
    (
        "half",
        r"\bfirst[- ]half\b|\bbefore the (?:all-star )?break\b",
        r"\bsecond[- ]half\b|\b(?:after|since) the (?:all-star )?break\b",
    ),
    ("light", r"\bday games?\b|\bin the daytime\b", r"\bnight games?\b|\bunder the lights\b"),
    ("result", r"\bin (?:\w+ )?wins\b", r"\bin (?:\w+ )?losses\b"),
)
_OTHER_SIDE = re.compile(
    r"\b(?:away from|outside|out of|off) (?:it|there)\b|\b(?:elsewhere|otherwise)\b"
    r"|\bin the (?:first|second)\b(?![ -](?:half|inning))"
)


_MONTH_BEFORE = re.compile(
    r"\b(?:jan|feb|mar|apr|may|june?|july?|aug|sept?|oct|nov|dec)[a-z]*\.? $", re.IGNORECASE
)
_ACROSS_AFTER = re.compile(
    r"%?[\s-]*(?:percentage[\s-])?points?\b(?: \w+){0,2} (?:gap|difference|split|edge)\b"
    r"|%? of (?:all |the )?(?:\d+ )?(?:\w+ ){0,3}(?:hitters|batters|pitchers|players)\b",
    re.IGNORECASE,
)
_ACROSS_KEY = re.compile(r"(?:^|[ _])(?:gap|diff|difference|delta|change|percentile)(?:$|[ _])")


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
        # "18.3% against righties and 29.8% against lefties": each mark goes with the number
        # in front of it once the first one has.
        after = [s for a, e, _, s in mine if m.end() <= a and e <= hi]
        led = any(
            r.end() <= a and not any(r.end() <= k[0] < a for k in mine if k[0] != a)
            for a, e, *_ in mine
            if lo <= a and e <= m.start()
            for r in reals
            if r.end() <= lo
        ) and not any(k[1] <= reals[0].start() for k in mine)
        if after and led:
            near = [(0, after[0])]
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
    between = {abs(v) for k, v in _keyed(_scalars(facts)) if _ACROSS_KEY.search(k)}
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
            or size in between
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
            # Wherever its side is recorded it is this one, so quoting it bare widens the claim.
            if not said and len(own) == 1:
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
        scored = rf"\b(?:(padres|san diego|friars)|{rival or '(?!)'})\b"
        for m in re.finditer(rf"{scored} (?:scored|had|got|put up|managed) (\d+)\b", low):
            if int(m.group(2)) != (padres if m.group(1) else other):
                return f"the score was {padres}-{other}"
        for m in _OUTCOME.finditer(low):
            before = list(teams.finditer(low, 0, m.start()))
            after = teams.match(low, m.end() + (4 if low.startswith(" the", m.end()) else 0) + 1)
            won = bool(re.fullmatch(_WON, m.group(1)))
            said = padres > other
            if before:
                said = (before[-1].group(1) is not None) == won
            elif after:  # "Kyle Freeland beat the Padres"
                said = (after.group(1) is None) == won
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


def _told_result(sentence: str, facts: dict[str, Any]) -> bool:
    """Whether :func:`_result` had the score or the decision this sentence is about."""
    low = _fold(sentence)
    game = facts if "padres_runs" in facts else _scalars(facts)
    names = {
        _fold(str(d["name"])).split()[-1]
        for d in (game.get("decisions") or {}).values()
        if d and d.get("name")
    }
    decided = _DECISION.search(low) and any(n in low for n in names)
    return bool(decided or (_OUTCOME.search(low) and game.get("padres_runs") is not None))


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
        # "two strikes" is what the row is called, not a count of anything.
        after = m.group(2).split()
        if after and f"{m.group(1)} {after[0].rstrip('.,')}" in _fold(" ".join(_prose(facts))):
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
        "whiff whiffs whiffed whiffing miss misses missed missing",
        "contact connects connect connected connecting",
        "pa plate appearances trips",
        "ab at-bat at-bats bat bats batted",
        "runs run scored scores score averaged averages rpg",
        "velo velocity",
        "sv save saves saved",
        "ip inning innings threw pitched",
        "usage use uses used throw throws thrown",
        "hit hits",
        "starts started starter",
        "leader lead leads trail trails trailed trailing back behind ahead",
        "first_half second_half half break all-star",
        "left-handers left-hander lefties lefty left-handed vs_l lhp southpaws",
        "right-handers right-hander righties righty right-handed vs_r rhp",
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


# A denial is true exactly when what it denies is false, so no check of its parts settles it.
_DENIES = re.compile(
    r"\b(?:not(?! only)|no(?!\. ?\d)|none|never|neither|nor|hardly|cannot)\b|n't\b"
)
_MORE = re.compile(r"\b(?:more|higher|bigger|larger|up)\b")
_LESS = re.compile(r"\b(?:less|fewer|lower|smaller|down)\b")
_BETTER, _WORSE = re.compile(r"\bbetter\b"), re.compile(r"\bworse\b")
_GRADED = re.compile(
    r"\b(?:more|less|fewer|most|least|better|best|worse|worst|higher|highest|lower|lowest|bigger|"
    r"biggest|smaller|larger|largest|like|only)\b"
)
# What a sentence says was measured, and how the facts would name it.
_MEASURES = tuple(
    (re.compile(said), re.compile(kept))
    for said, kept in (
        (r"\bswings? at\b|\bswing rate\b", r"swing[ _]?(?:rate|pct|%)|sw[iu]ng\w* at|chase"),
        (
            r"\bstr(?:ikes?|uck|iking) out\b|\bstrikeouts?\b",
            r"strikeout|struck out|\bk\b|\bso\b|k_|_k",
        ),
        (r"\bwhiff\w*|\bswings? and miss\w*", r"whiff|miss"),
        (r"\bwalk(?:s|ed)?\b(?!-)", r"walk|\bbb\b|bb_|_bb"),
        (r"\bchas(?:es?|ed|ing)\b", r"chase|outside the|o_swing|oz_"),
        (r"\bcontact rate\b|\bmakes contact\b|\bconnects\b", r"contact"),
        (r"\bbarrels?\b", r"barrel|brl"),
        (r"\bhomer\w*|\bhome runs?\b", r"homer|home run|\bhr\b|hr_|_hr"),
        (r"\bdoubles\b", r"double|\b2b\b"),
        (r"\bsteals?\b|\bstolen bases?\b", r"steal|stolen|\bsb\b|sb_|_sb"),
        (r"\bbatting average\b|\bhit(?:s|ting)? \.\d", r"\bavg\b|average|\bba\b|avg_|_avg|\bhit"),
        (r"\bslug\w*", r"slug|\bslg\b|slg_|_slg"),
    )
)


# Reaches past the two rows of a split: how big, how often, or against whom else.
_PAST_THE_PAIR = re.compile(
    r"\b(?:any(?:one|body)?|every(?:one|body)?|always|each|all|ever|never|most|much|far|way|"
    r"significantly|dramatically|clearly|a lot|slightly|barely|twice|double|half as)\b"
)


def _compare_sides(sentence: str, facts: dict[str, Any]) -> tuple[bool, str] | None:
    """Settle "better on the road than at home" from the two rows of a split.

    Returns:
        Whether it holds and why not, or None when it is not a comparison this can read.
    """
    low = _fold(sentence)
    marks = _side_marks(sentence)
    rows, cols = facts.get("rows"), facts.get("columns")
    if not marks or not isinstance(rows, list) or not isinstance(cols, list) or len(rows) != 2:
        return None
    than = low.find(" than ")
    if than >= 0 and not _side_marks(sentence[than:]):
        return None
    words = [bool(w.search(low)) for w in (_MORE, _LESS, _BETTER, _WORSE)]
    if sum(words) != 1 or not isinstance(cols[1], dict):
        return None
    better = cols[1].get("higher_is_better")
    if (words[2] or words[3]) and better is None:
        return None
    pair, first = marks[0][2], marks[0][3]
    if 0 <= than < marks[0][0]:  # "gets on more than he does at home"
        return None
    held: dict[int, float] = {}
    for row in rows:
        side = [k[3] for k in _side_marks(str(row[0])) if k[2] == pair]
        if len(side) == 1 and isinstance(row[1], int | float):
            held[side[0]] = float(row[1])
    if len(held) != 2 or held[0] == held[1]:
        return None
    up = words[0] or (words[2] and better) or (words[3] and not better)
    if (held[first] > held[1 - first]) == bool(up):
        return None if _PAST_THE_PAIR.search(low) else (True, "")
    return False, f"the facts give {held[first]:g} there and {held[1 - first]:g} on the other side"


def _crossed_measure(sentence: str, facts: dict[str, Any]) -> str | None:
    """A number given to another row of a card whose rows are measures of one player."""
    rows, cols = facts.get("rows"), facts.get("columns")
    if not isinstance(rows, list) or not isinstance(cols, list) or not cols:
        return None
    if not isinstance(cols[0], dict) or cols[0].get("key") not in {"metric", "stat", "measure"}:
        return None
    low = _fold(sentence)
    own = {
        _fold(str(row[0])).replace("%", "").strip(): {
            abs(float(v)) for v in row[1:] if isinstance(v, int | float)
        }
        for row in rows
        if isinstance(row, list) and row
    }
    said = [(m.start(), k) for k in own for m in re.finditer(rf"\b{re.escape(k)}\w*", low)]
    for m in _reals(sentence):
        size = abs(float(m.group(0)))
        mine = {k for k, values in own.items() if size in values}
        # "avg percentile 45" is the average, whichever row also happens to hold 45.
        averaged = re.search(r"\b(?:avg|average|mean|median)\.?(?: \w+){0,2} $", low[: m.start()])
        if not said or not mine or averaged:
            continue
        # "71st percentile in exit velocity, 8th in sprint speed": the label after it comes first.
        after = [t for t in said if m.end() <= t[0] <= m.end() + 20]
        near = min(after or said, key=lambda t: abs(t[0] - m.start()))[1]
        if near not in mine:
            return f"{m.group(0)} is kept for {sorted(mine)[0]}, not {near}"
    return None


_AHEAD = re.compile(
    r"\b(?:leads?|led|ahead of|in front of|tops|(trails?|trailed|behind|back of))\b"
)


def _standing(sentence: str, mentions: list[tuple[int, _Entity]]) -> tuple[bool, str] | None:
    """Settle "the Padres are ahead of the Giants" and "the Dodgers lead" from the row order."""
    low = _fold(sentence)
    rows = [(p, e) for p, e in mentions if e.rank and "row" in e.kinds]
    m = _AHEAD.search(low)
    if not m or not rows:
        return None
    left = [e for p, e in rows if p < m.start()]
    right = [e for p, e in rows if p > m.end() and not (left and e is left[-1])]
    if not left or not left[-1].rank:
        return None
    if not right:
        if m.group(1) or not m.group(0).startswith("lead"):
            return None
        return left[-1].rank == 1, f"{left[-1].label} ranks {left[-1].rank} in the facts"
    ahead = left[-1].rank < (right[0].rank or 0)
    return ahead != bool(
        m.group(1)
    ), f"{(left[-1] if ahead else right[0]).label} is ahead in the facts"


def _unearned(
    sentence: str, facts: dict[str, Any], mentions: list[tuple[int, _Entity]], before: str
) -> tuple[str, str] | None:
    """Why a sentence no check objected to still isn't shown by the facts.

    Naming a player, or using the card's own words, is not evidence. A number, a result, a
    rank or a comparison the facts can settle is.
    """
    low = _fold(sentence)
    stored = _fold(json.dumps({k: v for k, v in facts.items() if k != "as_of"}, default=str))
    if m := _DENIES.search(low):
        return UNVERIFIED, f"no check covers a denial ('{m.group(0)}')"
    for said, kept in _MEASURES:
        if (m := said.search(low)) and not kept.search(stored):
            return UNVERIFIED, f"the facts hold no measure called '{m.group(0)}'"
    if m := re.search(r"\b(?:won|lost|win|lose)\w* by (\d+)\b", low):
        runs = [_scalars(facts).get(k, facts.get(k)) for k in ("padres_runs", "opponent_runs")]
        margin = [r for r in runs if isinstance(r, int)]
        if len(margin) == 2 and abs(margin[0] - margin[1]) != int(m.group(1)):
            return CONTRADICTED, f"the score was {margin[0]}-{margin[1]}"
    one_league = re.search(r"\b[na]l\b|\b(?:national|american) league\b", stored)
    both = re.search(r"\bmlb\b(?! stat)|\bmajors?\b|\bbaseball\b(?! sav)", stored)
    wide = re.search(r"\bin (?:baseball|mlb|the (?:major|game|sport)\w*)\b", low)
    if one_league and not both and wide:
        return UNVERIFIED, f"'{wide.group(0)}' is both leagues; the facts cover one"
    points = {f"{abs(v):g}" for k, v in _keyed(facts) if _SIGNED_KEY.search(k)}
    points |= {f"{100 * float(v):g}" for v in points if float(v) < 1}
    shifts = rf"(?:{_UP}|{_DOWN})"
    moved = re.search(
        rf"\b{shifts}\b (?:by )?([\d.]+)(?:%| percent\b)|([\d.]+)(?:%| percent) {shifts}\b", low
    )
    size = moved and (moved.group(1) or moved.group(2))
    if size in points and re.search(r"pct|percent|rate|share|%", stored):
        return UNVERIFIED, f"{size} is a gap in points, not a percent change"
    scalars = _scalars(facts)
    club = re.search(r"\b(?:padres?|friars|san diego|team|club)\b", low)
    his = re.search(r"\b(?:he|his|him)\b", low) or any("name" in e.kinds for _, e in mentions)
    clubs = {abs(v) for k, v in _keyed(facts) if re.search(r"wins|losses|team|padres|runs", k)}
    of_club = {abs(float(m.group(0))) for m in _reals(sentence)} & clubs
    if club and scalars.get("player_name") and not his and not of_club:
        return UNVERIFIED, f"the facts are about {scalars['player_name']}, not the club"
    if astray := _misplaced(sentence, facts, mentions, before):
        return UNVERIFIED, astray
    compared = _compare_sides(sentence, facts) or _standing(sentence, mentions)
    unproven = _own_proof(sentence, facts, _homes(facts)[1], before)
    if unproven and not compared:
        return unproven
    if compared:
        return None if compared[0] else (CONTRADICTED, compared[1])
    counted = [
        m
        for m in _reals(sentence)
        if not 1870 < float(m.group(0)) < 2100 and not _MONTH_BEFORE.search(sentence[: m.start()])
    ]
    settled = (
        counted
        or _OUTCOME.search(low)
        or _DECISION.search(low)
        or (any(e.rank for _, e in mentions) and (_LEADS.search(low) or _SECOND.search(low)))
        or _THAN.search(low)
        or _BEST.search(low)  # settled just above
        or re.search(rf"\b(?:{'|'.join(_WORDS)})\b", low)
    )
    if m := (_GRADED.search(low) and not counted and _PAST_THE_PAIR.search(low)):
        return UNVERIFIED, f"no check covers '{m.group(0)}'"
    if not settled:
        what = _GRADED.search(low)
        return UNVERIFIED, f"'{what.group(0)}' has no number behind it" if what else "no fact bound"
    return None


_TOKEN = re.compile(r"[a-z][a-z'-]*|(?<![\d.])(?:18|19|20)\d\d(?!\d|\.\d)")
_BREAK = re.compile(r"[,;:()]\s|\s[\u2014\u2013-]\s|[.!?](?:\s|$)| (?:while|but|and|then) ")
# A number to be reached, not one that was.
_AIMED_AT = re.compile(r"milestone|goal|threshold|next_|_next|would_be")
# The distance between two rows belongs to both of them.
_BETWEEN = re.compile(rf"{_ACROSS_KEY.pattern}|back|behind|margin")
_AMONG = re.compile(
    r"\b(?:among|of all|than (?:most|all|any)|every|leads? (?:all )?)\s?(?:other )?"
    r"(hitters?|pitchers?|relievers?|starters?|catchers?|outfielders?|infielders?|rookies?)\b"
)
_AIMS = re.compile(
    r"\b(?:from|to|reach\w*|away|short|shy|needs?|toward|pass(?:es|ing)?|chas\w+|until|next|mark|"
    r"milestone|would|club)\b"
)
_HANDLES = frozenset(
    re.findall(
        r"[a-z]+",
        """
        a after and before best change count current first game games high
        in last low name number of padre padres per player rank sd
        season stat team teams the to total value year
        """,
    )
)


def _tokens(text: str) -> set[str]:
    words = {w.removesuffix("'s").strip("'-") for w in _TOKEN.findall(_fold(text))}
    words |= {p for w in words for p in w.split("-")}
    words |= {p for w in words if w in _CLUBS for p in _CLUBS[w].split("-")}
    words |= {w.rstrip("s") for w in words}
    return {
        w for w in words if len(w) > 1 and w not in _STOP - {"after", "before", "since", "until"}
    }


def _alike(words: set[str]) -> set[str]:
    return words.union(*(row for row in _SAME_STAT if row & words))


def _segments(text: str) -> list[tuple[int, int]]:
    cuts = [0, *(m.end() for m in _BREAK.finditer(text)), len(text)]
    return [(a, b) for a, b in pairwise(cuts) if text[a:b].strip()]


def _homes(facts: dict[str, Any]) -> tuple[dict[float, list[tuple[str, set[str]]]], set[str]]:
    """Where each stored number lives, and the words that tell one place from another.

    A home is a table cell (its row and column labels), a named field, or the clause of the
    engine's own sentence. Words every row shares tell nothing apart, so they are left out.
    """
    homes: dict[float, list[tuple[str, set[str]]]] = {}

    def keep(value: float, key: str, words: set[str]) -> None:
        for v in {abs(value), round(abs(value) * 100, 1)} if 0 < abs(value) < 1 else {abs(value)}:
            homes.setdefault(v, []).append((key, _alike(words)))

    apart: set[str] = set()
    rows, cols = facts.get("rows"), facts.get("columns")
    if isinstance(rows, list) and isinstance(cols, list):
        heads = [
            f"{c.get('key', '')} {c.get('label', '')}" if isinstance(c, dict) else str(c)
            for c in cols
        ]
        heads = [h.replace("_", " ") for h in heads]
        labels = [
            _tokens(" ".join(str(c) for c in row if isinstance(c, str) and not _values_in(c)))
            | _tokens(str(row[0]))
            for row in rows
            if isinstance(row, list) and row
        ]
        shared = set.intersection(*labels) if len(labels) > 1 else set()
        if len(labels) > 1:
            apart |= set().union(*labels) - shared
        if len(heads) > 2:
            apart |= set().union(*(_tokens(h) for h in heads[1:])) - _HANDLES
        kept = [r for r in rows if isinstance(r, list) and r]
        for i, (row, label) in enumerate(zip(kept, labels, strict=True)):
            for head, cell in zip(heads, row, strict=False):
                for v in _values_in(str(cell)) if cell is not None else []:
                    keep(v, f"row {i}", label | _tokens(head))
    names = {k: v for k, v in _scalars(facts).items() if isinstance(v, str) and k.endswith("_name")}
    if len(names) > 1:
        each = [_tokens(n) for n in names.values()]
        apart |= set().union(*each) - set.intersection(*each)
    # A field with no owner in its name is the card's own subject's.
    own = _tokens(" ".join(str(_scalars(facts).get(k) or "") for k in ("player_name", "level")))
    for k, v in _keyed({k: v for k, v in _scalars(facts).items() if k not in {"rows", "games"}}):
        words = _tokens(k.replace("_", " "))
        apart |= words - _HANDLES
        owner = [n for key, n in names.items() if k.strip().startswith(f"{key[:-5]}_")]
        keep(v, k.strip(), words | (_tokens(" ".join(owner)) if owner else own))
    for text in _prose({k: v for k, v in facts.items() if k not in {"rows", "columns"}}):
        text = _THOUSANDS.sub("", text)
        lead: set[str] = set()
        for a, b in _segments(text):
            held = _reals(text[a:b])
            for m in held:
                keep(float(m.group(0)), "prose", _tokens(text[a:b]) | lead)
            # "Raking at AA: .301 AVG, 10 HR" says where once, for every number that follows.
            lead = lead if held else lead | _tokens(text[a:b])
            if re.search(r"[.!?;]\s*$", text[a:b]):
                lead = set()
    wide = _alike(
        _tokens(
            " ".join(
                str(facts.get(k) or "")
                for k in ("title", "subtitle", "population_label", "entity", "date_label")
            )
        )
    )
    rowed = set().union(*labels) - shared if apart and isinstance(rows, list) and cols else set()
    return homes, _alike(apart) - (wide - rowed)


_BEST = re.compile(r"\b(?:best|worst|most|least|fewest|highest|lowest|biggest|largest|longest)\b")
_ON_DAY = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?\b"
)


_WHEN = frozenset({"before", "after", "pre", "post", "then", "now", "home", "road", "previous"})
_EACH = re.compile(r"\b(?:a|per|each|every) (year|season|month|week|game|start|night|day|inning)\b")


def _by_column(sentence: str, facts: dict[str, Any], before: str) -> tuple[str, str] | None:
    """The same questions for a table that puts its two times or places in columns."""
    rows, cols = facts.get("rows"), facts.get("columns")
    low = _fold(sentence)
    texts = _fold(" ".join(_prose(facts)))
    m = _EACH.search(low)
    fields = f"{texts} {' '.join(_scalars(facts))}"
    if m and _reals(sentence) and not re.search(rf"(?:per|a|each|every)[ _]{m.group(1)}", fields):
        return UNVERIFIED, f"the facts give no rate '{m.group(0)}'"
    if not isinstance(rows, list) or not isinstance(cols, list):
        return None
    heads = [
        _tokens(" ".join(map(str, c.values()))) if isinstance(c, dict) else _tokens(str(c))
        for c in cols
    ]
    when = {i: h & _WHEN for i, h in enumerate(heads) if i and h & _WHEN}
    if len(when) < 2:
        return None
    cells = [
        (r, i, {abs(v) for v in _values_in(str(row[i]))})
        for r, row in enumerate(rows)
        if isinstance(row, list)
        for i in when
        if i < len(row)
    ]

    def at(size: float) -> set[tuple[int, int]]:
        return {(r, i) for r, i, held in cells if size in held}

    said = _tokens(f"{before} {sentence}") & _WHEN
    moved = re.search(r"\bfrom [$]?([\d.]*\d)\S* to [$]?([\d.]*\d)", low)
    if moved:
        start, end = at(float(moved.group(1))), at(float(moved.group(2)))
        same = [(a, b) for a in start for b in end if a[0] == b[0]]
        if same and all(a[1] > b[1] for a, b in same):
            return CONTRADICTED, f"the facts go from {moved.group(2)} to {moved.group(1)}"
        return None
    for a, b in _segments(sentence):
        part = sentence[a:b]
        for m in _reals(part):
            spots = at(abs(float(m.group(0))))
            near = _tokens(part) & _WHEN or said
            if not spots or re.search(r"\b(?:from|than) $", _fold(part[: m.start()])):
                continue
            if not near:
                return UNVERIFIED, f"{m.group(0)} covers only part of the card"
            if not any(near & when[i] for _, i in spots):
                return (
                    CONTRADICTED,
                    f"{m.group(0)} is kept for '{' '.join(when[next(iter(spots))[1]])}'",
                )
    return None


def _other_row(sentence: str, facts: dict[str, Any]) -> str | None:
    """One number, one row named, and the number is kept in a different row only."""
    rows = [r for r in facts.get("rows") or [] if isinstance(r, list) and r]
    each = [_tokens(str(r[0])) for r in rows]
    if len(each) < 2 or _OTHER_SIDE.search(_fold(sentence)):
        return None
    shared = set.intersection(*each)
    said = _tokens(sentence)
    named = [i for i, w in enumerate(each) if w - shared and w - shared <= said]
    sizes = [
        abs(float(m.group(0)))
        for m in _reals(sentence)
        if not _MONTH_BEFORE.search(sentence[: m.start()])
    ]
    sizes = [v for v in sizes if not 1870 < v < 2100]
    if len(named) != 1 or len(sizes) != 1:
        return None
    homes = {k for k, _ in _homes(facts)[0].get(sizes[0], []) if k != "prose"}
    if homes and all(k.startswith("row ") for k in homes) and f"row {named[0]}" not in homes:
        return f"{sizes[0]:g} is kept for {rows[int(min(homes)[4:])][0]}, not {rows[named[0]][0]}"
    return None


def _own_proof(
    sentence: str, facts: dict[str, Any], apart: set[str], before: str
) -> tuple[str, str] | None:
    """A date, a result, a record or a superlative, each of which needs its own evidence."""
    low = _fold(sentence)
    if found := _by_column(sentence, facts, before):
        return found
    texts = [_fold(t) for t in _prose(facts)]
    days = {(m.group(1), int(m.group(2))) for t in texts for m in _ON_DAY.finditer(t)}
    for t in texts:
        for _, month, day in re.findall(r"(\d{4})-(\d\d)-(\d\d)", t):
            if 1 <= int(month) <= 12:
                days.add((calendar.month_abbr[int(month)].lower(), int(day)))
    for m in _ON_DAY.finditer(low):
        if (m.group(1), int(m.group(2))) not in days:
            return UNVERIFIED, f"the facts hold no such day ('{m.group(0)}')"
    won, lost = (_scalars(facts).get(k, facts.get(k)) for k in ("wins", "losses"))
    turned = won != lost and re.search(rf"(?<![\d-]){lost}-{won}(?![\d-])", low)
    if turned and isinstance(won, int) and isinstance(lost, int):
        return CONTRADICTED, f"the record in the facts is {won}-{lost}"
    m = _OUTCOME.search(low)
    if m and not _told_result(sentence, facts) and not re.match(r" (?:by )?\d", low[m.end() :]):
        return UNVERIFIED, f"no check settles this result ('{m.group(0)}')"
    if m := _BEST.search(low):
        here = _alike(_tokens(sentence)) & apart
        if not here and not _reals(sentence):
            return UNVERIFIED, f"no check settles '{m.group(0)}'"
        if not any(m.group(0) in t and here <= _alike(_tokens(t)) for t in texts):
            return UNVERIFIED, f"no check settles '{m.group(0)}'"
        if any(
            len(set(re.findall(r"\b(?:18|19|20)\d\d\b", t))) > 1 for t in texts if m.group(0) in t
        ):
            years = set(re.findall(r"\b(?:18|19|20)\d\d\b", low))
            keyed = {str(int(v)) for k, v in _keyed(_scalars(facts)) if m.group(0) in k}
            if years and not years <= keyed:
                return UNVERIFIED, f"no check settles the year of the '{m.group(0)}'"
    return None


def _misplaced(
    sentence: str, facts: dict[str, Any], mentions: list[tuple[int, _Entity]], before: str
) -> str | None:
    """A word beside a number that belongs to some other number on the card."""
    low = _fold(sentence)
    homes, apart = _homes(facts)
    scalars = _scalars(facts)
    # What each row's label says that its neighbors' do not.
    kept = [r for r in facts.get("rows") or [] if isinstance(r, list) and r]
    each = [_tokens(str(row[0])) for row in kept]
    shared = set.intersection(*each) if len(each) > 1 else set().union(*each)
    labels = {f"row {i}": (words - shared) or words for i, words in enumerate(each)}
    sided = {f"row {i}": {k[2:4] for k in _side_marks(str(row[0]))} for i, row in enumerate(kept)}
    told_sides = {k[2:4] for k in _side_marks(f"{before} {sentence}")}
    turned = bool(_OTHER_SIDE.search(low))
    if (m := _AMONG.search(low)) and not re.search(
        rf"\b{m.group(1).rstrip('s')}", _fold(json.dumps(facts, default=str))
    ):
        return f"the facts don't say who the place is among ('{m.group(1)}')"
    # Each clause with its numbers; a clause with none belongs to the one on either side.
    clauses: list[tuple[str, set[str], list[re.Match[str]]]] = []
    for a, b in _segments(sentence):
        part = re.sub(r"(?<=%) of (?:(?:his|her|their|the|all) )?\w+", "", sentence[a:b])
        found = [
            m
            for m in _reals(part)
            if not (1870 < float(m.group(0)) < 2100) and not _MONTH_BEFORE.search(part[: m.start()])
        ]
        clauses.append((part, _tokens(part) & apart, found))
    for i, (part, words, found) in enumerate(clauses):
        if not found:
            continue
        places = [homes.get(abs(float(m.group(0))), []) for m in found]
        if any(_BETWEEN.search(k) for hs in places for k, _ in hs):
            continue
        for m, hs in zip(found, places, strict=True):
            keys = [k for k, _ in hs if k != "prose"]
            aimed = keys and all(_AIMED_AT.search(k) for k in keys)
            if aimed and not _AIMS.search(_fold(part)) and part[m.end() : m.end() + 1] != "+":
                return f"{m.group(0)} is a mark to reach in the facts, not one reached"
        spare = [c[1] for c in clauses[max(i - 1, 0) : i] if not c[2]]
        spare = [w for w in spare if w and not (i > 1 and clauses[i - 2][2])]
        words = words.union(*spare)
        named = _alike(_tokens(f"{before} {sentence}"))
        for m, hs in zip(found, places, strict=True):
            only = [k for k, _ in hs if k in labels]
            # Any other field holding the number may be the whole-season figure.
            elsewhere = any(k not in labels and k != "prose" for k, _ in hs)
            aside = re.search(
                r"\b(?:from|than|vs\.?|versus|against|avg|average|mean|median)(?: \w+)? ?[$]?$",
                _fold(part[: m.start()]),
            )
            if not only or elsewhere or aside or turned:
                continue
            if not any(_alike(labels[k]) & named or sided[k] & told_sides for k in only):
                where = " ".join(sorted(min((labels[k] for k in only), key=len))[:3])
                return f"{m.group(0)} covers only part of the card ('{where}')"
        rows = [{k for k, _ in hs if k in labels} for hs in places]
        told_of = sum(bool(_alike(label) & named) for label in labels.values() if label)
        apart_rows = len(rows) > 1 and all(rows) and not set.intersection(*rows)
        aside = re.search(r"\b(?:from|than|vs|versus)\b", _fold(part))
        if apart_rows and told_of < 2 and not aside and not turned:
            return "these numbers come from different rows"
        for m in found:
            noun = re.match(r"[\s-]+([a-z]+)", _fold(part[m.end() :]))
            size = abs(float(m.group(0)))
            word = noun.group(1) if noun and size == int(size) else ""
            measure = next((row for row in _SAME_STAT if word in row and "ahead" not in row), None)
            if measure and homes.get(size) and not any(measure & h for _, h in homes[size]):
                return f"the facts don't count {m.group(0)} in '{word}'"
        since = re.search(r"\bsince\b|\buntil\b", _fold(part))
        windows = _fold(f"{facts.get('claim_scope')} {facts.get('coverage')}")
        placed = since and any(since.group(0) in home for hs in places for _, home in hs)
        if since and not placed and since.group(0) not in windows:
            return f"the facts don't say '{since.group(0)}' of {found[0].group(0)}"
        single = [home for _, home in places[0]] if len(found) == 1 else []
        single = single or [set().union(*(home for hs in places for _, home in hs))]
        if not all(places) or any(words <= home for home in single):
            continue
        astray = min((words - home for home in single), key=len)
        return f"the facts don't put '{', '.join(sorted(astray))}' with {found[0].group(0)}"
    stated = " ".join(str(facts.get(k) or "") for k in ("claim_scope", "title", "subtitle"))
    one_year = any(re.search(r"(?:^|_)(?:season|year)$", k) for k in scalars) or re.fullmatch(
        r"\s*(?:season_)?(?:18|19|20)\d\d\s*", str(facts.get("claim_scope") or "")
    )
    career = re.search(r"career|franchise|all-?_?time", _fold(f"{stated} {' '.join(scalars)}"))
    if re.search(r"\bthis (?:season|year)\b", low) and (career or not one_year):
        return "the facts don't say this number is from one season"
    told = _fold(" ".join(_prose({k: v for k, v in facts.items() if k != "rows"})))
    if m := _LEADS.search(low):
        first = any(e.rank == 1 for _, e in mentions)
        if (
            not first
            and not _LEADS.search(told)
            and not re.search(r"leader|_first", " ".join(scalars))
        ):
            return f"the facts don't say who is first ('{m.group(0)}')"
    for m in _reals(sentence):
        if not _ORDINAL.match(sentence, m.end()) or "percentile" in low:
            continue
        size = abs(float(m.group(0)))
        keys = [k for k, _ in homes.get(size, []) if "rank" in k or "nth" in k]
        if keys and all(_AIMED_AT.search(k) for k in keys) and not _AIMS.search(low):
            return f"{m.group(0)} is a place to reach in the facts, not one held"
    m = _AHEAD.search(low)
    beside = m and any(p > m.end() for p, _ in mentions) and not _standing(sentence, mentions)
    if m and beside and not re.search(r"behind|ahead|lead|trail|back", told):
        return f"no check settles '{m.group(0)}'"
    return None


_MONTHS = tuple(m.lower() for m in calendar.month_name if m)


def _vocabulary(facts: dict[str, Any]) -> set[str]:
    raw = json.dumps(facts, default=str, ensure_ascii=False)
    held = set(re.findall(r"[a-z_']+", _fold(raw)))
    held |= {w for h in held for w in h.split("_")}
    held |= {w.rstrip("s") for w in held}
    held |= {w for h in held if h in _CLUBS for w in _CLUBS[h].split("-")}
    held |= set(re.findall(r"(?:left|right)-\w+", _fold(raw)))
    held |= {full for full in _MONTHS if held & {full[:3], full[:4]}}
    held |= {"pct"} if "%" in raw else set()
    held |= {"petco", "home"} if re.search(r"\bhome\b|home_(?!r)", _fold(raw)) else set()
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
        sentence = _digits_for_counts(_digits_for_places(_years_for_seasons(stated, data)))
        # The "home" in "away from home" must not name the home row.
        sentence = re.sub(r"\b([Aa])way from home\b", r"\1way from Petco", sentence)
        sentence = re.sub(r"\b([Hh])ome runs?\b", r"\1omers", sentence)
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
        wrong = wrong or _crossed_measure(sentence, data) or _other_row(sentence, data)
        here = _mentions(sentence, entities)
        settles = _compare_sides(sentence, data) or _standing(sentence, here)
        if settles and not settles[0]:
            wrong = wrong or settles[1]
        if wrong and (m := _DENIES.search(_fold(sentence))):
            # "He didn't hit .362 on the road" is true because .362 is not his road figure.
            out.append(Claim(stated, UNVERIFIED, f"no check covers a denial ('{m.group(0)}')"))
            continue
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
                for w in (
                    x.rstrip("'") for x in re.findall(r"(?<![a-z\d'])[a-z][a-z']+", _fold(sentence))
                )
                if w not in _NEUTRAL
                and not (checked and re.fullmatch(rf"{_UP}|{_DOWN}", w))
                and w not in vocabulary
                and w.rstrip("s") not in vocabulary
                and re.sub(r"(?:'s|s|ed|ing)$", "", w) not in vocabulary
                and w not in _WORDS
            }
        )
        bound = bound or _told_result(sentence, data)
        open_claim = None if settles else _unchecked(sentence, data, here)
        bound = bound or settles is not None
        if loose or open_claim or not bound:
            why = (
                f"nothing in the facts speaks to: {', '.join(loose)}"
                if loose
                else open_claim or "no fact bound"
            )
            out.append(Claim(stated, UNVERIFIED, why))
        elif gap := _unearned(sentence, data, here, said):
            out.append(Claim(stated, *gap))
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
