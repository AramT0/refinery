from validation import validate_test_code


def test_function_based():
    test_code = """
def test_add():
    assert 1 + 2 == 3
"""
    assert validate_test_code(test_code) is True


def test_class_based():
    test_code = """
class TestCalculator:
    def test_add(self):
        assert 1 + 2 == 3
"""
    assert validate_test_code(test_code) is True


def test_no_test_functions():
    test_code = """
def add(a, b):
    return a + b
"""
    assert validate_test_code(test_code) is False


def test_invalid_syntax():
    test_code = """
def test_add()
    assert 1 + 2 == 3
"""
    assert validate_test_code(test_code) is False


def test_nested_function():
    test_code = """
def outer():
    def test_add():
        assert 1 + 2 == 3
"""
    assert validate_test_code(test_code) is False


def test_invalid_class_name():
    test_code = """
class Calculator:
    def test_add(self):
        assert 1 + 2 == 3
"""
    assert validate_test_code(test_code) is False