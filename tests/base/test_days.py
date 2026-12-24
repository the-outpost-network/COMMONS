"""Days in the member's own words."""

from datetime import date

import pytest

from app.base.days import read_day

WEDNESDAY = date(2026, 6, 10)


@pytest.mark.parametrize(
    ("said", "day"),
    [
        ("today", 10),
        ("tomorrow", 11),
        ("yesterday", 9),
        ("friday", 12),
        ("Friday", 12),
        ("on fri", 12),
        ("this  saturday", 13),
        ("wednesday", 10),
        ("monday", 15),
        ("monday next week", 15),
        ("Friday, next week", 19),
        ("next week on sunday", 21),
        ("2026-06-30", 30),
    ],
)
def test_reads_the_day_the_member_means(said, day):
    assert read_day(said, WEDNESDAY) == date(2026, 6, day)


def test_what_has_happened_was_the_last_such_day():
    assert read_day("monday", WEDNESDAY, over=True) == date(2026, 6, 8)
    assert read_day("wednesday", WEDNESDAY, over=True) == WEDNESDAY


def test_next_friday_could_be_two_days():
    with pytest.raises(ValueError, match="Friday 12 June, 2026-06-12 or Friday 19 June"):
        read_day("next friday", WEDNESDAY)


@pytest.mark.parametrize("said", ["", "soon", "2026-02-30", "the friday after", "10"])
def test_other_words_are_no_day(said):
    with pytest.raises(ValueError, match="is not a day"):
        read_day(said, WEDNESDAY)
