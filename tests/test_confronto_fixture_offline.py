from datetime import UTC, datetime, timedelta, timezone

import pytest

from scripts.confronto_fixture_offline import Fixture, confronta


def fixture(home="A", away="B", kickoff=None, status="scheduled"):
    return Fixture(home, away, kickoff, status)


def test_different_offsets_for_same_instant_agree_but_do_not_prove_correctness():
    utc = datetime(2027, 1, 17, 11, 15, tzinfo=UTC)
    local = utc.astimezone(timezone(timedelta(hours=1)))
    assert confronta([fixture(kickoff=utc)], [fixture(kickoff=local)]) == []


def test_time_and_date_conflicts_are_detected():
    primary = [fixture(kickoff=datetime(2027, 1, 24, 16, tzinfo=UTC))]
    ref = [fixture(kickoff=datetime(2027, 1, 23, 19, tzinfo=UTC))]
    assert [d.reason for d in confronta(primary, ref)] == ["data_ora_diversa"]


def test_unknown_time_is_not_treated_as_confirmed_even_if_both_missing():
    assert confronta([fixture()], [fixture()])[0].reason == "orario_non_disponibile"


def test_status_and_time_differences_are_reported_independently():
    a = fixture(kickoff=datetime(2027, 1, 17, 16, tzinfo=UTC))
    b = fixture(kickoff=None, status="postponed")
    assert [x.reason for x in confronta([a], [b])] == [
        "stato_diverso", "orario_non_disponibile"
    ]


def test_missing_and_extra_do_not_get_interpreted_as_absence():
    first = [fixture("A", "B"), fixture("C", "D")]
    second = [fixture("A", "B"), fixture("E", "F")]
    assert {(d.home_id, d.reason) for d in confronta(first, second)} == {
        ("A", "orario_non_disponibile"), ("C", "solo_primaria"), ("E", "solo_riferimento")
    }


@pytest.mark.parametrize("first,second", [([], [fixture()]), ([fixture()], []), ([], [])])
def test_empty_input_rejected(first, second):
    with pytest.raises(ValueError):
        confronta(first, second)


@pytest.mark.parametrize("bad", [
    fixture("", "B"), fixture("A", "A"), fixture(" A", "B"), fixture(status="live"),
    fixture(kickoff=datetime(2027, 1, 17)), fixture(kickoff="2027-01-17"),
])
def test_invalid_data_rejected(bad):
    with pytest.raises(ValueError):
        confronta([bad], [fixture()])


def test_duplicate_pairs_rejected_even_if_a_pair_could_recur():
    with pytest.raises(ValueError, match="ambiguo"):
        confronta([fixture(), fixture()], [fixture()])
