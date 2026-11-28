import argparse
import sys
from datetime import datetime, timezone
from config import get_slot_config, select_article_type
from collectors.mtg import fetch_standard_cards, validate_cards
from history.store import load_history, load_previous_snapshot, save_snapshot
from analysis.facts import compute_market_facts
from analysis.article_builder import build_daily_movers, build_weekly_report
from quality.scorer import score_article
from publishing.blogger import get_service, publish, list_recent_posts
from seo.meta import inject_json_ld
from thumbnails.generator import generate_thumbnail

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

    service = get_service()
    recent_posts = list_recent_posts(service, max_results=30)
    quality = score_article(article, cards, history, recent_posts)

    print(f"Quality score: {quality['score']}/100 → {quality['grade']}")
    for err in quality["critical_errors"]:
        print(f"CRITICAL: {err}", file=sys.stderr)

    # Save snapshot regardless of quality so history grows.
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

    article.html = inject_json_ld(article.html, article, date_str)

    if args.dry_run:
        with open(f"dry-run-{article_type}-{date_str}.html", "w", encoding="utf-8") as fh:
            fh.write(article.html)
        print(f"Dry run written to dry-run-{article_type}-{date_str}.html")
        return

    is_draft = quality["grade"] == "draft"
    result = publish(service, article, is_draft=is_draft)
    print(result)

if __name__ == "__main__":
    main()
