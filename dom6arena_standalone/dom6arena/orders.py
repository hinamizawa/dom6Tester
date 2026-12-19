"""Pair pending orders with a processed turn, without archiving orders."""

from . import research, savecrc


def read_orders(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def orders_match(raw, orders):
    return (len(raw) >= 30 and len(orders) >= 32 and raw.startswith(research.TURN_MAGIC)
            and orders[:6] == raw[:6] and orders[10:18] == raw[10:18]
            and orders[18:22] == bytes(4) and orders[22:30] == raw[22:30]
            and savecrc.fix(orders) == orders)


def paired_orders(turn, raw, read=read_orders):
    paired = turn.with_suffix(".2h")
    if paired.is_symlink():
        return None, True
    orders = read(paired)
    if orders is not None and not orders_match(raw, orders):
        return None, True
    return orders, False
