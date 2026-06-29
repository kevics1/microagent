"""Tests for the calculator — some will fail due to bugs."""

from main import add, subtract, multiply, divide, power, factorial


def test_add():
    assert add(2, 3) == 5
    assert add(-1, 1) == 0


def test_subtract():
    assert subtract(5, 3) == 2


def test_multiply():
    assert multiply(3, 4) == 12


def test_divide():
    assert divide(10, 2) == 5.0
    # This should not crash:
    try:
        divide(1, 0)
        assert False, "Should have raised ZeroDivisionError or returned None"
    except ZeroDivisionError:
        pass  # Bug: currently crashes instead of handling gracefully


def test_power():
    assert power(2, 3) == 8  # Bug: returns 6 instead of 8
    assert power(3, 2) == 9  # Bug: returns 6 instead of 9


def test_factorial():
    assert factorial(0) == 1
    assert factorial(1) == 1
    assert factorial(5) == 120  # Bug: returns 24 instead of 120


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
