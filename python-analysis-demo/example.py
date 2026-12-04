def calculate_total(prices):
    total = 0
    unused_var = 90

    for price in prices:
        total = total + price

    return total


def check_age(age):
    if age > 18:
        return True
    else:
        return False


print(calculate_total([10, 20, 30]))
print(check_age(25))
