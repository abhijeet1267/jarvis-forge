"""Deterministic conversions, math, currency, and time/date delta engine (G3).

Runs on the ``risk == 0`` fast path before any LLM call so deterministic
calculations execute in sub-second time with exact ``Decimal`` precision and
zero model latency. Never uses ``eval()`` or ``exec()``.
"""

from __future__ import annotations

import ast
import operator
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Callable, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

__all__ = ["DeterministicResult", "try_deterministic"]

# Reference FX table (USD base) used when offline or when live network lookup is
# unavailable. Always labelled `cached` with its explicit reference timestamp so
# exchange rates are never misrepresented as live market quotes. Beyond 7 days,
# cached rates are refused with an explicit staleness warning rather than quoted
# as a bare number.
_CACHED_FX_TIMESTAMP = "2026-12-01T00:00:00Z"
_MAX_FX_AGE_DAYS = 7
_CACHED_FX_PER_USD: Dict[str, Decimal] = {
    "USD": Decimal("1"),
    "INR": Decimal("84.50"),
    "EUR": Decimal("0.95"),
    "GBP": Decimal("0.79"),
    "JPY": Decimal("150.00"),
    "CAD": Decimal("1.40"),
    "AUD": Decimal("1.54"),
    "SGD": Decimal("1.34"),
    "AED": Decimal("3.6725"),
    "CNY": Decimal("7.25"),
    "CHF": Decimal("0.88"),
}

_CURRENCY_ALIASES: Dict[str, str] = {
    "usd": "USD", "dollar": "USD", "dollars": "USD", "us dollar": "USD", "us dollars": "USD", "$": "USD",
    "inr": "INR", "rupee": "INR", "rupees": "INR", "rs": "INR", "₹": "INR",
    "eur": "EUR", "euro": "EUR", "euros": "EUR", "€": "EUR",
    "gbp": "GBP", "pound": "GBP", "pounds": "GBP", "£": "GBP",
    "jpy": "JPY", "yen": "JPY", "¥": "JPY",
    "cad": "CAD", "aud": "AUD", "sgd": "SGD", "aed": "AED", "cny": "CNY", "rmb": "CNY", "chf": "CHF",
}

