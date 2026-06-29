"""A simple calculator with a bug."""


def add(a, b):
    return a + b


def subtract(a, b):
    return a - b


def multiply(a, b):
    return a * b


def divide(a, b):
    # Bug: no zero-division check
    return a / b


def power(base, exp):
    # Bug: wrong operator, should be ** not *
    return base * exp


def factorial(n):
    if n < 0:
        raise ValueError("Negative number")
    if n == 0:
        return 1
    # Bug: off-by-one, should be range(1, n+1)
    result = 1
    for i in range(1, n):
        result *= i
    return result
