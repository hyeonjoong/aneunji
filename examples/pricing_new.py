"""Invented example, after an agent changed it."""

RATES = {"basic": 0, "silver": 5, "gold": 10}


def discount(price: int, level: str) -> int:
    """Price after the discount for a customer level."""
    if price < 0:
        raise ValueError("price must not be negative")
    rate = RATES.get(level, 0)
    if price >= 100:
        rate += 5
    return price - price * rate // 100


def shipping(weight: float, express: bool = False) -> int:
    cost = 3 if weight < 2 else 7
    return cost * 2 if express else cost


def initials(name: str) -> str:
    return "".join(part[0].upper() for part in name.split())


def total(prices: list[int], level: str) -> int:
    return sum(discount(p, level) for p in prices)


def label(name: str, weight: float) -> str:
    return f"{initials(name)} {shipping(weight)}"