# Linear unit tables: (category, factor_to_base)
_UNITS: Dict[str, Tuple[str, Decimal]] = {
    # Length (base: meter)
    "mm": ("length", Decimal("0.001")), "millimeter": ("length", Decimal("0.001")), "millimeters": ("length", Decimal("0.001")),
    "cm": ("length", Decimal("0.01")), "centimeter": ("length", Decimal("0.01")), "centimeters": ("length", Decimal("0.01")),
    "m": ("length", Decimal("1")), "meter": ("length", Decimal("1")), "meters": ("length", Decimal("1")), "metre": ("length", Decimal("1")), "metres": ("length", Decimal("1")),
    "km": ("length", Decimal("1000")), "kilometer": ("length", Decimal("1000")), "kilometers": ("length", Decimal("1000")), "kilometre": ("length", Decimal("1000")), "kilometres": ("length", Decimal("1000")),
    "in": ("length", Decimal("0.0254")), "inch": ("length", Decimal("0.0254")), "inches": ("length", Decimal("0.0254")),
    "ft": ("length", Decimal("0.3048")), "foot": ("length", Decimal("0.3048")), "feet": ("length", Decimal("0.3048")),
    "yd": ("length", Decimal("0.9144")), "yard": ("length", Decimal("0.9144")), "yards": ("length", Decimal("0.9144")),
    "mi": ("length", Decimal("1609.344")), "mile": ("length", Decimal("1609.344")), "miles": ("length", Decimal("1609.344")),
    # Weight / mass (base: kilogram)
    "mg": ("weight", Decimal("0.000001")), "milligram": ("weight", Decimal("0.000001")), "milligrams": ("weight", Decimal("0.000001")),
    "g": ("weight", Decimal("0.001")), "gram": ("weight", Decimal("0.001")), "grams": ("weight", Decimal("0.001")),
    "kg": ("weight", Decimal("1")), "kilogram": ("weight", Decimal("1")), "kilograms": ("weight", Decimal("1")), "kilo": ("weight", Decimal("1")), "kilos": ("weight", Decimal("1")),
    "oz": ("weight", Decimal("0.028349523125")), "ounce": ("weight", Decimal("0.028349523125")), "ounces": ("weight", Decimal("0.028349523125")),
    "lb": ("weight", Decimal("0.45359237")), "lbs": ("weight", Decimal("0.45359237")), "pound": ("weight", Decimal("0.45359237")), "pounds": ("weight", Decimal("0.45359237")),
    "ton": ("weight", Decimal("1000")), "tons": ("weight", Decimal("1000")), "tonne": ("weight", Decimal("1000")), "tonnes": ("weight", Decimal("1000")),
    # Area (base: square meter)
    "sqm": ("area", Decimal("1")), "sq m": ("area", Decimal("1")), "m2": ("area", Decimal("1")),
    "sqft": ("area", Decimal("0.09290304")), "sq ft": ("area", Decimal("0.09290304")), "ft2": ("area", Decimal("0.09290304")),
    "acre": ("area", Decimal("4046.8564224")), "acres": ("area", Decimal("4046.8564224")),
    "hectare": ("area", Decimal("10000")), "hectares": ("area", Decimal("10000")), "ha": ("area", Decimal("10000")),
    "sqkm": ("area", Decimal("1000000")), "km2": ("area", Decimal("1000000")),
    # Volume (base: liter)
    "ml": ("volume", Decimal("0.001")), "milliliter": ("volume", Decimal("0.001")), "milliliters": ("volume", Decimal("0.001")),
    "l": ("volume", Decimal("1")), "liter": ("volume", Decimal("1")), "liters": ("volume", Decimal("1")), "litre": ("volume", Decimal("1")), "litres": ("volume", Decimal("1")),
    "cup": ("volume", Decimal("0.2365882365")), "cups": ("volume", Decimal("0.2365882365")),
    "floz": ("volume", Decimal("0.0295735295625")), "fl oz": ("volume", Decimal("0.0295735295625")),
    "gal": ("volume", Decimal("3.785411784")), "gallon": ("volume", Decimal("3.785411784")), "gallons": ("volume", Decimal("3.785411784")),
    # Storage (base: byte, decimal SI + binary IEC)
    "b": ("storage", Decimal("1")), "byte": ("storage", Decimal("1")), "bytes": ("storage", Decimal("1")),
    "kb": ("storage", Decimal("1000")), "mb": ("storage", Decimal("1000000")), "gb": ("storage", Decimal("1000000000")), "tb": ("storage", Decimal("1000000000000")),
    "kib": ("storage", Decimal("1024")), "mib": ("storage", Decimal("1048576")), "gib": ("storage", Decimal("1073741824")), "tib": ("storage", Decimal("1099511627776")),
    # Speed (base: m/s)
    "mps": ("speed", Decimal("1")), "m/s": ("speed", Decimal("1")),
    "kmh": ("speed", Decimal("1000") / Decimal("3600")), "kph": ("speed", Decimal("1000") / Decimal("3600")), "km/h": ("speed", Decimal("1000") / Decimal("3600")),
    "mph": ("speed", Decimal("1609.344") / Decimal("3600")),
    "knot": ("speed", Decimal("1852") / Decimal("3600")), "knots": ("speed", Decimal("1852") / Decimal("3600")),
}

_TEMP_ALIASES: Dict[str, str] = {
    "c": "C", "°c": "C", "celsius": "C", "centigrade": "C",
    "f": "F", "°f": "F", "fahrenheit": "F",
    "k": "K", "kelvin": "K",
}

_TZ_ALIASES: Dict[str, str] = {
    "ist": "Asia/Kolkata", "india": "Asia/Kolkata", "chennai": "Asia/Kolkata", "mumbai": "Asia/Kolkata", "delhi": "Asia/Kolkata", "bengaluru": "Asia/Kolkata",
    "utc": "UTC", "gmt": "UTC", "london": "Europe/London", "bst": "Europe/London",
    "est": "America/New_York", "edt": "America/New_York", "new york": "America/New_York", "nyc": "America/New_York",
    "cst": "America/Chicago", "cdt": "America/Chicago", "chicago": "America/Chicago",
    "mst": "America/Denver", "mdt": "America/Denver",
    "pst": "America/Los_Angeles", "pdt": "America/Los_Angeles", "san francisco": "America/Los_Angeles", "la": "America/Los_Angeles", "seattle": "America/Los_Angeles",
    "jst": "Asia/Tokyo", "tokyo": "Asia/Tokyo", "japan": "Asia/Tokyo",
    "sgt": "Asia/Singapore", "singapore": "Asia/Singapore",
    "dubai": "Asia/Dubai", "gst": "Asia/Dubai",
    "cet": "Europe/Berlin", "paris": "Europe/Paris", "berlin": "Europe/Berlin",
    "sydney": "Australia/Sydney", "aest": "Australia/Sydney",
    "beijing": "Asia/Shanghai", "shanghai": "Asia/Shanghai", "china": "Asia/Shanghai",
}


