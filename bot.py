import argparse
import os
import re
import sys
from datetime import datetime, timezone

from config import get_slot_config, select_article_type
from collectors.mtg import fetch_standard_cards, validate_cards
from history.store import load_history, save_snapshot
from analysis.facts import compute_market_facts
from analysis.article_builder import (
    build_daily_movers,
    build_weekly_report,
    build_card_analysis,
)
from quality.scorer import score_article
from publishing.blogger import get_service, publish, list_recent_posts
from seo.meta import inject_json_ld
from thumbnails.generator import generate_thumbnail


# ---------------------------------------------------------------------------
# Logging helpers (GitHub Actions annotations)
# ---------------------------------------------------------------------------

def _notice(msg):
    if os.getenv("GITHUB_ACTIONS") == "true":
        print(f"::notice::{msg}")
    else:
        print(msg)


def _error(msg):
    if os.getenv("GITHUB_ACTIONS") == "true":
        print(f"::error::{msg}")
    else:
        print(msg, file=sys.stderr)


def _warn(msg):
    if os.getenv("GITHUB_ACTIONS") == "true":
        print(f"::warning::{msg}")
    else:
        print(f"WARN: {msg}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _already_published_today(recent_posts, slot_cfg, date_str):
    """Has this slot already produced a post for this date?"""
    slot_token = getattr(slot_cfg, "badge_text", slot_cfg.slot).split()[0].lower()
    for post in recent_posts:
        title = (post.get("title") or "").lower()
        if date_str in title and slot_token in title:
            return post
    return None


def _insufficient_data(article_type, facts):
    """Skip thin articles when not enough real history exists to analyse."""
    if article_type in ("daily_movers", "daily_movers_foil"):
        return not facts.get("has_prev")
    if article_type == "weekly_report":
        return not facts.get("changes_7d")
    if article_type == "monthly_report":
        return not facts.get("changes_30d")
    return False


def _build_article(article_type, cards, facts, slot_cfg, date_str, history):
    if article_type == "weekly_report":
        return build_weekly_report(cards, facts, slot_cfg, date_str)
    if article_type == "card_analysis":
        return build_card_analysis(cards[0], history, facts, date_str)
    # daily_movers, daily_movers_foil, monthly_report → daily builder
    return build_daily_movers(cards, facts, slot_cfg, date_str)


def _embed_image(html, image_url, alt, date_str):
    figure = (
        f'<figure class="tcgnify-hero">'
        f'<img src="{image_url}" alt="{alt}" width="1280" height="720" '
        f'loading="eager" decoding="async" />'
        f'<figcaption>Snapshot: {date_str}. Card data via Scryfall.</figcaption>'
        f'</figure>'
    )
    if "</h1>" in html:
        return re.sub(r"(</h1>)", r"\1\n" + figure, html, count=1)
    return figure + html


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--slot", choices=["morning", "evening"])
    parser.add_argument("--article-type")
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    date_str = now.strftime("%Y-%m-%d")
    slot_cfg = get_slot_config(now.hour, args.slot)
    article_type = args.article_type or select_article_type(now, slot_cfg)

    # ---- 1. Collect card data ----
    try:
        cards = fetch_standard_cards(limit=100)
        validate_cards(cards)
    except Exception as exc:
        _error(f"Scryfall collection failed: {exc}")
        sys.exit(1)

    history = load_history(slot_cfg.slot)
    facts = compute_market_facts(cards, history, slot_cfg.slot)

    # ---- 2. Build article (cheap, no network) ----
    article = _build_article(article_type, cards, facts, slot_cfg, date_str, history)

    # ---- 3. Save snapshot EARLY so history grows even on any skip ----
    try:
        save_snapshot(
            slot_cfg.slot,
            date_str,
            cards,
            facts,
            {"title": article.title, "type": article.article_type},
            upload=not args.dry_run,
        )
    except Exception as exc:
        _warn(f"Snapshot save failed (continuing): {exc}")

    # ---- 4. Blogger service ----
    try:
        service = get_service()
        recent_posts = list_recent_posts(service, max_results=30)
    except Exception as exc:
        _error(f"Blogger API error during startup: {exc}")
        sys.exit(1)

    # ---- 5. Idempotency guard: this slot already published today? ----
    if not args.dry_run:
        existing = _already_published_today(recent_posts, slot_cfg, date_str)
        if existing:
            _notice(
                f"Skipping: slot '{slot_cfg.slot}' already published on {date_str} "
                f"→ {existing.get('url')}"
            )
            return  # exit 0

    # ---- 6. Insufficient-data guard: skip thin articles ----
    if _insufficient_data(article.article_type, facts):
        _notice(
            f"Skipping: insufficient history for article type "
            f"'{article.article_type}'. Snapshot was saved; will publish once "
            f"comparisons are available."
        )
        return  # exit 0

    # ---- 7. Quality gate ----
    quality = score_article(article, cards, history, recent_posts)
    print(f"Quality score: {quality['score']}/100 → {quality['grade']}")

    # (A) Critical factual error → fail the job
    if quality["critical_errors"]:
        for err in quality["critical_errors"]:
            _error(err)
        _error("Rejected: critical factual error. Job fails on purpose.")
        sys.exit(1)

    # (B) Duplicate → skip (idempotent, exit 0)
    if quality.get("duplicate"):
        _notice(
            f"Skipping: duplicate of {quality['duplicate_url']}. "
            f"Expected on retries or repeated scheduled runs."
        )
        return  # exit 0

    # (C) Quality too low → skip (exit 0)
    if quality["grade"] == "reject":
        _notice(
            f"Skipping: quality score {quality['score']} below reject threshold. "
            f"No post was created."
        )
        return  # exit 0

    # ---- 8. Thumbnail + image embed (never fatal) ----
    try:
        focus = cards[0]
        focus_change = None
        if facts.get("gainers"):
            focus_name = facts["gainers"][0]["name"]
            focus = next((c for c in cards if c["name"] == focus_name), focus)
            focus_change = facts["gainers"][0]["pct"]
        image_url = generate_thumbnail(
            focus["name"],
            focus.get(slot_cfg.price_field) or focus.get("usd"),
            focus_change,
            date_str,
            slot_cfg,
            dry_run=args.dry_run,
        )
        alt = f"{focus['name']} price movement for {date_str}"
        article.html = _embed_image(article.html, image_url, alt, date_str)
        article.image_url = image_url
        article.image_alt = alt
    except Exception as exc:
        _warn(f"Thumbnail generation failed (continuing without image): {exc}")

    # ---- 9. SEO: inject JSON-LD ----
    article.html = inject_json_ld(article.html, article, date_str)

    # ---- 10. Dry run → write file and exit 0 ----
    if args.dry_run:
        path = f"dry-run-{article_type}-{date_str}.html"
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(article.html)
        _notice(f"Dry run written to {path}")
        return  # exit 0

    # ---- 11. Publish ----
    is_draft = quality["grade"] == "draft"
    try:
        result = publish(service, article, is_draft=is_draft)
    except Exception as exc:
        _error(f"Blogger publish failed: {exc}")
        sys.exit(1)

    print(result)
    return  # exit 0


if __name__ == "__main__":
    main()
