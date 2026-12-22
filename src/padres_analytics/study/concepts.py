"""What a research question is about, read from its wording by a fixed list, no model."""

from __future__ import annotations

import re
from typing import Any

PARTS = {
    "exposure": ("intervention",),
    "comparison": ("comparison",),
    "population": ("population",),
    "outcome": ("outcome",),
}
# Phrase -> what it means. A narrower idea also carries its parent, so "wOBA" matches "hitting".
_PHRASES = (
    (r"mean absolute error|average (miss|error)|\bmae\b|how far off|accura\w+|closer to|error",
     "error"),
    (r"(expected|est) ?(woba|weighted on base( average)?)|\bxwoba\b|est woba"
     r"|(contact|batted ball) quality|quality of (contact|the contact)|(how|what) .{0,20}"
     r"(contact|swings?) (deserved|should)|deserved (results|hitting)", "expected_woba"),
    (r"\bwoba\b|weighted on base( average)?", "woba hitting"),
    (r"\bops\b|on base plus slugging", "ops hitting"),
    (r"\bwrc\b", "wrc hitting"),
    (r"\bobp\b|on base (percentage|rate)|reach(ing|es)? base", "obp hitting"),
    (r"\bslg\b|slugging|isolated power|\biso\b", "slugging hitting"),
    (r"batting average|\bavg\b|\bbabip\b", "average_stat hitting"),
    (r"home runs?|homers?|\bhr\b", "home_runs hitting"),
    (r"\bwar\b|wins above replacement|overall value|total value", "war"),
    (r"\bera\b|earned run\w*|runs allowed", "runs_allowed"),
    (r"\bfip\b|fielding independent", "fip"),
    (r"run differential|runs scored minus", "run_differential"),
    (r"win(s|ning)?( percentage| pct| rate)?\b|team record|standings", "team_wins"),
    (r"plate appearances|\bpas?\b|at bats|playing time|trips to the plate|how (much|often) .{0,12}"
     r"(play\w*|bat\w*|appear\w*)|lineup time|times at bat|volume of work",
     "playing_time"),
    (r"innings( pitched)?|\bip\b|workload", "innings"),
    (r"track records?|histor(y|ies|ical)( rank| score)?|(past|prior|previous|earlier|multi|three"
     r"|last (few|two|three)) ?(years?|seasons?)( results| numbers)?|past (results"
     r"|performance|hitting|production)|career (numbers|line|norms?|marks?|results)"
     r"|established level|3 2 1", "track_record"),
    (r"rebound\w*|bounc\w+ ?back|recover\w*|return\w* to form|turn\w* it around|comeback",
     "rebound"),
    (r"(below|under) (the )?(league )?(average|mean|par)|below average|slump\w*|struggl\w*"
     r"|poor(ly)?|down (year|season)|subpar|underperform\w*|bad (year|season)|cold (bats?|hitters?)"
     r"|off year",
     "poor_season"),
    (r"(above|over|beat\w*|better than|exceed\w*|topp?\w*) (the )?(\d+ )?(pa weighted )?(league )?"
     r"(average|mean)|above average", "good_season"),
    (r"left hand\w*|lefty|lefties|\blh[bp]\b|southpaws?", "left_handed"),
    (r"right hand\w*|right(y|ies)\b|\brh[bp]\b", "right_handed"),
    (r"platoon\w*|(opposite|same) (hand\w*|side)", "platoon"),
    (r"relie(f|vers?)|bullpens?|closers?|setup (man|men)", "relievers pitchers"),
    (r"starters?|starting pitch\w+|rotation|starting staff", "starters pitchers"),
    (r"pitchers?|\barms?\b|hurlers?|moundsm[ae]n", "pitchers"),
    (r"hitters?|batters?|\bbats\b|position players?|sluggers?|lineup regulars?", "hitters"),
    (r"hitting|batting\b|offen[sc]\w+|production|at the plate", "hitting"),
    (r"pitch(ed|ing)\b", "pitching"),
    (r"catchers?|backstops?", "catchers"),
    (r"prospects?|minor leagu\w+|farm|triple a|double a|minors", "minors"),
    (r"rookies?|debut\w*|first year players?", "rookies"),
    (r"padres|san diego", "padres"),
    (r"injured lists?|disabled lists?|\bil\b|injur\w+|hurt|sidelined|gets? sick", "injured_list"),
    (r"recall\w*|call\w* ?ups?|(bring|brings|brought|bringing) up|fill ins?|replacements?"
     r"|substitutes?|promot\w+|stand ins?", "call_up"),
    (r"extend\w*|extension|contracts?|sign(ed|ing|s)?\b|free agen\w+", "contract"),
    (r"trad(e|es|ed|ing)|deadline|acquir\w+|deals? for", "trade"),
    (r"draft\w*|first round\w*", "draft"),
    (r"bat speed|swing speed", "bat_speed"),
    (r"velocit\w+|\bvelo\b|fastball speed|throws? harder|harder fastballs?", "velocity"),
    (r"\bspin( rate)?|pitch movement|late break", "spin"),
    (r"pitch (mix|usage|selection)|arsenal|repertoire", "pitch_mix"),
    (r"chas\w+|swings? (at pitches )?(outside|out of) the (strike )?zone|plate discipline"
     r"|bad pitches", "chase"),
    (r"whiff\w*|swing and miss\w*|strikeouts?|\bk( rate| pct)?\b|punch ?outs?", "strikeouts"),
    (r"\bwalks?\b|walk rate|bases on balls|free passes|\bbb\b", "walks"),
    (r"barrel\w*|hard hit\w*|exit velo\w*|hits? the ball hard", "hard_contact"),
    (r"launch angle|fly ?balls?|ground ?balls?|elevat\w+", "launch_angle"),
    (r"sprint( speed)?|foot speed|steals?|stolen bases?|base ?running", "running"),
    (r"defen[sc]\w*|fielding|glove\w*|outs above average|\boaa\b|framing", "defense"),
    (r"rest(ed)?( days?)?\b|days? (off|between)|back to back|fatigue\w*|tired", "rest"),
    (r"travel\w*|time zones?|road trips?|flights?", "travel"),
    (r"ballparks?|stadiums?|park factors?|petco( park)?|home field|altitude", "park"),
    (r"weather|temperature|heat|wind|humid\w+", "weather"),
    (r"times? through the order|third time|see(ing|s)? (him|a pitcher) again", "times_through"),
    (r"manag(er|ers|ing)|skipper|hitting coach\w*|coach\w*", "coaching"),
    (r"\bages?\b|aging|older|younger|birthday|veterans?", "age"),
    (r"salar\w+|payroll|pay\b|paid|dollars?|cost", "money"),
    (r"runners? (on|in scoring position)|\brisp\b|clutch|high leverage", "clutch"),
    (r"first half|second half|all star break", "season_half"),
    (r"lineup (spot|position|order)|batting order|leadoff|bat\w* (first|second|third|fourth)",
     "lineup_spot"),
)  # fmt: skip
_LEXICON = [(re.compile(p), tuple(c.split())) for p, c in _PHRASES]
_WINDOWS = (
    (r"\b(30|thirty) days?|(one|a|the next|next|following|1) month|four weeks", "month"),
    (r"(two|three|four|five|\d+) (years|seasons)", "years"),
    (r"rest of (the |this )?(season|year)|remain\w+ (season|year|games)", "rest_of_season"),
    (
        r"next (season|year)|(following|coming|upcoming) (season|year)|(season|year) after"
        r"|\d{4} (regular )?season|(this|the|one|a|single) (season|year)",
        "season",
    ),
    (r"next (game|start|outing|day)|following (game|start|outing|day)", "next_game"),
    (r"(a|one|next|following) week|(7|seven) days", "week"),
)
_WINDOW_LEXICON = [(re.compile(p), c) for p, c in _WINDOWS]
_FILLER = frozenset(
    """
    a about above after again against all alone also am among an and another any are as at be
    because been before being below best better between both but by can come comes could day days
    did do does doing done down each eligible every few first for freeze from frozen game games
    get gets give given go goes going good group had has have having he her high higher him his
    how i if in instead into is it its just keep kind last later least less level like list long
    look looking low lower made main major majors make makes many may mean measure measured mlb
    more most much must need never new next no not now number numbers of off on once one only or
    order other others our out over own per pick picked picking player players point points put
    rank ranked ranking rate rather regressed regular rest right rule run same score screen season
    seasons second see select selected selection shall she should show simple simply since single
    so some sort sorted sorting still such take tell test than that the their them then there
    these they thing third this those three through time to together top total two under until up
    us use used uses using very was way we well were what when where whether which while who whole
    whose why will with within without work worth would year years yet you actually available
    whoever else forecast forecasts predict predicts predicting prediction project projected
    projecting actual choose chose combine combined combination plus based raw league leagues
    baseball club clubs team teams anyone everyone minimum follow following result results
    statistic statistics stat stats read reads tells better worse
    """.split()  # noqa: SIM905
)
# Opposites the lists above flatten: naming one end is a different question from the other.
_POLES = tuple(
    (axis, re.compile(rf"\b({low})\b"), re.compile(rf"\b({high})\b"))
    for axis, low, high in (
        ("age", "young|younger|youngest|new|rookies?", "old|older|oldest|aging|veterans?"),
        ("amount", "low|lower|lowest|less|least|few|fewer|short|shorter|slow|slower|weak",
         "high|higher|highest|more|most|long|longer|fast|faster|strong|hard|harder"),
        ("direction", "decreas\\w*|declin\\w*|drop\\w*|fall\\w*|los\\w+|down",
         "increas\\w*|improv\\w*|ris\\w+|gain\\w*|up"),
        ("half", "first half|early|april|may", "second half|late|august|september"),
        ("place", "away|road", "home"),
    )
)  # fmt: skip
# Who is studied rather than what is tested; may be said in any part of a question.
_SUBJECT = frozenset(
    (
        "hitters",
        "pitchers",
        "relievers",
        "starters",
        "catchers",
        "minors",
        "rookies",
        "padres",
        "poor_season",
    )
)
_ASIDE = re.compile(r"\([^)]*\)|[^.;:]*\b(not|never|excluded|left out)\b[^.;:]*")


