# analysis/article_builder.py
#
# Changes from previous version:
#   - build_daily_movers() uses slot_cfg.title_prefix so morning and evening
#     titles are distinct.
#   - Fallback title (no gainers yet) includes the slot badge text so that
#     morning and evening can never collide on the same date.
#   - Slug includes slot distinction ("price-movers" vs "foil-price-movers")
#     to prevent Blogger slug collisions.
#   - meta_description uses slot_cfg.price_label.

import html
from dataclasses import dataclass, field


@dataclass
class Article:
    title: str
    html: str
    meta_description: str
    slug: str
    labels: list
    article_type: str
    referenced_cards: list = field(default_factory=list)
    claims: list = field(default_factory=list)
    image_url: str = ""
    image_alt: str = ""


def _fmt_price(value, label="USD"):
    return f"${value:,.2f} {label}" if value is not None else "no data"


def _table_rows(items, price_field, label):
    rows = []
    for idx, item in enumerate(items, 1):
        rows.append(
            f"<tr><td>{idx}</td>"
            f"<td>{html.escape(item['name'])}</td>"
            f"<td>{_fmt_price(item.get('curr'), label)}</td>"
            f"<td>{item.get('pct', 0):+.2f}%</td></tr>"
        )
    return "".join(rows)


# ---------------------------------------------------------------------------
# Daily movers (morning + evening)
# ---------------------------------------------------------------------------

def build_daily_movers(cards, facts, slot_cfg, date_str):
    gainers = facts.get("gainers", [])[:5]
    losers = facts.get("losers", [])[:5]

    prefix = getattr(slot_cfg, "title_prefix", "MTG Standard Price Movers")

    if gainers:
        title = f"{prefix}: {gainers[0]['name']} Gains {gainers[0]['pct']:.1f}%"
    else:
        # No prior snapshot yet — include the slot badge so morning and
        # evening cannot generate the same title on the same date.
        slot_label = getattr(slot_cfg, "badge_text", slot_cfg.slot).title()
        title = f"{prefix} — {date_str} ({slot_label})"

    price_label = getattr(slot_cfg, "price_label", "USD")
    meta = (
        f"Daily {price_label} MTG Standard price movements for {date_str}. "
        f"See the biggest gainers, losers, and what to monitor next."
    )[:155]

    gainer_rows = _table_rows(gainers, slot_cfg.price_field, price_label)
    loser_rows = _table_rows(losers, slot_cfg.price_field, price_label)

    body = f"""
    <h1>{html.escape(title)}</h1>
    <p>Snapshot date: {html.escape(date_str)}. This report covers Standard-legal
    English cards tracked by TCGnify and compares the latest recorded prices with
    available prior snapshots. Where no prior snapshot exists, the comparison is
    explicitly marked as unavailable.</p>

    <h2>Biggest Gainers</h2>
    <table>
      <thead><tr><th>#</th><th>Card</th><th>Price</th><th>Change</th></tr></thead>
      <tbody>{gainer_rows or '<tr><td colspan="4">No gainer data available yet.</td></tr>'}</tbody>
    </table>

    <h2>Biggest Losers</h2>
    <table>
      <thead><tr><th>#</th><th>Card</th><th>Price</th><th>Change</th></tr></thead>
      <tbody>{loser_rows or '<tr><td colspan="4">No loser data available yet.</td></tr>'}</tbody>
    </table>

    <h2>What to Monitor</h2>
    <p>Monitor the cards above for continued momentum or reversal. A single-day
    move is not a trend. The 7-day and 30-day comparisons will become more useful
    as TCGnify accumulates daily snapshots.</p>

    <h2>Data Sources and Limitations</h2>
    <p>Prices are estimates from Scryfall. Legality is verified against Scryfall's
    legalities object. TCGnify does not invent historical prices or claim a cause
    for a movement unless a verified source is available.</p>
    """

    claims = [
        {"card": c["name"], "field": "price", "value": c["curr"]}
        for c in gainers + losers
    ]

    slug_suffix = "foil-price-movers" if slot_cfg.slot == "evening" else "price-movers"

    return Article(
        title=title,
        html=body,
        meta_description=meta,
        slug=f"mtg-standard-{slug_suffix}-{date_str}",
        labels=list(slot_cfg.labels),
        article_type="daily_movers",
        referenced_cards=[c["name"] for c in gainers + losers],
        claims=claims,
        image_alt=f"MTG Standard price movers chart for {date_str}",
    )


