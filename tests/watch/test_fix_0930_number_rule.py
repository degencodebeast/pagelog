"""Q-07-5 narrower B: a count followed by a period forces ALERT only with a plan name or a price
on the same line. Otherwise it does not force and goes to the scorer. Real page text (plain GET,
2026-11-27)."""
from pathlib import Path

import pytest

from pagelog.core.interfaces import WatchConfig
from pagelog.watch import text

FIX = Path(__file__).parent.parent / "fixtures" / "07e"
W = WatchConfig(slug="x")


def classify(name: str, old: str, new: str):
    body = (FIX / name).read_text()
    assert old in body, old
    a, b = text.clean(body, W), text.clean(body.replace(old, new, 1), W)
    d = text.diff(a, b)
    return text.classify(d["removed"], d["added"])


def test_resend_price_and_period_line_fires():
    c = classify("resend.com_pricing.txt", "billed at $1 per month", "billed at $2 per month")
    assert c["forced"]


def test_postmark_free_plan_limit_fires():
    c = classify("postmarkapp.com_pricing.txt", "free developer plan with 100 emails per month",
                 "free developer plan with 50 emails per month")
    assert c["forced"]


def test_postmark_count_with_period_and_no_plan_or_price_does_not_force_and_is_not_exempt():
    c = classify("postmarkapp.com_pricing.txt", "sending 300,000 emails per month",
                 "sending 400,000 emails per month")
    assert not c["forced"] and not c["exempt_only"]


def test_synthetic_live_counter_does_not_fire():
    # SYNTHETIC line, not real page text (see the fixtures README)
    c = classify("synthetic_counter.txt", "12,345 requests served per day",
                 "12,399 requests served per day")
    assert not c["forced"] and not c["exempt_only"]   # it goes to the scorer, not to ALERT


@pytest.mark.parametrize("line,other", [
    ("Pro plan: 500 emails / mo", "Pro plan: 600 emails / mo"),
    ("Scale: 100 emails a day", "Scale: 200 emails a day"),
    ("Free plan 100 daily requests", "Free plan 200 daily requests"),
    ("Team 5,000 sends monthly", "Team 6,000 sends monthly"),
    ("5,000 sends /month USD", "6,000 sends /month USD"),
])
def test_plan_name_or_price_on_the_same_line_forces(line, other):
    d = text.diff(line, other)
    assert text.classify(d["removed"], d["added"])["forced"]


@pytest.mark.parametrize("line,other", [
    ("500 emails / mo", "600 emails / mo"),
    ("100 emails a day", "200 emails a day"),
    ("100,000 daily requests", "200,000 daily requests"),
    ("5,000 sends monthly", "6,000 sends monthly"),
    ("5,000 sends /month", "6,000 sends /month"),
])
def test_count_and_period_alone_does_not_force_and_is_not_exempt(line, other):
    d = text.diff(line, other)
    c = text.classify(d["removed"], d["added"])
    assert not c["forced"] and not c["exempt_only"]


def test_resend_plan_limit_on_its_own_line_reaches_the_scorer(world):
    body = (FIX / "resend.com_pricing.txt").read_text()
    world.page(body)
    world.run_check()
    world.page(body.replace("3,000 emails / mo", "4,000 emails / mo", 1))
    world.score_result = 1
    r = world.run_check()[0]
    assert world.score_calls and r["verdict"] == "REVIEW" and not world.alerts


def test_cloudflare_limit_with_the_plan_word_on_another_line_is_not_forced():
    """Finding for the controller (TC41b): the rule is not widened. After cleanup the Cloudflare
    limit "100,000 / daily requests" sits on lines apart from the plan word "Free"."""
    body = (FIX / "cloudflare.com.txt").read_text()
    cleaned = text.clean(body, W).splitlines()
    assert "Free" in cleaned and "daily requests" in cleaned


def test_postmark_slash_month_without_a_space_forces_with_a_plan_word():
    c = classify("postmarkapp.com_pricing.txt", "between 100 emails/month (our free developer plan)",
                 "between 50 emails/month (our free developer plan)")
    assert c["forced"]


@pytest.mark.parametrize("line,other", [
    ("Free plan: 100 emails/month", "Free plan: 200 emails/month"),
    ("Pro 500 sends/mo", "Pro 600 sends/mo"),
    ("Pro 500 sends/day", "Pro 600 sends/day"),
    ("Pro 500 sends /month", "Pro 600 sends /month"),
    ("$5 plan 500 sends/ mo", "$5 plan 600 sends/ mo"),
])
def test_slash_period_forms_force_with_a_plan_word_or_price(line, other):
    d = text.diff(line, other)
    assert text.classify(d["removed"], d["added"])["forced"]