def _clean(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"['\u2019]s\b", "", text.lower())).strip()


def concepts(text: str) -> frozenset[str]:
    """Baseball ideas named in ``text``; words the list does not know are kept as ``~word``.

    Asides and clauses that say what is not used are dropped, unless nothing else is left.
    """
    left, found = _clean(_ASIDE.sub(" ", text.lower())) or _clean(text), set[str]()
    for pattern, names in _LEXICON:
        left, hits = pattern.subn(" ", left)
        if hits:
            found.update(names)
    words = (re.sub(r"(ing|ed|es|s)$", "", w) for w in left.split() if w not in _FILLER)
    return frozenset(found | {f"~{w}" for w in words if w and not w[0].isdigit()})


def window(q: dict[str, Any]) -> tuple[frozenset[str], frozenset[str]]:
    """Length of the outcome window and the seasons the question names."""
    text = _clean(str(q.get("horizon") or ""))
    kinds = set[str]()
    for pattern, name in _WINDOW_LEXICON:
        text, hits = pattern.subn(" ", text)
        if hits:
            kinds.add(name)
    whole = " ".join(str(q.get(k) or "") for k in ("population", "outcome", "horizon", "cohort"))
    years = set(re.findall(r"\b(?:19|20)\d\d\b", whole))
    for a, b in re.findall(r"\b((?:19|20)\d\d)\s*(?:to|through|-|–)\s*((?:19|20)\d\d)\b", whole):  # noqa: RUF001
        years.update(str(y) for y in range(int(a), int(b) + 1))
    return frozenset(kinds or set(text.split())), frozenset(years)


