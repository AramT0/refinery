from example import calculate_total, check_age


def test_calculate_total():
    assert calculate_total([10, 20, 30]) == 60


def test_check_age():
    assert check_age(25) is True
    assert check_age(15) is False

def test_calculate_total_empty():
    assert calculate_total([]) == 0


def test_calculate_total_negative():
    assert calculate_total([10, -5, 20]) == 25


def test_check_age_boundary():
    assert check_age(18) is False
    assert check_age(19) is True
    assert check_age(17) is False