@dataclass
class DeterministicResult:
    intent: str
    reply: str
    data: Dict[str, Any]


def _fmt_dec(value: Decimal, places: int = 4) -> str:
    q = Decimal(10) ** (-places)
    rounded = value.quantize(q, rounding=ROUND_HALF_UP)
    s = format(rounded, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


def _strip_wake(text: str) -> str:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^(?:hey\s+|ok\s+|okay\s+)?(?:jarvis|vantage)[\s,:\-]*", "", cleaned, flags=re.I)
    return cleaned.strip().rstrip("?!.")


def _parse_fx_timestamp() -> datetime:
    return datetime.fromisoformat(_CACHED_FX_TIMESTAMP.replace("Z", "+00:00"))


def _try_currency(text: str, now: Optional[datetime] = None) -> Optional[DeterministicResult]:
    m = re.match(
        r"^(?:convert\s+|what\s+is\s+|how\s+much\s+is\s+)?([0-9][0-9,]*(?:\.[0-9]+)?)\s*([a-zA-Z$₹€£¥]+(?:\s+dollars?)?)\s+(?:to|in|into)\s+([a-zA-Z$₹€£¥]+(?:\s+dollars?)?)$",
        text,
        re.I,
    )
    if not m:
        return None
    raw_amt, raw_src, raw_dst = m.group(1).replace(",", ""), m.group(2).strip().lower(), m.group(3).strip().lower()
    src = _CURRENCY_ALIASES.get(raw_src)
    dst = _CURRENCY_ALIASES.get(raw_dst)
    if not src or not dst:
        return None
    try:
        amount = Decimal(raw_amt)
    except InvalidOperation:
        return None
    src_rate = _CACHED_FX_PER_USD.get(src)
    dst_rate = _CACHED_FX_PER_USD.get(dst)
    if src_rate is None or dst_rate is None:
        return None

    ref_dt = _parse_fx_timestamp()
    if now is None:
        cur_utc = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        cur_utc = now.replace(tzinfo=timezone.utc)
    else:
        cur_utc = now.astimezone(timezone.utc)
    age = cur_utc - ref_dt
    age_days = max(0.0, age.total_seconds() / 86400.0)
    if age > timedelta(days=_MAX_FX_AGE_DAYS):
        whole_days = int(age.days)
        reply = (
            f"Cached {src}→{dst} FX reference rate is stale ({whole_days} days old, "
            f"from {_CACHED_FX_TIMESTAMP}, exceeding the {_MAX_FX_AGE_DAYS}-day limit). "
            f"I will not quote an outdated number as current — refresh live FX rates "
            f"to convert {_fmt_dec(amount, 2)} {src} to {dst}."
        )
        return DeterministicResult(
            intent="deterministic_currency_stale",
            reply=reply,
            data={
                "amount": str(amount),
                "from": src,
                "to": dst,
                "stale": True,
                "age_days": round(age_days, 2),
                "max_age_days": _MAX_FX_AGE_DAYS,
                "rate_source": "cached",
                "rate_timestamp": _CACHED_FX_TIMESTAMP,
            },
        )

    result = (amount / src_rate) * dst_rate
    unit_rate = dst_rate / src_rate
    out = _fmt_dec(result, 2)
    rate_str = _fmt_dec(unit_rate, 4)
    reply = (
        f"{_fmt_dec(amount, 2)} {src} = {out} {dst} "
        f"(1 {src} = {rate_str} {dst} · [cached] reference rate as of {_CACHED_FX_TIMESTAMP})."
    )
    return DeterministicResult(
        intent="deterministic_currency",
        reply=reply,
        data={
            "amount": str(amount),
            "from": src,
            "to": dst,
            "result": out,
            "rate": rate_str,
            "stale": False,
            "age_days": round(age_days, 2),
            "max_age_days": _MAX_FX_AGE_DAYS,
            "rate_source": "cached",
            "rate_timestamp": _CACHED_FX_TIMESTAMP,
        },
    )


def _try_unit_conversion(text: str) -> Optional[DeterministicResult]:
    m = re.match(
        r"^(?:convert\s+|what\s+is\s+|how\s+many\s+)?(-?[0-9][0-9,]*(?:\.[0-9]+)?)\s*([°a-zA-Z0-9/ ]+?)\s+(?:to|in|into)\s+([°a-zA-Z0-9/ ]+)$",
        text,
        re.I,
    )
    if not m:
        return None
    raw_val, raw_src, raw_dst = m.group(1).replace(",", ""), m.group(2).strip().lower(), m.group(3).strip().lower()
    try:
        val = Decimal(raw_val)
    except InvalidOperation:
        return None

    # Temperature
    tsrc = _TEMP_ALIASES.get(raw_src)
    tdst = _TEMP_ALIASES.get(raw_dst)
    if tsrc and tdst:
        if tsrc == "C":
            c = val
        elif tsrc == "F":
            c = (val - Decimal("32")) * Decimal("5") / Decimal("9")
        else:
            c = val - Decimal("273.15")

        if tdst == "C":
            out_val = c
        elif tdst == "F":
            out_val = (c * Decimal("9") / Decimal("5")) + Decimal("32")
        else:
            out_val = c + Decimal("273.15")
        out = _fmt_dec(out_val, 2)
        return DeterministicResult(
            intent="deterministic_conversion",
            reply=f"{_fmt_dec(val, 2)} °{tsrc} = {out} °{tdst}.",
            data={"category": "temperature", "value": str(val), "from": tsrc, "to": tdst, "result": out},
        )

    usrc = _UNITS.get(raw_src)
    udst = _UNITS.get(raw_dst)
    if not usrc or not udst or usrc[0] != udst[0]:
        return None
    base_val = val * usrc[1]
    out_val = base_val / udst[1]
    out = _fmt_dec(out_val, 4)
    return DeterministicResult(
        intent="deterministic_conversion",
        reply=f"{_fmt_dec(val, 4)} {raw_src} = {out} {raw_dst}.",
        data={"category": usrc[0], "value": str(val), "from": raw_src, "to": raw_dst, "result": out},
    )


def _try_percentage_and_finance(text: str) -> Optional[DeterministicResult]:
    # "18% of 2500"
    m = re.match(r"^(?:what\s+is\s+|calculate\s+)?([0-9][0-9,]*(?:\.[0-9]+)?)\s*%\s+of\s+([0-9][0-9,]*(?:\.[0-9]+)?)$", text, re.I)
    if m:
        pct = Decimal(m.group(1).replace(",", ""))
        base = Decimal(m.group(2).replace(",", ""))
        res = (pct / Decimal("100")) * base
        out = _fmt_dec(res, 4)
        return DeterministicResult(
            intent="deterministic_math",
            reply=f"{_fmt_dec(pct, 4)}% of {_fmt_dec(base, 4)} = {out}.",
            data={"percent": str(pct), "base": str(base), "result": out},
        )

    # "increase/decrease 1200 by 15%"
    m = re.match(r"^(increase|decrease)\s+([0-9][0-9,]*(?:\.[0-9]+)?)\s+by\s+([0-9][0-9,]*(?:\.[0-9]+)?)\s*%$", text, re.I)
    if m:
        verb, base, pct = m.group(1).lower(), Decimal(m.group(2).replace(",", "")), Decimal(m.group(3).replace(",", ""))
        delta = base * (pct / Decimal("100"))
        res = base + delta if verb == "increase" else base - delta
        out = _fmt_dec(res, 4)
        return DeterministicResult(
            intent="deterministic_math",
            reply=f"{_fmt_dec(base, 4)} {verb}d by {_fmt_dec(pct, 4)}% = {out} (change: {_fmt_dec(delta, 4)}).",
            data={"operation": verb, "base": str(base), "percent": str(pct), "result": out},
        )

    # "what percent of 450 is 90"
    m = re.match(r"^what\s+(?:percent|%)\s+of\s+([0-9][0-9,]*(?:\.[0-9]+)?)\s+is\s+([0-9][0-9,]*(?:\.[0-9]+)?)$", text, re.I)
    if m:
        whole = Decimal(m.group(1).replace(",", ""))
        part = Decimal(m.group(2).replace(",", ""))
        if whole == 0:
            return DeterministicResult("deterministic_math", "Cannot compute percentage of 0.", {"error": "division_by_zero"})
        res = (part / whole) * Decimal("100")
        out = _fmt_dec(res, 4)
        return DeterministicResult(
            intent="deterministic_math",
            reply=f"{_fmt_dec(part, 4)} is {out}% of {_fmt_dec(whole, 4)}.",
            data={"part": str(part), "whole": str(whole), "percent": out},
        )

    # Compound interest: "compound interest 10000 at 8% for 5 years"
    m = re.match(
        r"^compound\s+interest\s+([0-9][0-9,]*(?:\.[0-9]+)?)\s+at\s+([0-9]+(?:\.[0-9]+)?)\s*%\s+for\s+([0-9]+)\s+years?$",
        text,
        re.I,
    )
    if m:
        principal = Decimal(m.group(1).replace(",", ""))
        rate = Decimal(m.group(2)) / Decimal("100")
        years = int(m.group(3))
        if years <= 200:
            amount = principal * ((Decimal("1") + rate) ** years)
            interest = amount - principal
            return DeterministicResult(
                intent="deterministic_finance",
                reply=(
                    f"Principal {_fmt_dec(principal, 2)} at {_fmt_dec(rate * 100, 2)}% compounded annually for "
                    f"{years} year(s) = {_fmt_dec(amount, 2)} (interest earned: {_fmt_dec(interest, 2)})."
                ),
                data={"principal": str(principal), "rate_pct": str(rate * 100), "years": years,
                      "amount": _fmt_dec(amount, 2), "interest": _fmt_dec(interest, 2)},
            )
    return None


_ALLOWED_BINOPS: Dict[type, Callable[[Decimal, Decimal], Decimal]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}


def _eval_decimal_ast(node: ast.AST) -> Decimal:
    if isinstance(node, ast.Expression):
        return _eval_decimal_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return Decimal(str(node.value))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        val = _eval_decimal_ast(node.operand)
        return val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.BinOp):
        left = _eval_decimal_ast(node.left)
        right = _eval_decimal_ast(node.right)
        if isinstance(node.op, ast.Pow):
            if right != int(right) or abs(int(right)) > 100:
                raise ValueError("exponent out of bounds")
            return left ** int(right)
        fn = _ALLOWED_BINOPS.get(type(node.op))
        if fn is None:
            raise ValueError("unsupported operator")
        if isinstance(node.op, (ast.Div, ast.Mod)) and right == 0:
            raise ZeroDivisionError("division by zero")
        return fn(left, right)
    raise ValueError("unsupported expression")


