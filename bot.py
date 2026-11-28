import argparse
import base64
import difflib
import html
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from PIL import Image, ImageDraw, ImageFont

BLOG_ID = os.environ.get("BLOG_ID", "")
CLIENT_ID = os.environ.get("CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("CLIENT_SECRET", "")
REFRESH_TOKEN = os.environ.get("REFRESH_TOKEN", "")
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")

GITHUB_REPO = os.environ.get("GITHUB_REPOSITORY", "MrrRaveen/tcgnify-blogger")
GITHUB_BRANCH = "main"

SCRYFALL_HEADERS = {
    "User-Agent": f"TCGnifyBloggerBot/2.0 (https://github.com/{GITHUB_REPO})",
    "Accept": "application/json;q=0.9,*/*;q=0.8",
}

LEGALITY_LABELS = {
    "legal": "Legal",
    "not_legal": "Not Legal",
    "banned": "Banned",
    "restricted": "Restricted",
}


def scryfall_get(url, params=None, timeout=30):
    """Enforces Scryfall API headers and a 100ms polite delay between requests."""
    time.sleep(0.1)
    resp = requests.get(url, params=params, headers=SCRYFALL_HEADERS, timeout=timeout)
    resp.raise_for_status()
    return resp


def map_legality(raw_value):
    """Maps raw Scryfall legality values to readable labels without defaulting missing data to Legal."""
    if raw_value is None:
        return None
    return LEGALITY_LABELS.get(str(raw_value).strip().lower())


def extract_art_crop(card):
    image_uris = card.get("image_uris")
    if isinstance(image_uris, dict) and image_uris.get("art_crop"):
        return image_uris["art_crop"]
    faces = card.get("card_faces")
    if isinstance(faces, list) and faces:
        face_uris = faces[0].get("image_uris") or {}
        if face_uris.get("art_crop"):
            return face_uris["art_crop"]
    return None


def fetch_standard_top_cards(limit=15):
    """Queries Scryfall search API directly with legal:standard sorted by USD descending."""
    params = {
        "q": "legal:standard lang:en",
        "order": "usd",
        "dir": "desc",
        "page": 1,
    }
    resp = scryfall_get("https://api.scryfall.com/cards/search", params=params, timeout=30)
    payload = resp.json()
    raw_cards = payload.get("data") or []

    cards = []
    for c in raw_cards:
        prices = c.get("prices") or {}
        usd_raw = prices.get("usd")
        if usd_raw is None:
            continue
        try:
            usd_val = float(usd_raw)
        except (ValueError, TypeError):
            continue

        foil_raw = prices.get("usd_foil")
        foil_val = None
        if foil_raw is not None:
            try:
                foil_val = float(foil_raw)
            except (ValueError, TypeError):
                foil_val = None

        legalities = c.get("legalities") or {}
        std_raw = legalities.get("standard")
        mod_raw = legalities.get("modern")
        cmd_raw = legalities.get("commander")

        std_label = map_legality(std_raw)
        mod_label = map_legality(mod_raw)
        cmd_label = map_legality(cmd_raw)

        name = (c.get("name") or "").strip()
        set_name = (c.get("set_name") or "").strip()
        set_code = (c.get("set") or "").strip().upper()
        type_line = (c.get("type_line") or "").strip()
        scryfall_id = (c.get("id") or "").strip()

        cards.append(
            {
                "id": scryfall_id,
                "name": name,
                "set": set_name,
                "set_code": set_code,
                "type_line": type_line,
                "usd": usd_val,
                "usd_foil": foil_val,
                "standard_raw": std_raw,
                "standard_label": std_label,
                "modern_label": mod_label,
                "commander_label": cmd_label,
                "art_crop": extract_art_crop(c),
            }
        )
        if len(cards) >= limit:
            break

    cards.sort(key=lambda x: x["usd"], reverse=True)
    return cards[:limit]


def validate_standard_cards(cards):
    """Step 1 & 6 validation: ensures non-empty data, no missing fields, and strict Standard legality."""
    if not cards:
        raise ValueError("Validation failed: no Standard cards returned from Scryfall.")

    for idx, c in enumerate(cards, start=1):
        if not c.get("name") or not c.get("set") or not c.get("type_line"):
            raise ValueError(f"Validation failed: card #{idx} is missing required metadata.")
        if c.get("usd") is None or c["usd"] <= 0:
            raise ValueError(f"Validation failed: card '{c.get('name')}' has missing or invalid USD price.")
        if c.get("standard_raw") != "legal" or c.get("standard_label") != "Legal":
            raise ValueError(
                f"Validation failed: card '{c.get('name')}' is not legal in Standard "
                f"(raw={c.get('standard_raw')!r}). Aborting publish."
            )
        if not c.get("modern_label") or not c.get("commander_label"):
            raise ValueError(f"Validation failed: card '{c.get('name')}' has missing format legality values.")


def load_previous_snapshot(data_dir="data", current_date=None):
    """Finds the most recent prior standard-*.json snapshot for week-over-week comparison."""
    if not os.path.isdir(data_dir):
        return None

    files = sorted(
        f for f in os.listdir(data_dir)
        if re.match(r"^standard-\d{4}-\d{2}-\d{2}\.json$", f)
    )
    candidates = []
    for fname in files:
        fdate = fname.replace("standard-", "").replace(".json", "")
        if current_date and fdate >= current_date:
            continue
        candidates.append(os.path.join(data_dir, fname))

    if not candidates:
        return None

    with open(candidates[-1], "r", encoding="utf-8") as fh:
        return json.load(fh)


def save_snapshot(cards, date_str, data_dir="data"):
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, f"standard-{date_str}.json")
    snapshot = {
        "date": date_str,
        "format": "standard",
        "cards": cards,
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(snapshot, fh, indent=2)
    return path


def compute_analysis_facts(current_cards, prev_snapshot):
    """Computes strictly factual week-over-week deltas without inventing causes."""
    curr_avg = sum(c["usd"] for c in current_cards) / len(current_cards)
    top_card = current_cards[0]

    if not prev_snapshot or not prev_snapshot.get("cards"):
        return {
            "has_prev": False,
            "prev_date": "no data",
            "curr_avg": curr_avg,
            "avg_delta": None,
            "avg_pct": None,
            "biggest_gainer": None,
            "biggest_loser": None,
            "new_entries": [c["name"] for c in current_cards],
            "dropped_cards": [],
            "legality_changes": [],
        }

    prev_cards = prev_snapshot["cards"]
    prev_date = prev_snapshot.get("date", "no data")
    prev_avg = sum(c["usd"] for c in prev_cards) / len(prev_cards) if prev_cards else curr_avg
    avg_delta = curr_avg - prev_avg
    avg_pct = ((curr_avg - prev_avg) / prev_avg * 100.0) if prev_avg else 0.0

    prev_by_name = {c["name"]: c for c in prev_cards}
    curr_by_name = {c["name"]: c for c in current_cards}

    gainers = []
    losers = []
    legality_changes = []

    for c in current_cards:
        p = prev_by_name.get(c["name"])
        if p and p.get("usd"):
            diff = c["usd"] - p["usd"]
            pct = (diff / p["usd"]) * 100.0
            entry = {"name": c["name"], "prev": p["usd"], "curr": c["usd"], "diff": diff, "pct": pct}
            if diff > 0:
                gainers.append(entry)
            elif diff < 0:
                losers.append(entry)

            if p.get("standard_label") != c.get("standard_label") or p.get("commander_label") != c.get("commander_label"):
                legality_changes.append(
                    f"{c['name']} (Standard: {p.get('standard_label') or 'no data'} -> {c.get('standard_label') or 'no data'}, "
                    f"Commander: {p.get('commander_label') or 'no data'} -> {c.get('commander_label') or 'no data'})"
                )

    gainers.sort(key=lambda x: x["diff"], reverse=True)
    losers.sort(key=lambda x: x["diff"])

    new_entries = [name for name in curr_by_name if name not in prev_by_name]
    dropped_cards = [name for name in prev_by_name if name not in curr_by_name]

    return {
        "has_prev": True,
        "prev_date": prev_date,
        "curr_avg": curr_avg,
        "avg_delta": avg_delta,
        "avg_pct": avg_pct,
        "biggest_gainer": gainers[0] if gainers else None,
        "biggest_loser": losers[0] if losers else None,
        "new_entries": new_entries,
        "dropped_cards": dropped_cards,
        "legality_changes": legality_changes,
        "top_card": top_card,
    }


def build_analysis_paragraphs(facts, current_cards, date_str):
    """Generates a 300-500 word data-driven analysis section using only computed facts."""
    top_card = current_cards[0]
    curr_avg = facts["curr_avg"]

    if not facts["has_prev"]:
        p1 = (
            f"For the week of {date_str}, {top_card['name']} from {top_card['set']} sits at the top of the "
            f"Standard Magic: The Gathering price table at ${top_card['usd']:,.2f} USD. Across all 15 ranked "
            f"Standard cards in this snapshot, the average listed USD price is ${curr_avg:,.2f} USD. Because this "
            f"run establishes the initial baseline snapshot in data/standard-{date_str}.json, week-over-week price "
            f"deltas are recorded as no data until next week's comparison run."
        )
        p2 = (
            f"Comparing week-over-week gainers and losers is currently no data since no prior Standard snapshot "
            f"existed before {date_str}. Similarly, new entries versus dropped cards and any format legality shifts "
            f"from a previous week show as no data for this baseline capture. Every card listed in this report has "
            f"been verified directly against Scryfall's Standard legality field so only Standard-legal printings appear."
        )
        p3 = (
            f"Collectors tracking Standard staples can use this baseline snapshot to see how top-priced cards "
            f"cluster near the top of the format. {top_card['name']} sets the benchmark for {date_str}, followed "
            f"by the remaining 14 highest-priced Standard cards in the table below. Future weekly runs will compare "
            f"exact dollar and percentage changes against this {date_str} baseline."
        )
        p4 = (
            f"Format legality checks in this report reflect Scryfall's current status fields for Standard, Modern, "
            f"and Commander without guessing reasons behind any price movement. Whenever a card enters or exits the "
            f"top 15 in future weeks, those exact name changes will be listed directly from the saved JSON snapshots. "
            f"All figures reflect current Scryfall price estimates and are not financial advice."
        )
        return [p1, p2, p3, p4]

    avg_delta = facts["avg_delta"]
    avg_pct = facts["avg_pct"]
    sign = "+" if avg_delta >= 0 else "-"
    abs_delta = abs(avg_delta)
    abs_pct = abs(avg_pct)

    gainer = facts["biggest_gainer"]
    if gainer:
        g_sign = "+" if gainer["diff"] >= 0 else "-"
        gainer_text = (
            f"The largest week-over-week gainer among overlapping cards since {facts['prev_date']} is "
            f"{gainer['name']}, moving from ${gainer['prev']:,.2f} USD to ${gainer['curr']:,.2f} USD "
            f"({g_sign}${abs(gainer['diff']):,.2f} USD, or {g_sign}{abs(gainer['pct']):.2f}%)."
        )
    else:
        gainer_text = f"Week-over-week gainer data since {facts['prev_date']} is no data."

    loser = facts["biggest_loser"]
    if loser:
        l_sign = "+" if loser["diff"] >= 0 else "-"
        loser_text = (
            f"On the downside, the biggest week-over-week loser since {facts['prev_date']} is {loser['name']}, "
            f"shifting from ${loser['prev']:,.2f} USD to ${loser['curr']:,.2f} USD "
            f"({l_sign}${abs(loser['diff']):,.2f} USD, or {l_sign}{abs(loser['pct']):.2f}%)."
        )
    else:
        loser_text = f"Week-over-week loser data since {facts['prev_date']} is no data."

    new_list = ", ".join(facts["new_entries"]) if facts["new_entries"] else "none"
    dropped_list = ", ".join(facts["dropped_cards"]) if facts["dropped_cards"] else "none"
    leg_changes = "; ".join(facts["legality_changes"]) if facts["legality_changes"] else "no data (no legality status changes detected)"

    p1 = (
        f"In this weekly Standard MTG price review for {date_str}, {top_card['name']} ({top_card['set']}) holds "
        f"the #1 spot at ${top_card['usd']:,.2f} USD. Compared against the {facts['prev_date']} snapshot, the "
        f"average price across the top 15 Standard cards moved from ${curr_avg - avg_delta:,.2f} USD to "
        f"${curr_avg:,.2f} USD, a change of {sign}${abs_delta:,.2f} USD ({sign}{abs_pct:.2f}%)."
    )
    p2 = f"{gainer_text} {loser_text}"
    p3 = (
        f"Looking at lineup turnover between {facts['prev_date']} and {date_str}, new entries in the top 15 "
        f"are: {new_list}. Cards that dropped out of the top 15 compared with the prior snapshot are: "
        f"{dropped_list}. These figures come strictly from comparing the two JSON snapshots and do not speculate "
        f"on market catalysts or external events."
    )
    p4 = (
        f"Format legality changes observed across tracked cards for {date_str}: {leg_changes}. Every row in the "
        f"table below is verified as Standard-legal via Scryfall, with side-by-side reference columns for Modern "
        f"and Commander. Prices shown are Scryfall market estimates only and should not be treated as financial advice."
    )
    return [p1, p2, p3, p4]


def upload_asset_to_github(repo_path, raw_bytes):
    if not GITHUB_TOKEN:
        raise RuntimeError("GITHUB_TOKEN is missing; cannot upload thumbnail asset.")

    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{repo_path}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }
    payload = {
        "message": f"Add weekly thumbnail {repo_path}",
        "content": base64.b64encode(raw_bytes).decode("ascii"),
        "branch": GITHUB_BRANCH,
    }
    existing = requests.get(f"{api_url}?ref={GITHUB_BRANCH}", headers=headers, timeout=20)
    if existing.status_code == 200:
        sha = (existing.json() or {}).get("sha")
        if sha:
            payload["sha"] = sha

    put_resp = requests.put(api_url, headers=headers, json=payload, timeout=30)
    put_resp.raise_for_status()
    return f"https://cdn.jsdelivr.net/gh/{GITHUB_REPO}@{GITHUB_BRANCH}/{repo_path}"


