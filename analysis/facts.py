from datetime import datetime, timedelta

def _nearest_snapshot(history, target_date: str):
    candidates = [s for s in history if s.get("date") and s["date"] <= target_date]
    if not candidates:
        return None
    return max(candidates, key=lambda s: s["date"])

def _snapshot_cards_by_name(snapshot):
    return {c["name"]: c for c in (snapshot or {}).get("cards", [])}

def compute_market_facts(current_cards, history, slot: str) -> dict:
    today = datetime.utcnow().date()
    snapshots = {s["date"]: s for s in history if s.get("date")}
    facts = {
        "has_prev": bool(snapshots),
        "prev_date": None,
        "avg_current": _avg_price(current_cards),
        "changes_1d": [],
        "changes_7d": [],
        "changes_30d": [],
        "gainers": [],
        "losers": [],
        "new_entries": [],
        "dropped_cards": [],
        "legality_changes": [],
    }

    current_by_name = {c["name"]: c for c in current_cards}

    for label, days in (("1d", 1), ("7d", 7), ("30d", 30)):
        target = str(today - timedelta(days=days))
        snap = _nearest_snapshot(history, target)
        if not snap:
            continue
        prev_cards = _snapshot_cards_by_name(snap)
        changes = []
        for name, curr in current_by_name.items():
            prev = prev_cards.get(name)
            if not prev:
                continue
            prev_price = _price(prev, slot)
            curr_price = _price(curr, slot)
            if prev_price is None or curr_price is None:
                continue
            diff = curr_price - prev_price
            pct = (diff / prev_price) * 100 if prev_price else 0
            changes.append({
                "name": name,
                "prev": prev_price,
                "curr": curr_price,
                "diff": diff,
                "pct": pct,
                "snapshot_date": snap["date"],
            })
        changes.sort(key=lambda x: x["pct"], reverse=True)
        facts[f"changes_{label}"] = changes
        if label == "1d":
            facts["gainers"] = [c for c in changes if c["diff"] > 0][:5]
            facts["losers"] = [c for c in changes if c["diff"] < 0][-5:]
        if label == "7d":
            facts["gainers_7d"] = [c for c in changes if c["diff"] > 0][:5]
            facts["losers_7d"] = [c for c in changes if c["diff"] < 0][-5:]

    prev_snapshot = _nearest_snapshot(history, str(today))
    if prev_snapshot:
        facts["prev_date"] = prev_snapshot["date"]
        prev_names = set(_snapshot_cards_by_name(prev_snapshot))
        curr_names = set(current_by_name)
        facts["new_entries"] = sorted(curr_names - prev_names)
        facts["dropped_cards"] = sorted(prev_names - curr_names)
        facts["legality_changes"] = _legality_changes(prev_snapshot, current_cards)

    return facts

def _price(card, slot):
    if slot == "morning":
        return card.get("usd")
    return card.get("usd_foil") or card.get("usd")

def _avg_price(cards):
    prices = [_price(c, "morning") for c in cards]
    prices = [p for p in prices if p is not None]
    return sum(prices) / len(prices) if prices else 0

def _legality_changes(prev_snapshot, current_cards):
    prev_by_name = _snapshot_cards_by_name(prev_snapshot)
    changes = []
    for card in current_cards:
        prev = prev_by_name.get(card["name"])
        if not prev:
            continue
        if prev.get("standard_label") != card.get("standard_label"):
            changes.append(
                f"{card['name']}: Standard {prev.get('standard_label')} → {card.get('standard_label')}"
            )
    return changes
