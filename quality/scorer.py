# quality/scorer.py — replace score_article() with this version

import difflib
from config import PUBLISH_THRESHOLD, DRAFT_THRESHOLD

# Only these are true "critical" errors that must block publication and fail the job.
CRITICAL_CHECKS = [
    "price_mismatch",
    "fabricated_history",
    "non_standard_card",
    "missing_required_metadata",
]


def _find_duplicate(article, recent_posts):
    """Exact-match title lookup. Similar-but-different titles are allowed."""
    title_norm = article.title.strip().lower()
    for post in recent_posts:
        if post.get("title", "").strip().lower() == title_norm:
            return post
    return None


def score_article(article, current_cards, history, recent_posts) -> dict:
    checks = []
    critical_errors = []

    # 1. Data accuracy (25)
    data_score = 25
    card_by_name = {c["name"]: c for c in current_cards}
    for claim in article.claims:
        card = card_by_name.get(claim["card"])
        if not card:
            critical_errors.append(
                f"fabricated_history: card {claim['card']} not in current data"
            )
            data_score -= 10
            continue
        if claim["field"] == "price" and claim["value"] is not None:
            actual = card.get("usd")
            if actual is None or abs(actual - claim["value"]) > 0.01:
                critical_errors.append(
                    f"price_mismatch: {claim['card']} claimed {claim['value']} actual {actual}"
                )
                data_score -= 10
    checks.append({"factor": "data_accuracy", "weight": 25, "score": max(0, data_score)})

    # 2. Original analysis (25)
    analysis_score = 0
    if article.article_type in ("daily_movers", "weekly_report"):
        if "gainers" in article.html.lower() or "losers" in article.html.lower():
            analysis_score += 10
        if "%" in article.html:
            analysis_score += 5
        if "7-day" in article.html.lower() or "30-day" in article.html.lower():
            analysis_score += 5
        if "monitor" in article.html.lower():
            analysis_score += 5
    checks.append({"factor": "original_analysis", "weight": 25, "score": min(25, analysis_score)})

    # 3. Search intent (15)
    intent_score = 15
    if len(article.title) > 70:
        intent_score -= 5
    if not article.meta_description:
        intent_score -= 5
    if "MTG" not in article.title and "Magic" not in article.title:
        intent_score -= 5
    checks.append({"factor": "search_intent", "weight": 15, "score": max(0, intent_score)})

    # 4. Content usefulness (15)
    useful = 0
    if "<table" in article.html:
        useful += 5
    if "What to Monitor" in article.html:
        useful += 5
    if "Data Sources" in article.html or "Limitations" in article.html:
        useful += 5
    checks.append({"factor": "content_usefulness", "weight": 15, "score": useful})

    # 5. Originality (10) — duplicate is a *skip*, not a *critical error*
    duplicate_post = _find_duplicate(article, recent_posts)
    originality = 0 if duplicate_post else 10
    checks.append({"factor": "originality", "weight": 10, "score": originality})

    # 6. SEO structure (10)
    seo = 10
    if "<h1>" not in article.html:
        seo -= 5
    if article.html.count("<h1>") > 1:
        seo -= 5
    if "internal-link" not in article.html:
        seo -= 2
    checks.append({"factor": "seo_structure", "weight": 10, "score": max(0, seo)})

    total = sum(c["score"] for c in checks)
    grade = "publish" if total >= PUBLISH_THRESHOLD else "draft" if total >= DRAFT_THRESHOLD else "reject"

    return {
        "score": total,
        "grade": grade,
        "critical_errors": critical_errors,          # factual only
        "duplicate": duplicate_post is not None,
        "duplicate_url": (duplicate_post or {}).get("url"),
        "checks": checks,
    }
