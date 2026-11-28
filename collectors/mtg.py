from utils.http import scryfall_get

LEGALITY_LABELS = {
    "legal": "Legal",
    "not_legal": "Not Legal",
    "banned": "Banned",
    "restricted": "Restricted",
}

def map_legality(raw):
    if raw is None:
        return None
    return LEGALITY_LABELS.get(str(raw).strip().lower())

def _safe_float(value):
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None

def normalize_card(card: dict) -> dict | None:
    prices = card.get("prices") or {}
    usd = _safe_float(prices.get("usd"))
    usd_foil = _safe_float(prices.get("usd_foil"))
    if usd is None and usd_foil is None:
        return None
    legalities = card.get("legalities") or {}
    return {
        "id": (card.get("id") or "").strip(),
        "name": (card.get("name") or "").strip(),
        "set": (card.get("set_name") or "").strip(),
        "set_code": (card.get("set") or "").strip().upper(),
        "type_line": (card.get("type_line") or "").strip(),
        "rarity": (card.get("rarity") or "").strip(),
        "usd": usd,
        "usd_foil": usd_foil,
        "standard_raw": legalities.get("standard"),
        "standard_label": map_legality(legalities.get("standard")),
        "modern_label": map_legality(legalities.get("modern")),
        "commander_label": map_legality(legalities.get("commander")),
        "art_crop": _extract_art_crop(card),
        "scryfall_uri": card.get("scryfall_uri"),
    }

def _extract_art_crop(card):
    image_uris = card.get("image_uris")
    if isinstance(image_uris, dict) and image_uris.get("art_crop"):
        return image_uris["art_crop"]
    for face in card.get("card_faces") or []:
        face_uris = face.get("image_uris") or {}
        if face_uris.get("art_crop"):
            return face_uris["art_crop"]
    return None

def fetch_standard_cards(limit: int = 100) -> list[dict]:
    cards = []
    page = 1
    while len(cards) < limit:
        resp = scryfall_get(
            "https://api.scryfall.com/cards/search",
            params={"q": "legal:standard lang:en", "order": "usd", "dir": "desc", "page": page},
        )
        payload = resp.json()
        for raw in payload.get("data", []):
            card = normalize_card(raw)
            if card:
                cards.append(card)
            if len(cards) >= limit:
                break
        if not payload.get("has_more"):
            break
        page += 1
    return cards[:limit]

def validate_cards(cards: list[dict]) -> None:
    if not cards:
        raise ValueError("No Standard cards returned from Scryfall.")
    for c in cards:
        if not c.get("name") or not c.get("set"):
            raise ValueError(f"Card missing required metadata: {c}")
        if c.get("standard_raw") != "legal":
            raise ValueError(f"Card is not Standard-legal: {c['name']}")
