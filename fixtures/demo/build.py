"""Build responses/*.json from the CSV files: uv run python -m fixtures.demo.build

Not a calculation engine. Every sale closes a whole lot, so plain arithmetic is exact and nothing
here decides a rule that belongs to the lot engine (#59).
"""

import csv
import json
from collections.abc import Iterable
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from analytics.money import quantize

HERE = Path(__file__).parent
ZERO = Decimal(0)
OPENING = {"buy", "buy_to_open", "sell_to_open", "transfer_in"}
CLOSING = {"sell", "sell_to_close", "buy_to_close"}


def _read(name: str) -> list[dict[str, str]]:
    with (HERE / f"{name}.csv").open(newline="") as file:
        return list(csv.DictReader(file))


SECURITIES = {row["ticker"]: row for row in _read("securities")}
TRANSACTIONS = _read("transactions")
PRICES = {row.pop("ticker"): row for row in _read("prices")}
DAYS = list(PRICES["BRD1"])
END = DAYS[-1]


def _id(*parts: str) -> str:
    return str(uuid5(NAMESPACE_URL, "/".join(("finworkhorse-demo", *parts))))


def _text(value: Decimal | None, places: int = 6) -> str | None:
    return None if value is None else f"{quantize(value, places):f}"


def _sum(values: Iterable[Decimal | None]) -> Decimal:
    return sum((value for value in values if value is not None), ZERO)


def _lots(scope: str, day: str) -> list[dict[str, Any]]:
    """Replay the transactions up to a day. Cost is the cash paid, so it is negative for a short."""
    lots: dict[str, dict[str, Any]] = {}
    for row in TRANSACTIONS:
        if row["date"] > day or scope not in ("all", row["account"]) or not row["lot"]:
            continue
        qty, amount = Decimal(row["qty"]), Decimal(row["amount"])
        if row["type"] in OPENING:
            known = row["type"] != "transfer_in"
            lots[row["lot"]] = {
                **{"lot": row["lot"], "account": row["account"], "ticker": row["ticker"]},
                **{"opened": row["date"] if known else None, "closed": None},
                **{"qty_open": qty, "qty": qty, "cost": -amount if known else None},
            }
            continue
        lot = lots[row["lot"]]
        lot["qty"] += qty
        if row["type"] == "split":
            lot["qty_open"] += qty
        elif row["type"] in CLOSING:
            assert lot["qty"] == 0, f"{row['lot']}: a sale must close the whole lot"
            lot["closed"] = row["date"]
    for lot in lots.values():
        prices = PRICES[lot["ticker"]]
        found = [d for d in DAYS if d <= day and prices[d]]
        lot["price_date"] = None if lot["closed"] else found[-1]
        lot["price"] = None if lot["closed"] else Decimal(prices[found[-1]])
        lot["stale"] = lot["price_date"] not in (None, day)
        multiplier = Decimal(SECURITIES[lot["ticker"]]["multiplier"])
        lot["value"] = lot["qty"] * (lot["price"] or ZERO) * multiplier
        lot["left"] = ZERO if lot["closed"] else lot["cost"]
        lot["pnl"] = None if lot["left"] is None else lot["value"] - lot["left"]
    return list(lots.values())


def _cash(scope: str) -> Decimal:
    return _sum(Decimal(row["amount"]) for row in TRANSACTIONS if scope in ("all", row["account"]))


def _counts(lots: list[dict[str, Any]]) -> dict[str, int]:
    stale = {lot["ticker"] for lot in lots if lot["stale"]}
    return {"missing_mark_count": 0, "stale_mark_count": len(stale)}


def _flags(lots: list[dict[str, Any]], basis: str) -> list[dict[str, str]]:
    stale = [{"code": "price_stale", "field": "value"}] if any(x["stale"] for x in lots) else []
    unknown = any(lot["cost"] is None for lot in lots)
    return stale + ([{"code": basis, "field": "cost"}] if unknown else [])


def _path(lot: dict[str, Any]) -> tuple[str, str, str]:
    """Node ids from the top down, for example equity, equity/energy, equity/energy/ced1."""
    row = SECURITIES[lot["ticker"]]
    parts = [row["asset_class"], row["sector"], row["ticker"]]
    ids = [part.lower().replace(" ", "-") for part in parts]
    return ids[0], "/".join(ids[:2]), "/".join(ids)