def load_font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "arialbd.ttf" if bold else "arial.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def generate_1200x630_thumbnail(top_card, date_str, dry_run=False):
    """Generates a 1200x630 JPEG under 150 KB and returns its CDN URL (or local path in dry-run)."""
    width, height = 1200, 630
    canvas = Image.new("RGB", (width, height), (15, 23, 42))

    art_url = top_card.get("art_crop")
    if art_url:
        try:
            art_resp = scryfall_get(art_url, timeout=20)
            art_img = Image.open(io.BytesIO(art_resp.content)).convert("RGB")
            scale = max(width / art_img.width, height / art_img.height)
            new_w, new_h = int(art_img.width * scale), int(art_img.height * scale)
            art_img = art_img.resize((new_w, new_h), Image.Resampling.LANCZOS)
            left = (new_w - width) // 2
            top = (new_h - height) // 2
            canvas = art_img.crop((left, top, left + width, top + height))
        except Exception as exc:
            print(f"Art crop fallback used: {exc}")

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw_ov = ImageDraw.Draw(overlay)
    for x in range(width):
        ratio = x / width
        alpha = int(235 * (1 - ratio * 0.65))
        draw_ov.line([(x, 0), (x, height)], fill=(10, 15, 28, alpha))

    canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    draw.rectangle([(56, 56), (68, 574)], fill=(245, 158, 11))
    font_tag = load_font(22, bold=True)
    font_title = load_font(48, bold=True)
    font_sub = load_font(28, bold=False)
    font_price = load_font(28, bold=True)

    draw.rounded_rectangle([(92, 62), (560, 106)], radius=8, fill=(245, 158, 11))
    draw.text((110, 71), f"WEEKLY STANDARD MTG • {date_str}", font=font_tag, fill=(15, 23, 42))

    draw.text((92, 138), "Most Expensive Standard", font=font_title, fill=(255, 255, 255))
    draw.text((92, 198), "MTG Cards This Week", font=font_title, fill=(255, 255, 255))

    short_name = top_card["name"][:32] + ("..." if len(top_card["name"]) > 32 else "")
    draw.text((92, 295), f"#1: {short_name}", font=font_sub, fill=(226, 232, 240))
    draw.text((92, 340), f"Set: {top_card['set'][:36]}", font=font_sub, fill=(148, 163, 184))

    draw.rounded_rectangle([(92, 415), (520, 475)], radius=10, fill=(16, 185, 129))
    draw.text((114, 430), f"${top_card['usd']:,.2f} USD", font=font_price, fill=(255, 255, 255))

    draw.text((92, 535), "Scryfall Standard Legality & Price Snapshot", font=load_font(21), fill=(148, 163, 184))

    raw_bytes = b""
    for quality in (80, 70, 60, 50, 40):
        buf = io.BytesIO()
        canvas.save(buf, format="JPEG", quality=quality, optimize=True)
        raw_bytes = buf.getvalue()
        if len(raw_bytes) <= 150_000:
            break

    if len(raw_bytes) > 150_000:
        raise ValueError(f"Thumbnail size {len(raw_bytes)} bytes exceeds 150 KB limit.")

    filename = f"standard-mtg-prices-{date_str}.jpg"
    repo_path = f"thumbnails/{filename}"
    os.makedirs("thumbnails", exist_ok=True)
    with open(repo_path, "wb") as fh:
        fh.write(raw_bytes)

    if dry_run:
        return f"thumbnails/{filename}"
    return upload_asset_to_github(repo_path, raw_bytes)