def signature(q: dict[str, Any]) -> dict[str, frozenset[str]]:
    """The ideas in each part of a question; the window is read separately by :func:`window`."""
    return {
        part: concepts(" ".join(str(q.get(f) or "") for f in cols)) for part, cols in PARTS.items()
    }


def _opposed(new: dict[str, Any], old: dict[str, Any]) -> dict[str, frozenset[str]]:
    """Per part, the axes on which the two questions name opposite ends only."""
    out: dict[str, set[str]] = {}
    for part, columns in (
        ("exposure", ("intervention", "comparison")),
        ("population", ("population",)),
        ("outcome", ("outcome",)),
    ):
        a, b = (_clean(" ".join(str(q.get(c) or "") for c in columns)) for q in (new, old))
        for axis, low, high in _POLES:
            ends = [(bool(low.search(t)), bool(high.search(t))) for t in (a, b)]
            if sorted(ends) == [(False, True), (True, False)]:
                out.setdefault(part, set()).add(f"opposite {axis}")
    return {part: frozenset(axes) for part, axes in out.items()}


def _known(ideas: frozenset[str]) -> frozenset[str]:
    return frozenset(i for i in ideas if not i.startswith("~"))


def _overlap(a: frozenset[str], b: frozenset[str]) -> float:
    """Share of the shorter list found in the longer; unknown words only count when alone."""
    ka, kb = _known(a), _known(b)
    if ka and kb:
        return len(ka & kb) / min(len(ka), len(kb))
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def closeness(a: dict[str, Any], b: dict[str, Any]) -> float:
    """0 to 1: how much of the shorter question sits inside the other, either way round."""
    x, y = signature(a), signature(b)
    context = (
        _overlap(x["population"], y["population"]) + _overlap(x["outcome"], y["outcome"])
    ) / 2

    def arms(p: str, q: str) -> float:
        pairs = ((x["exposure"], y[p]), (x["comparison"], y[q]))
        return sum(_overlap(a - _SUBJECT or a, b - _SUBJECT or b) for a, b in pairs) / 2

    return (context + max(arms("exposure", "comparison"), arms("comparison", "exposure"))) / 2