def _tree(scope: str) -> dict[str, Any]:
    lots, cash = [x for x in _lots(scope, END) if not x["closed"]], _cash(scope)
    members: dict[str, list[dict[str, Any]]] = {"all": lots}
    labels = {"all": ("All", "portfolio"), "cash": ("Cash", "asset_class")}
    parents: dict[str, str] = {"cash": "all"}
    for lot in lots:
        row, above = SECURITIES[lot["ticker"]], "all"
        names = (row["asset_class"], row["sector"], row["name"])
        for node, name, dimension in zip(
            _path(lot), names, ("asset_class", "sector", "security"), strict=True
        ):
            members.setdefault(node, []).append(lot)
            labels[node], parents[node], above = (name, dimension), above, node
    members["cash"] = []
    extra = {"all": cash, "cash": cash}
    value = {n: _sum(x["value"] for x in own) + extra.get(n, ZERO) for n, own in members.items()}

    def describe(name: str) -> dict[str, Any]:
        own, whole = members[name], value[parents.get(name, "all")]
        # Cash has no lots, so it has no cost and isn't part of a group's cost.
        cost = _sum(lot["left"] for lot in own) if own else None
        pnl = _sum(lot["pnl"] for lot in own) if own else None
        flags = _flags(own, "basis_partial")
        if whole <= 0:
            flags.append({"code": "denominator_not_positive", "field": "weight_of_parent"})
        leaf = labels[name][1] == "security"
        quality = "stale" if any(lot["stale"] for lot in own) else "close"
        return {
            **{"id": name, "label": labels[name][0], "dimension": labels[name][1]},
            "value": _text(value[name]),
            "weight_of_parent": _text(value[name] / whole, 10) if whole > 0 else None,
            "weight_of_total": _text(value[name] / value["all"], 10),
            **{"cost": _text(cost), "unrealized_pnl": _text(pnl)},
            "unrealized_return": _text(pnl / abs(cost), 10) if cost and pnl is not None else None,
            "has_children": name in parents.values(),
            "mark_quality": quality if leaf else None,
            "flags": flags,
            **_counts(own),
        }

    trees = {}
    for name in dict.fromkeys(parents.values()):
        level = [describe(name), *(describe(n) for n, above in parents.items() if above == name)]
        flags = [flag for node in level for flag in node["flags"]]
        unique = [flag for i, flag in enumerate(flags) if flag not in flags[:i]]
        trees[name] = {**_envelope(unique), "node": level[0], "children": level[1:]}
    return trees


def _envelope(flags: list[dict[str, str]]) -> dict[str, Any]:
    return {"as_of": END, "data_sources": ["demo"], "currency": "USD", "flags": flags}


def _instrument(ticker: str) -> dict[str, Any]:
    row = SECURITIES[ticker]
    option = row["asset_type"] == "option"
    strike = Decimal(row["strike"]) if option else None
    occ = (
        f"{row['underlying']:<6}{row['expiry'][2:].replace('-', '')}{row['right']}"
        f"{int(strike * 1000):08d}"
        if strike
        else None
    )
    return {
        **{"security_id": _id("security", ticker), "ticker": None if option else ticker},
        **{"name": row["name"], "asset_type": row["asset_type"], "occ_symbol": occ},
        **{"multiplier": _text(Decimal(row["multiplier"]), 8), "strike": _text(strike, 8)},
        **{"underlying_ticker": row["underlying"] or None, "expiry": row["expiry"] or None},
        "option_right": row["right"] or None,
    }


def _term(opened: str | None, until: str) -> str | None:
    """Long means held past the first anniversary (ADR-0010 section 7); no lot opens on Feb 29."""
    if opened is None:
        return None
    return "long" if until > f"{int(opened[:4]) + 1}{opened[4:]}" else "short"


def _pages(scope: str) -> tuple[dict[str, Any], dict[str, Any]]:
    lots = _lots(scope, END)
    items = [
        {
            **{"id": _id("lot", x["lot"]), "account_id": _id("account", x["account"])},
            "instrument": _instrument(x["ticker"]),
            "open_txn_id": _id("transaction", x["lot"], "open"),
            **{"open_date": x["opened"], "qty_open": _text(x["qty_open"], 8)},
            **{"qty_remaining": _text(x["qty"], 8), "cost_total": _text(x["cost"])},
            **{"cost_remaining": _text(x["left"]), "currency": "USD"},
            "basis_status": "unknown" if x["cost"] is None else "known",
            "status": "closed" if x["closed"] else "open",
            **{"price": _text(x["price"], 8), "price_date": x["price_date"]},
            "mark_quality": None if x["closed"] else "stale" if x["stale"] else "close",
            **{"market_value": _text(x["value"]), "unrealized_pnl": _text(x["pnl"])},
            "unrealized_return": _text(x["pnl"] / abs(x["left"]), 10) if x["left"] else None,
            "term": _term(x["opened"], x["closed"] or END),
        }
        for x in lots
    ]
    booked = [
        {
            "id": _id("transaction", row["lot"], "open")
            if row["type"] in OPENING
            else _id("transaction", row["account"], row["date"], row["type"], row["ticker"]),
            **{"account_id": _id("account", row["account"]), "import_batch_id": None},
            "instrument": _instrument(row["ticker"]) if row["ticker"] else None,
            **{"type": row["type"], "trade_date": row["date"]},
            "qty": _text(Decimal(row["qty"]), 8) if row["qty"] else None,
            "price": _text(Decimal(row["price"]), 8) if row["price"] else None,
            **{"amount": _text(Decimal(row["amount"])), "fees": _text(Decimal(row["fees"]))},
            "currency": "USD",
        }
        for row in sorted(TRANSACTIONS, key=lambda row: row["date"], reverse=True)
        if scope in ("all", row["account"])
    ]
    flags = _flags(lots, "basis_unknown")
    return (
        {**_envelope(flags), "items": items, "next_cursor": None},
        {**_envelope([]), "items": booked, "next_cursor": None},
    )


def render(scope: str) -> str:
    """Return one scope's responses as JSON text: all, or an account key."""
    lots, transactions = _pages(scope)
    data = {"tree": _tree(scope), "lots": lots, "transactions": transactions}
    return json.dumps(data, indent=1) + "\n"


if __name__ == "__main__":
    for name in ("all", *(row["key"] for row in _read("accounts"))):
        (HERE / "responses" / f"{name}.json").write_text(render(name))
