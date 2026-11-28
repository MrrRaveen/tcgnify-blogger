# quality/scorer.py
#
# Changes from previous version:
#   - Duplicate detection now uses EXACT title match (case-insensitive).
#     The old SequenceMatcher at 0.80 falsely flagged morning/evening
#     variants of the same day as duplicates.
#   - Duplicates are reported via `duplicate: True` and `duplicate_url`,
#     NOT via critical_errors. They cause a skip (exit 0), not a crash.
#   - Critical_errors is reserved for genuine factual errors only:
#     price_mismatch, fabricated_history, non_standard_card,
#     missing_required_metadata.
#   - Score now reflects duplicates: originality collapses to 0 so the
#     final score cannot misleadingly report 83/100 for a duplicate.

from config import PUBLISH_THRESHOLD, DRAFT_THRESHOLD

CRITICAL_CHECKS = [
    "price_mismatch",
    "fabricated_history",
    "non_standard_card",
    "missing_required_metadata",
]


def _find_duplicate(article, recent_posts):
    """Exact-match title lookup. Similar-but-different titles are allowed."""
    title_norm = (article.title or "").strip().lower()
    if not title_norm:
        return None
    for post in recent_posts:
        if (post.get("title") or "").strip().lower() == title_norm:
            return post
    return None


def score_article(article, current_cards, history, recent_posts):
    checks = []
    critical_errors = []

    # 1. Data accuracy (25 points)
    data_score = 25
    card_by_name = {c["name"]: c for c in current_cards}
    for claim in article.claims:
        card = card_by_name.get(claim["card"])
        if not card:
            critical_errors.append(
                f"fabricated_history: card '{claim['card']}' is not in current data"
            )
            data_score -= 10
            continue
        if claim["field"] == "price" and claim["value"] is not None:
            actual = card.get("usd")
            if actual is None or abs(actual - claim["value"]) > 0.01:
                critical_errors.append(
                    f"price_mismatch: '{claim['card']}' claimed {claim['value']} "
                    f"but current data shows {actual}"
                )
                data_score -= 10
    checks.append({
        "factor": "data_accuracy",
        "weight": 25,
        "score": max(0, data_score),
    })

    # 2. Original analysis (25 points)
    analysis_score = 0
    html_lower = article.html.lower()
    if article.article_type in ("daily_movers", "weekly_report", "monthly_report"):
        if "gainers" in html_lower or "losers" in html_lower:
            analysis_score += 10
        if "%" in article.html:
            analysis_score += 5
        if "7-day" in html_lower or "30-day" in html_lower:
            analysis_score += 5
        if "monitor" in html_lower:
            analysis_score += 5
    else:
        # Card analysis and meta analysis: base points for any structure
        analysis_score = 15
    checks.append({
        "factor": "original_analysis",
        "weight": 25,
        "score": min(25, analysis_score),
    })

    # 3. Search intent (15 points)
    intent_score = 15
    if len(article.title) > 70:
        intent_score -= 5
    if not article.meta_description:
        intent_score -= 5
    if "MTG" not in article.title and "Magic" not in article.title:
        intent_score -= 5
    checks.append({
        "factor": "search_intent",
        "weight": 15,
        "score": max(0, intent_score),
    })

    # 4. Content usefulness (15 points)
    useful = 0
    if "<table" in article.html:
        useful += 5
    if "What to Monitor" in article.html:
        useful += 5
    if "Data Sources" in article.html or "Limitations" in article.html:
        useful += 5
    checks.append({
        "factor": "content_usefulness",
        "weight": 15,
        "score": useful,
    })

    # 5. Originality (10 points) — duplicate → 0 (but not critical)
    duplicate_post = _find_duplicate(article, recent_posts)
    originality = 0 if duplicate_post else 10
    checks.append({
        "factor": "originality",
        "weight": 10,
        "score": originality,
    })

    # 6. SEO structure (10 points)
    seo = 10
    if "<h1>" not in article.html:
        seo -= 5
    if article.html.count("<h1>") > 1:
        seo -= 5
    if "internal-link" not in article.html:
        seo -= 2
    checks.append({
        "factor": "seo_structure",
        "weight": 10,
        "score": max(0, seo),
    })

    total = sum(c["score"] for c in checks)
    if total >= PUBLISH_THRESHOLD:
        grade = "publish"
    elif total >= DRAFT_THRESHOLD:
        grade = "draft"
    else:
        grade = "reject"

    return {
        "score": total,
        "grade": grade,
        "critical_errors": critical_errors,          # factual errors only
        "duplicate": duplicate_post is not None,     # new flag
        "duplicate_url": (duplicate_post or {}).get("url"),
        "checks": checks,
    }