def build_title(top_card):
    """Keeps the first ~40 characters distinct and keyword-rich for Blogger's auto-generated slug."""
    base = f"Most Expensive Standard MTG Cards This Week: {top_card['name']} Leads"
    return base[:110]


def build_lead_paragraph(cards, facts, date_str):
    """Unique 140-155 character lead paragraph summarizing the week's key facts."""
    top_card = cards[0]
    avg_str = f"${facts['curr_avg']:,.2f}"
    text = (
        f"Standard MTG prices for {date_str}: {top_card['name']} leads at ${top_card['usd']:,.2f} USD "
        f"with a top-15 average of {avg_str} and verified Standard legality."
    )
    if len(text) > 155:
        text = text[:152].rsplit(" ", 1)[0] + "..."
    while len(text) < 140:
        text += " Updated weekly."
        if len(text) > 155:
            text = text[:152].rsplit(" ", 1)[0] + "..."
            break
    return text


def build_html_post(cards, facts, thumb_url, date_str):
    top_card = cards[0]
    lead_para = build_lead_paragraph(cards, facts, date_str)
    analysis_paras = build_analysis_paragraphs(facts, cards, date_str)
    title = build_title(top_card)

    rows = ""
    for rank, c in enumerate(cards, start=1):
        foil_display = f"${c['usd_foil']:,.2f}" if c.get("usd_foil") is not None else "no data"
        rows += f"""
        <tr>
          <td style="padding:10px;border-bottom:1px solid #e2e8f0;">{rank}</td>
          <td style="padding:10px;border-bottom:1px solid #e2e8f0;">
            <strong>{html.escape(c['name'])}</strong><br/>
            <span style="font-size:12px;color:#64748b;">{html.escape(c['type_line'])}</span>
          </td>
          <td style="padding:10px;border-bottom:1px solid #e2e8f0;">{html.escape(c['set'])} ({html.escape(c['set_code'])})</td>
          <td style="padding:10px;border-bottom:1px solid #e2e8f0;"><strong>${c['usd']:,.2f}</strong></td>
          <td style="padding:10px;border-bottom:1px solid #e2e8f0;">{html.escape(foil_display)}</td>
          <td style="padding:10px;border-bottom:1px solid #e2e8f0;">{html.escape(c['standard_label'])}</td>
          <td style="padding:10px;border-bottom:1px solid #e2e8f0;">{html.escape(c['modern_label'])}</td>
          <td style="padding:10px;border-bottom:1px solid #e2e8f0;">{html.escape(c['commander_label'])}</td>
        </tr>
        """

    analysis_html = "\n".join(f"<p>{html.escape(p)}</p>" for p in analysis_paras)
    alt_text = f"Most Expensive Standard MTG Cards This Week ({date_str}) featuring {top_card['name']}"

    schema = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": title,
        "description": lead_para,
        "image": [thumb_url],
        "datePublished": f"{date_str}T09:00:00Z",
    }

    return f"""
    <article style="font-family: Arial, sans-serif; line-height: 1.65; color: #1e293b;">
      <p style="font-size:13px;color:#64748b;margin-bottom:8px;">Weekly Snapshot Date: <strong>{html.escape(date_str)}</strong></p>

      <p><strong>{html.escape(lead_para)}</strong></p>

      <figure style="margin:18px 0;">
        <img src="{html.escape(thumb_url)}"
             alt="{html.escape(alt_text)}"
             width="1200" height="630"
             style="width:100%;height:auto;border-radius:8px;display:block;" />
      </figure>

      <h2>Weekly Standard MTG Market Analysis</h2>
      {analysis_html}

      <h2>How to Read This Table</h2>
      <p>
        Each row ranks a Standard-legal card from highest to lowest non-foil USD price from Scryfall. The Foil USD
        column lists foil estimates when available (or shows no data when Scryfall has no foil figure), while the
        Standard, Modern, and Commander columns show each format's mapped legality status from Scryfall's legalities object.
      </p>

      <h2>Top 15 Standard MTG Cards ({html.escape(date_str)})</h2>
      <div style="overflow-x:auto;">
        <table style="border-collapse:collapse;width:100%;font-size:14px;text-align:left;">
          <thead>
            <tr style="background:#0f172a;color:#ffffff;">
              <th style="padding:10px;">#</th>
              <th style="padding:10px;">Card &amp; Type</th>
              <th style="padding:10px;">Set</th>
              <th style="padding:10px;">USD</th>
              <th style="padding:10px;">Foil USD</th>
              <th style="padding:10px;">Standard</th>
              <th style="padding:10px;">Modern</th>
              <th style="padding:10px;">Commander</th>
            </tr>
          </thead>
          <tbody>
            {rows}
          </tbody>
        </table>
      </div>

      <h2>Frequently Asked Questions</h2>
      <h3>Which Standard MTG card has the highest price for {html.escape(date_str)}?</h3>
      <p>
        <strong>{html.escape(top_card['name'])}</strong> from {html.escape(top_card['set'])} leads the top 15 list at
        <strong>${top_card['usd']:,.2f} USD</strong>, while the top 15 average is <strong>${facts['curr_avg']:,.2f} USD</strong>.
      </p>

      <h3>How does this weekly tracker handle format legality and price snapshots?</h3>
      <p>
        Cards are queried directly with Scryfall's <code>legal:standard</code> filter and compared against the saved
        weekly snapshot ({html.escape(facts['prev_date'])}). Any missing comparison figures are reported as no data.
      </p>

      <p style="font-size:13px;color:#475569;border-top:1px solid #cbd5e1;padding-top:12px;margin-top:24px;">
        Data source: <a href="https://scryfall.com" rel="nofollow noopener">Scryfall</a>.
        All prices are estimates, not financial advice.
      </p>

      <script type="application/ld+json">{json.dumps(schema)}</script>
    </article>
    """


