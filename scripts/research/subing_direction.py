"""Completed-bar direction for reviewing Su Bing charts. Never a trade or fill decision."""
from decimal import Decimal, InvalidOperation


def _price(value):
    if not isinstance(value, (str, Decimal, int)) or isinstance(value, bool):
        raise ValueError("DIRECTION_PRICE")
    try:
        price = Decimal(value)
    except InvalidOperation:
        raise ValueError("DIRECTION_PRICE") from None
    if not price.is_finite() or price <= 0:
        raise ValueError("DIRECTION_PRICE")
    return price


def direction(side, close, ema):
    """Compare exact local values. A touch cannot authorize either side."""
    if side not in ("LONG", "SHORT"):
        raise ValueError("DIRECTION_SIDE")
    price, line = _price(close), _price(ema)
    if price == line:
        return "ON_LINE"
    return "ALIGNED" if (price > line) == (side == "LONG") else "OPPOSITE"


def entry_view(card):
    """Route a verified CROSS card using only the displayed prefix, without model or owner labels."""
    previous, current = card["candles"][-2:]
    side = card["side"]
    position = direction(side, current["close"], current["ema"])
    slope = direction(side, current["ema"], previous["ema"])
    cross = "MACD 金叉" if side == "LONG" else "MACD 死叉"
    if position == "OPPOSITE":
        reason = "本级均线下，不做多" if side == "LONG" else "本级均线上，不做空"
    elif position == "ON_LINE":
        reason = "收盘贴在本级均线上，方向未确认"
    elif slope != "ALIGNED":
        reason = "本级均线斜率未同向"
    elif direction(side, previous["close"], previous["ema"]) != "ALIGNED":
        reason = "本根刚收至均线上方" if side == "LONG" else "本根刚收至均线下方"
    else:
        reason = "本级均线上方，均线向上" if side == "LONG" else "本级均线下方，均线向下"
    return dict(cross=cross, position=position, slope=slope, reason=reason,
                eligible=position == slope == "ALIGNED")
