# bot.py (orchestrator — only the main() function changed)
import argparse
import re
import sys
from datetime import datetime, timezone

from config import get_slot_config, select_article_type
from collectors.mtg import fetch_standard_cards, validate_cards
from history.store import load_history, save_snapshot
from analysis.facts import compute_market_facts
from analysis.article_builder import build_daily_movers, build_weekly_report
from quality.scorer import score_article
from publishing.blogger import get_service, publish, list_recent_posts
from seo.meta import inject_json_ld
from thumbnails.generator import generate_thumbnail


def _embed_image(html: str, image_url: str, alt: str, date_str: str) -> str:
    figure = (
        f'<figure class="tcgnify-hero">'
        f'<img src="{image_url}" alt="{alt}" width="1280" height="720" '
        f'loading="eager" decoding="async" />'
        f'<figcaption>Snapshot: {date_str}. Card data via Scryfall.</figcaption>'
        f'</figure>'
    )
    # Insert immediately after the first </h1>
    if "</h1>" in html:
        return re.sub(r"(</h1>)", r"\1\n" + figure, html, count=1)
    return figure + html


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

    cards = fetch_standard_cards(limit=100)
    validate_cards(cards)

    history = load_history(slot_cfg.slot)
    facts = compute_market_facts(cards, history, slot_cfg.slot)

    if article_type == "weekly_report":
        article = build_weekly_report(cards, facts, slot_cfg, date_str)
    else:
        article = build_daily_movers(cards, facts, slot_cfg, date_str)

    # Evaluate quality BEFORE any network side-effect
    service = get_service()
    recent_posts = list_recent_posts(service, max_results=30)
    quality = score_article(article, cards, history, recent_posts)

    print(f"Quality score: {quality['score']}/100 → {quality['grade']}")
    for err in quality["critical_errors"]:
        print(f"CRITICAL: {err}", file=sys.stderr)

    # Snapshot is always written (history must grow even on rejection)
    save_snapshot(
        slot_cfg.slot, date_str, cards, facts,
        {"title": article.title, "type": article.article_type},
        upload=not args.dry_run,
    )

    if quality["critical_errors"]:
        print("Rejected due to critical factual error.", file=sys.stderr)
        sys.exit(1)

    if quality["grade"] == "reject":
        print("Rejected: quality score below threshold.")
        return

    # --- Thumbnail + image embed ---------------------------------------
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
        # Thumbnail failure must never block the article.
        print(f"Thumbnail generation failed: {exc}", file=sys.stderr)

    article.html = inject_json_ld(article.html, article, date_str)

    if args.dry_run:
        path = f"dry-run-{article_type}-{date_str}.html"
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(article.html)
        print(f"Dry run written to {path}")
        return

    is_draft = quality["grade"] == "draft"
    result = publish(service, article, is_draft=is_draft)
    print(result)


if __name__ == "__main__":
    main()