def differences(new: dict[str, Any], old: dict[str, Any]) -> dict[str, frozenset[str]]:
    """Per part, the ideas only one of the two names. Unknown words count when ``new`` adds them."""
    x, y = signature(new), signature(old)
    everywhere = {"new": frozenset().union(*x.values()), "old": frozenset().union(*y.values())}

    def gap(part: str, a: dict[str, frozenset[str]], b: dict[str, frozenset[str]], side: str):
        seen = b["exposure"] | b["comparison"] if part in ("exposure", "comparison") else b[part]
        return a[part] - seen - (everywhere[side] & _SUBJECT)

    out = {p: gap(p, x, y, "old") | _known(gap(p, y, x, "new")) for p in PARTS}
    for part, axes in _opposed(new, old).items():
        out[part] |= axes
    out["window"] = window(new)[0] ^ window(old)[0]
    return {p: v for p, v in out.items() if v}


def ruled_out(new: dict[str, Any], old: dict[str, Any]) -> bool:
    """True when ideas the list does know put the two apart: another outcome or another subject.

    A part with a word the list does not know settles nothing, because that word may be the
    other question's idea said differently.
    """
    x, y = signature(new), signature(old)
    for part in ("outcome", "population", "exposure"):
        a, b = x[part], y[part]
        if part == "exposure":
            a, b = a | x["comparison"], b | y["comparison"]
        if a and b and a == _known(a) and _known(b) and not a & b:
            return True
    return False


def words(*texts: Any) -> frozenset[str]:
    """Every idea and unlisted word in ``texts``, for ranking filed questions by likeness."""
    return concepts(" ".join(str(t or "") for t in texts))


def adds_nothing(new: dict[str, Any], old: dict[str, Any]) -> bool:
    """True when every known idea and the window length in ``new`` is already in ``old``."""
    x, y = signature(new), signature(old)
    arms = y["exposure"] | y["comparison"]
    seen = {**y, "exposure": arms, "comparison": arms}
    subject = frozenset().union(*y.values()) & _SUBJECT
    return (
        window(new)[0] <= window(old)[0]
        and not _opposed(new, old)
        and not any(_known(x[p] - seen[p] - subject) for p in PARTS)
    )