def strip_html(raw_html):
    no_script = re.sub(r"<script.*?>.*?</script>", " ", raw_html, flags=re.S | re.I)
    no_table = re.sub(r"<table.*?</table>", " ", no_script, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", no_table)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def run_quality_gate(title, html_content, prev_snapshot):
    """Step 6 quality gate: checks word count outside table and similarity vs previous post."""
    non_table_text = strip_html(html_content)
    words = [w for w in non_table_text.split() if re.search(r"[A-Za-z0-9]", w)]
    if len(words) < 400:
        raise ValueError(f"Quality gate failed: only {len(words)} words outside table (minimum 400 required).")

    if prev_snapshot:
        prev_title = prev_snapshot.get("title", "")
        prev_body_text = prev_snapshot.get("body_text", "")
        title_ratio = difflib.SequenceMatcher(None, title.lower(), prev_title.lower()).ratio()
        body_ratio = difflib.SequenceMatcher(None, non_table_text.lower(), prev_body_text.lower()).ratio()
        if title_ratio > 0.80 or body_ratio > 0.80:
            raise ValueError(
                f"Quality gate failed: post too similar to previous post "
                f"(title similarity={title_ratio:.2f}, body similarity={body_ratio:.2f}, threshold=0.80)."
            )

    return non_table_text


def save_draft_for_review(filename, html_content):
    with open(filename, "w", encoding="utf-8") as fh:
        fh.write(html_content)


def get_blogger_service():
    if not all([BLOG_ID, CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN]):
        raise RuntimeError("Missing BLOG_ID or OAuth credentials in environment.")
    creds = Credentials(
        token=None,
        refresh_token=REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=["https://www.googleapis.com/auth/blogger"],
    )
    return build("blogger", "v3", credentials=creds)


def main():
    parser = argparse.ArgumentParser(description="Weekly Standard MTG Blogger Publisher")
    parser.add_argument("--dry-run", action="store_true", help="Write HTML to local file without publishing")
    args = parser.parse_args()

    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    prev_snapshot = load_previous_snapshot("data", current_date=date_str)

    try:
        cards = fetch_standard_top_cards(limit=15)
        validate_standard_cards(cards)
        facts = compute_analysis_facts(cards, prev_snapshot)
        thumb_url = generate_1200x630_thumbnail(cards[0], date_str, dry_run=args.dry_run)
        title = build_title(cards[0])
        html_content = build_html_post(cards, facts, thumb_url, date_str)
        body_text = run_quality_gate(title, html_content, prev_snapshot)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        draft_path = f"draft-failed-{date_str}.html"
        fallback_html = f"<h1>Failed Draft ({html.escape(date_str)})</h1><p>{html.escape(str(exc))}</p>"
        save_draft_for_review(draft_path, fallback_html)
        print(f"Saved failure draft to {draft_path}", file=sys.stderr)
        sys.exit(1)

    snapshot_path = save_snapshot(cards, date_str, "data")
    with open(snapshot_path, "r", encoding="utf-8") as fh:
        snap_data = json.load(fh)
    snap_data["title"] = title
    snap_data["body_text"] = body_text
    with open(snapshot_path, "w", encoding="utf-8") as fh:
        json.dump(snap_data, fh, indent=2)

    if args.dry_run:
        dry_file = f"dry-run-{date_str}.html"
        save_draft_for_review(dry_file, html_content)
        print(f"Dry run complete. HTML written to {dry_file}")
        return

    service = get_blogger_service()
    # Blogger API v3 Post resource does not support a dedicated searchDescription field or custom permalink;
    # the 140-155 char lead paragraph is placed at the top of the post body instead.
    post_body = {
        "kind": "blogger#post",
        "blog": {"id": BLOG_ID},
        "title": title,
        "content": html_content,
        "labels": ["MTG Standard", "MTG Prices", "TCG Market", "Format Legality"],
    }
    created = service.posts().insert(blogId=BLOG_ID, body=post_body, isDraft=False).execute()
    print("Published weekly post:", created.get("url"))


if __name__ == "__main__":
    main()