def _try_arithmetic(text: str) -> Optional[DeterministicResult]:
    expr = re.sub(r"^(?:calculate|compute|evaluate|what\s+is)\s+", "", text, flags=re.I).strip()
    if not re.match(r"^[0-9\s.+\-*/()%^]+$", expr):
        return None
    if not any(op in expr for op in ("+", "-", "*", "/", "^")):
        return None
    py_expr = expr.replace("^", "**")
    try:
        tree = ast.parse(py_expr, mode="eval")
        res = _eval_decimal_ast(tree)
    except ZeroDivisionError:
        return DeterministicResult("deterministic_math", "Cannot divide by zero.", {"error": "division_by_zero"})
    except Exception:
        return None
    out = _fmt_dec(res, 6)
    return DeterministicResult(
        intent="deterministic_math",
        reply=f"{expr} = {out}.",
        data={"expression": expr, "result": out},
    )


def _try_time_and_date_delta(text: str, core: Any = None, now: Optional[datetime] = None) -> Optional[DeterministicResult]:
    cur = now or datetime.now().astimezone()

    # "what time is it in Tokyo / EST"
    m = re.match(r"^(?:what\s+time\s+is\s+it\s+in|time\s+in)\s+([a-zA-Z _/\-]+)$", text, re.I)
    if m:
        place = m.group(1).strip().lower()
        tz_name = _TZ_ALIASES.get(place)
        if tz_name:
            target = cur.astimezone(ZoneInfo(tz_name))
            return DeterministicResult(
                intent="deterministic_time",
                reply=f"Current time in {m.group(1).strip()} ({tz_name}): {target.strftime('%I:%M %p, %A %d %b %Y')}.",
                data={"timezone": tz_name, "iso": target.isoformat()},
            )

    # "convert 3:30 pm EST to IST"
    m = re.match(
        r"^(?:convert\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s+([a-zA-Z ]+?)\s+(?:to|in)\s+([a-zA-Z ]+)$",
        text,
        re.I,
    )
    if m:
        hr = int(m.group(1))
        mn = int(m.group(2) or "0")
        ampm = (m.group(3) or "").lower()
        src_tz = _TZ_ALIASES.get(m.group(4).strip().lower())
        dst_tz = _TZ_ALIASES.get(m.group(5).strip().lower())
        if src_tz and dst_tz and 0 <= mn <= 59:
            if ampm == "pm" and hr < 12:
                hr += 12
            elif ampm == "am" and hr == 12:
                hr = 0
            if 0 <= hr <= 23:
                src_dt = cur.astimezone(ZoneInfo(src_tz)).replace(hour=hr, minute=mn, second=0, microsecond=0)
                dst_dt = src_dt.astimezone(ZoneInfo(dst_tz))
                return DeterministicResult(
                    intent="deterministic_time",
                    reply=f"{src_dt.strftime('%I:%M %p')} {src_tz} = {dst_dt.strftime('%I:%M %p')} {dst_tz}.",
                    data={"from_tz": src_tz, "to_tz": dst_tz, "from_iso": src_dt.isoformat(), "to_iso": dst_dt.isoformat()},
                )

    # "how many hours/days until <target>"
    m = re.match(r"^(?:how\s+many\s+)?(hours?|days?|minutes?)\s+(?:until|till|left\s+until|to)\s+(.+)$", text, re.I)
    if m:
        unit = m.group(1).lower().rstrip("s")
        target_raw = m.group(2).strip()
        target_dt: Optional[datetime] = None
        target_label = target_raw

        # 1. Try explicit ISO date/datetime (e.g. 2026-12-10 or 2026-12-10 09:00)
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%d %b %Y", "%b %d %Y", "%b %d", "%d %b"):
            try:
                parsed = datetime.strptime(target_raw, fmt)
                if "%Y" not in fmt:
                    parsed = parsed.replace(year=cur.year)
                    if parsed.replace(tzinfo=cur.tzinfo) < cur:
                        parsed = parsed.replace(year=cur.year + 1)
                target_dt = parsed.replace(tzinfo=cur.tzinfo)
                break
            except ValueError:
                continue

        # 2. Try matching planner tasks / calendar events (e.g. "my exam")
        if target_dt is None and core is not None:
            needle = re.sub(r"^(?:my|the|our)\s+", "", target_raw, flags=re.I).strip().lower()
            try:
                for task in core.planner_service.list_tasks():
                    if needle and needle in (task.title or "").lower() and task.due_at:
                        dt = task.due_at
                        target_dt = dt if dt.tzinfo else dt.replace(tzinfo=cur.tzinfo)
                        target_label = task.title
                        break
            except Exception:
                pass
            if target_dt is None:
                try:
                    from ..integrations import get_calendar_provider

                    events = get_calendar_provider().list_events(cur, cur + timedelta(days=90), limit=100)
                    for ev in events:
                        if needle and needle in (ev.title or "").lower() and ev.start:
                            dt = ev.start
                            target_dt = dt if dt.tzinfo else dt.replace(tzinfo=cur.tzinfo)
                            target_label = ev.title
                            break
                except Exception:
                    pass

        if target_dt is not None:
            delta_s = Decimal(str((target_dt - cur).total_seconds()))
            if unit == "minute":
                qty = delta_s / Decimal("60")
            elif unit == "hour":
                qty = delta_s / Decimal("3600")
            else:
                qty = delta_s / Decimal("86400")
            val_str = _fmt_dec(qty, 2)
            return DeterministicResult(
                intent="deterministic_time_delta",
                reply=f"{val_str} {unit}(s) until {target_label} ({target_dt.strftime('%d %b %Y %I:%M %p')}).",
                data={"unit": unit, "value": val_str, "target": target_label, "target_iso": target_dt.isoformat()},
            )
        # If no explicit date and no matching task/calendar event was found,
        # return None so non-calendar questions ("how many hours until the build
        # finishes") fall through to the planner/LLM rather than being stolen.
        return None

    return None


def try_deterministic(text: str, *, core: Any = None, now: Optional[datetime] = None) -> Optional[DeterministicResult]:
    """Attempt to answer ``text`` deterministically on the ``risk == 0`` fast path."""
    cleaned = _strip_wake(text)
    if not cleaned:
        return None
    fx = _try_currency(cleaned, now=now)
    if fx is not None:
        return fx
    for fn in (
        _try_unit_conversion,
        _try_percentage_and_finance,
        _try_arithmetic,
    ):
        res = fn(cleaned)
        if res is not None:
            return res
    return _try_time_and_date_delta(cleaned, core=core, now=now)
