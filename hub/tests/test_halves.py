import pytest

from tests.halves import parse, part_of


def test_a_test_keeps_its_share_whatever_its_parameters() -> None:
    plain = part_of("tests/test_a.py::test_one", 2)
    assert part_of("tests/test_a.py::test_one[x-1]", 2) == plain
    assert part_of("tests/test_a.py::test_one[a[b]]", 2) == plain


def test_the_shares_are_about_equal() -> None:
    first = sum(part_of(f"tests/test_{i % 40}.py::test_{i}", 2) == 1 for i in range(2000))
    assert 900 < first < 1100


@pytest.mark.parametrize("value", ["", "1", "0/2", "3/2", "1/0", "a/b", "1/2/3", " 1/2"])
def test_a_share_that_does_not_exist_is_refused(value: str) -> None:
    with pytest.raises(ValueError, match="expected a share"):
        parse(value)
