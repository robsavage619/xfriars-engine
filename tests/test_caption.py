"""Tests for engagement-aware captions — built for how X ranks, audited for demotions."""

from __future__ import annotations

from datetime import date

from padres_analytics.caption import build_caption, caption_audit, first_reply, reply_hook
from padres_analytics.detect.angles import Stat, StoryAngle


def _angle(key: str, direction: str = "down", stats: list[Stat] | None = None) -> StoryAngle:
    return StoryAngle(
        key=key,
        subject="Gavin Sheets",
        title="HIT A WALL",
        headline="Gavin Sheets has cooled hard — 176 points of on-base off his prior form.",
        thesis="t",
        direction=direction,
        effect=176,
        reliability=0.9,
        interest=1.0,
        confidence="high",
        as_of=date(2026, 6, 20),
        stats=stats or [Stat("chg_recent", 0.267, "woba", "recent OBP", 60, shown=False)],
    )


def test_post_leads_with_hook_and_asks_when_there_is_an_argument() -> None:
    """The main post opens with the verdict and asks a real question when the angle has one."""
    cap = build_caption(_angle("change"))
    assert cap.startswith("Gavin Sheets has cooled hard")  # line-1 hook
    assert cap.endswith("?") and "confidence" not in cap  # question last, no tag
    assert "http" not in cap  # no link in the post


def test_reply_hook_is_direction_aware() -> None:
    """A debate question matches the story's claim and direction."""
    assert "adjusted" in (reply_hook(_angle("change", "down")) or "").lower()
    assert "cools" in (reply_hook(_angle("change", "up")) or "").lower()
    assert (reply_hook(_angle("pitcher_luck")) or "").endswith("?")


def test_an_angle_with_no_real_argument_gets_no_question() -> None:
    """A question is allowed, never required: no generic prompt fills the gap."""
    angle = _angle("power_outlier")
    assert reply_hook(angle) is None
    cap = build_caption(angle)
    assert "?" not in cap and "confidence" not in cap
    assert not any("reply hook" in w or "question" in w for w in caption_audit(cap))


def test_first_reply_carries_the_gloss_and_link_slot() -> None:
    """The gloss + link live in the author's first reply, not the post."""
    reply = first_reply(_angle("change"))
    assert reply is not None
    assert "on-base percentage is" in reply  # the casual gloss
    assert "methodology" in reply.lower()  # where the link goes
    # an angle with no glossable stat has no required reply
    assert first_reply(_angle("change", stats=[Stat("x", 1, "count", "x", 0)])) is None


def test_audit_flags_what_x_demotes() -> None:
    """The lint catches links, hashtag spam, engagement-bait, AI-tells, and length."""
    assert any("link" in w for w in caption_audit("Big news https://x.com/foo is it real?"))
    assert any("hashtag" in w for w in caption_audit("Hot take? #mlb #padres #sd"))
    assert any("bait" in w for w in caption_audit("He's cooling. Like if you agree?"))
    assert any("AI-tell" in w for w in caption_audit("Let's delve into it. Real or not?"))
    assert not caption_audit("He has cooled hard. The league has not adjusted.")
    assert any("over" in w for w in caption_audit("x " * 200 + "?"))


def test_audit_passes_a_clean_post() -> None:
    """A tight, question-ending, link-free post has nothing to flag."""
    assert caption_audit(build_caption(_angle("change"))) == []


def test_tells_and_limits_come_from_voice_md() -> None:
    """The audit reads VOICE.md, so a tweet-list tell and #Padres are flagged."""
    assert any("buckle up" in w for w in caption_audit("Buckle up. He is hot."))
    assert any("#Padres" in w for w in caption_audit("He is hot. #Padres"))
    assert any("emoji" in w for w in caption_audit("Hot \U0001f525\U0001f525"))
    assert not caption_audit("He has cooled hard.")