# ---------------------------------------------------------------------------
# Weekly report
# ---------------------------------------------------------------------------

def build_weekly_report(cards, facts, slot_cfg, date_str):
    gainers = facts.get("gainers_7d", [])[:5]
    losers = facts.get("losers_7d", [])[:5]
    price_label = getattr(slot_cfg, "price_label", "USD")

    title = f"MTG Standard Weekly Market Report — Week Ending {date_str}"

    body = f"""
    <h1>{html.escape(title)}</h1>
    <p>This weekly report summarises the strongest 7-day movements among the
    Standard cards tracked by TCGnify. Comparisons use the closest available
    snapshot to seven days before the report date. If a seven-day snapshot is
    not yet available, the comparison is marked as unavailable.</p>

    <h2>Weekly Gainers</h2>
    <table>
      <tbody>{_table_rows(gainers, slot_cfg.price_field, price_label)
               or '<tr><td colspan="4">Insufficient 7-day history.</td></tr>'}</tbody>
    </table>

    <h2>Weekly Losers</h2>
    <table>
      <tbody>{_table_rows(losers, slot_cfg.price_field, price_label)
               or '<tr><td colspan="4">Insufficient 7-day history.</td></tr>'}</tbody>
    </table>

    <h2>Trend Notes</h2>
    <p>Use this report to identify sustained movement rather than one-day noise.
    TCGnify records every snapshot; the value of this report increases as the
    history grows.</p>

    <h2>What to Monitor</h2>
    <p>Watch whether the weekly trends continue into the next week, or reverse.
    A single week is not a market cycle.</p>

    <h2>Data Sources and Limitations</h2>
    <p>Prices are estimates from Scryfall. TCGnify does not invent historical
    prices or claim a cause for a movement without a verified source.</p>
    """

    return Article(
        title=title,
        html=body,
        meta_description=f"Weekly MTG Standard price report for week ending {date_str}.",
        slug=f"mtg-standard-weekly-report-{date_str}",
        labels=["MTG Standard", "MTG Weekly Report", "TCG Market"],
        article_type="weekly_report",
        referenced_cards=[c["name"] for c in gainers + losers],
        claims=[
            {"card": c["name"], "field": "price", "value": c["curr"]}
            for c in gainers + losers
        ],
    )


# ---------------------------------------------------------------------------
# Card analysis
# ---------------------------------------------------------------------------

def build_card_analysis(card, history, facts, date_str):
    title = f"Why Is {card['name']} Moving? Price History and Standard Legality"

    rows = []
    for snap in history[-30:]:
        for c in snap.get("cards", []):
            if c["name"] == card["name"]:
                rows.append(
                    f"<tr><td>{snap['date']}</td><td>{_fmt_price(c.get('usd'))}</td></tr>"
                )
                break

    body = f"""
    <h1>{html.escape(title)}</h1>
    <p>{html.escape(card['name'])} ({html.escape(card['set'])}) is a
    {html.escape(card['rarity'])} card with a current USD price of
    {_fmt_price(card.get('usd'))}. This analysis uses only recorded TCGnify
    snapshots and verified Scryfall data.</p>

    <h2>Price History</h2>
    <table>
      <tbody>{''.join(rows) or '<tr><td colspan="2">No history recorded yet.</td></tr>'}</tbody>
    </table>

    <h2>Standard Legality</h2>
    <p>Standard status: <strong>{html.escape(card.get('standard_label') or 'no data')}</strong>.
    Modern: {html.escape(card.get('modern_label') or 'no data')}.
    Commander: {html.escape(card.get('commander_label') or 'no data')}.</p>

    <h2>What to Monitor</h2>
    <p>Watch whether the price movement continues over the next 7 and 30 days,
    and whether any official format announcement changes the card's legality or
    competitive context.</p>

    <h2>Data Sources and Limitations</h2>
    <p>Prices are estimates from Scryfall. TCGnify does not invent historical
    prices or claim a cause for a movement without a verified source.</p>
    """

    return Article(
        title=title,
        html=body,
        meta_description=f"Price history and Standard legality analysis for {card['name']}.",
        slug=f"mtg-card-analysis-{date_str}-{card['name'].lower().replace(' ', '-')[:40]}",
        labels=["MTG Card Analysis", "MTG Standard", card["name"]],
        article_type="card_analysis",
        referenced_cards=[card["name"]],
        claims=[{"card": card["name"], "field": "price", "value": card.get("usd")}],
    )
