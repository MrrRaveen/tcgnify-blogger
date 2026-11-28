import os
from dataclasses import dataclass, field
from typing import List, Optional

BLOG_ID = os.getenv("BLOG_ID", "")
CLIENT_ID = os.getenv("CLIENT_ID", "")
CLIENT_SECRET = os.getenv("CLIENT_SECRET", "")
REFRESH_TOKEN = os.getenv("REFRESH_TOKEN", "")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
GITHUB_REPO = os.getenv("GITHUB_REPOSITORY", "MrrRaveen/tcgnify-blogger")
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main")

SCRYFALL_HEADERS = {
    "User-Agent": f"TCGnifyBloggerBot/3.0 (https://github.com/{GITHUB_REPO})",
    "Accept": "application/json;q=0.9,*/*;q=0.8",
}

QUALITY_WEIGHTS = {
    "data_accuracy": 25,
    "original_analysis": 25,
    "search_intent": 15,
    "content_usefulness": 15,
    "originality": 10,
    "seo_structure": 10,
}

PUBLISH_THRESHOLD = 80
DRAFT_THRESHOLD = 65

@dataclass(frozen=True)
class SlotConfig:
    slot: str
    article_type: str
    price_field: str
    price_label: str
    badge_text: str
    title_prefix: str
    section_heading: str
    labels: List[str]
    accent_rgb: tuple

MORNING = SlotConfig(
    slot="morning",
    article_type="daily_movers",
    price_field="usd",
    price_label="USD",
    badge_text="MORNING MARKET MOVERS",
    title_prefix="MTG Standard Price Movers",
    section_heading="Daily Standard MTG Market Movements",
    labels=["MTG Standard", "MTG Prices", "TCG Market", "Daily Movers"],
    accent_rgb=(14, 165, 233),
)

EVENING = SlotConfig(
    slot="evening",
    article_type="daily_movers_foil",
    price_field="usd_foil",
    price_label="Foil USD",
    badge_text="EVENING FOIL MOVERS",
    title_prefix="MTG Standard Foil Price Movers",
    section_heading="Daily Standard Foil Market Movements",
    labels=["MTG Foil", "MTG Standard", "MTG Prices", "Foil Market"],
    accent_rgb=(168, 85, 247),
)

def get_slot_config(utc_hour: int, slot_override: Optional[str] = None) -> SlotConfig:
    if slot_override == "morning":
        return MORNING
    if slot_override == "evening":
        return EVENING
    return MORNING if utc_hour < 13 else EVENING

def select_article_type(now_utc, slot: SlotConfig) -> str:
    """Rotate article types to avoid overlapping search intent."""
    if now_utc.day == 1 and now_utc.hour == 13:
        return "monthly_report"
    if now_utc.weekday() == 0 and now_utc.hour == 13:
        return "weekly_report"
    if now_utc.weekday() == 2 and now_utc.hour == 13:
        return "card_analysis"
    if now_utc.weekday() == 4 and now_utc.hour == 13:
        return "meta_analysis"
    return slot.article_type
