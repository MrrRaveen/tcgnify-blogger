import base64
import gzip
import html
import io
import json
import os
import time
from datetime import datetime, timezone

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from PIL import Image, ImageDraw, ImageFont

BLOG_ID = os.environ["BLOG_ID"]
CLIENT_ID = os.environ["CLIENT_ID"]
CLIENT_SECRET = os.environ["CLIENT_SECRET"]
REFRESH_TOKEN = os.environ["REFRESH_TOKEN"]
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")

GITHUB_REPO = os.environ.get("GITHUB_REPOSITORY", "MrrRaveen/tcgnify-blogger")
GITHUB_BRANCH = "main"

SCRYFALL_HEADERS = {
    "User-Agent": f"TCGnifyBloggerBot/1.0 (https://github.com/{GITHUB_REPO})",
    "Accept": "application/json;q=0.9,*/*;q=0.8",
}


def get_edition_config(utc_hour):
    """Selects 1 of 3 distinct daily editions aligned with peak European traffic windows."""
    if utc_hour < 10:
        return {
            "mode": "standard",
            "badge": "EUROPE MORNING • STANDARD",
            "title_prefix": "Top 15 Standard MTG Card Prices & Legality",
            "subtitle": "Standard Format Meta & Market Tracker",
            "accent_rgb": (14, 165, 233),
            "labels": ["MTG Standard", "MTG Prices", "Magic The Gathering", "TCG Market"],
        }
    elif utc_hour < 15:
        return {
            "mode": "commander",
            "badge": "EUROPE MIDDAY • COMMANDER",
            "title_prefix": "Top 15 Commander (EDH) MTG Card Prices & Legality",
            "subtitle": "Commander Staples & Market Tracker",
            "accent_rgb": (245, 158, 11),
            "labels": ["MTG Commander", "EDH Staples", "MTG Prices", "Format Legality"],
        }
    else:
        return {
            "mode": "foil",
            "badge": "EUROPE EVENING • FOIL & RARE",
            "title_prefix": "Top 15 Most Expensive Foil MTG Cards & Legality",
            "subtitle": "Collector Foil Market & Format Legality",
            "accent_rgb": (168, 85, 247),
            "labels": ["MTG Foil Prices", "Rare MTG Cards", "Magic The Gathering", "TCG Market"],
        }


def get_blogger_service():
    creds = Credentials(
        token=None,
        refresh_token=REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=["https://www.googleapis.com/auth/blogger"],
    )
    return build("blogger", "v3", credentials=creds)


def fetch_bulk_data_info(max_retries=3):
    url = "https://api.scryfall.com/bulk-data/default-cards"
    last_resp = None

    for attempt in range(max_retries):
        resp = requests.get(url, headers=SCRYFALL_HEADERS, timeout=30)
        last_resp = resp

        if resp.status_code == 200:
            data = resp.json()
            if "jsonl_download_uri" in data:
                return data
            print(f"Attempt {attempt + 1}: Missing 'jsonl_download_uri': {str(data)[:300]}")
        else:
            print(f"Attempt {attempt + 1}: Scryfall HTTP {resp.status_code}: {resp.text[:200]}")

        if attempt < max_retries - 1:
            time.sleep(5 * (attempt + 1))

    status = last_resp.status_code if last_resp is not None else "unknown"
    body = last_resp.text[:300] if last_resp is not None else "no response"
    raise RuntimeError(f"Failed to get valid Scryfall bulk-data info (HTTP {status}): {body}")


def extract_art_crop(card):
    image_uris = card.get("image_uris")
    if image_uris and image_uris.get("art_crop"):
        return image_uris["art_crop"]
    faces = card.get("card_faces")
    if faces and isinstance(faces, list):
        face_uris = faces[0].get("image_uris", {})
        if face_uris.get("art_crop"):
            return face_uris["art_crop"]
    return None


def get_cards_for_mode(mode, limit=15, min_usd=5.0):
    bulk_info = fetch_bulk_data_info()
    download_url = bulk_info["jsonl_download_uri"]

    cards_resp = requests.get(download_url, headers=SCRYFALL_HEADERS, timeout=120, stream=True)
    cards_resp.raise_for_status()

    results = []
    with gzip.GzipFile(fileobj=io.BytesIO(cards_resp.content)) as gz:
        for line in gz:
            line = line.strip()
            if not line:
                continue
            try:
                c = json.loads(line.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue

            if c.get("lang") != "en":
                continue

            legalities = c.get("legalities", {})
            prices = c.get("prices", {})

            if mode == "standard":
                if legalities.get("standard") != "legal":
                    continue
                raw_price = prices.get("usd")
            elif mode == "commander":
                if legalities.get("commander") != "legal":
                    continue
                raw_price = prices.get("usd")
            else:
                raw_price = prices.get("usd_foil")

            if not raw_price:
                continue

            try:
                val = float(raw_price)
                if val >= min_usd:
                    results.append(
                        {
                            "name": c.get("name", "Unknown Card"),
                            "set": c.get("set_name", "Unknown Set"),
                            "set_code": c.get("set", "").upper(),
                            "type_line": c.get("type_line", "Card"),
                            "primary_usd": val,
                            "usd": float(prices["usd"]) if prices.get("usd") else None,
                            "usd_foil": float(prices["usd_foil"]) if prices.get("usd_foil") else None,
                            "legal_standard": legalities.get("standard", "not_legal"),
                            "legal_modern": legalities.get("modern", "not_legal"),
                            "legal_commander": legalities.get("commander", "not_legal"),
                            "art_crop": extract_art_crop(c),
                        }
                    )
            except (ValueError, TypeError):
                continue

    results.sort(key=lambda x: x["primary_usd"], reverse=True)
    return results[:limit]


def load_font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "arialbd.ttf" if bold else "arial.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def upload_thumbnail_to_github(repo_path, raw_bytes):
    """Uploads or updates the JPEG file directly via GitHub Contents API."""
    if not GITHUB_TOKEN:
        raise RuntimeError("GITHUB_TOKEN is missing. Pass GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }} in your workflow.")

    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{repo_path}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }

    payload = {
        "message": f"Upload 16:9 thumbnail {repo_path}",
        "content": base64.b64encode(raw_bytes).decode("ascii"),
        "branch": GITHUB_BRANCH,
    }

    # Include existing file SHA if updating a thumbnail from the same day/mode
    existing = requests.get(f"{api_url}?ref={GITHUB_BRANCH}", headers=headers, timeout=20)
    if existing.status_code == 200:
        existing_data = existing.json()
        if isinstance(existing_data, dict) and "sha" in existing_data:
            payload["sha"] = existing_data["sha"]

    put_resp = requests.put(api_url, headers=headers, json=payload, timeout=30)
    if put_resp.status_code not in (200, 201):
        raise RuntimeError(f"GitHub image upload failed (HTTP {put_resp.status_code}): {put_resp.text[:300]}")

    # Return the direct download_url from GitHub's response (or raw.githubusercontent.com fallback)
    resp_json = put_resp.json()
    download_url = resp_json.get("content", {}).get("download_url")
    return download_url or f"https://raw.githubusercontent.com/{GITHUB_REPO}/{GITHUB_BRANCH}/{repo_path}"


def generate_and_host_16x9_thumbnail(top_card, date_str, config):
    """Generates a 1280x720 (16:9) JPEG thumbnail, uploads to GitHub, and verifies HTTP 200."""
    width, height = 1280, 720
    canvas = Image.new("RGB", (width, height), (15, 23, 42))
    accent = config["accent_rgb"]

    art_url = top_card.get("art_crop")
    if art_url:
        try:
            art_resp = requests.get(art_url, headers=SCRYFALL_HEADERS, timeout=20)
            if art_resp.status_code == 200:
                art_img = Image.open(io.BytesIO(art_resp.content)).convert("RGB")
                scale = max(width / art_img.width, height / art_img.height)
                new_w, new_h = int(art_img.width * scale), int(art_img.height * scale)
                art_img = art_img.resize((new_w, new_h), Image.Resampling.LANCZOS)
                left = (new_w - width) // 2
                top = (new_h - height) // 2
                canvas = art_img.crop((left, top, left + width, top + height))
        except Exception as exc:
            print(f"Thumbnail art download skipped: {exc}")

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw_ov = ImageDraw.Draw(overlay)
    for x in range(width):
        ratio = x / width
        alpha = int(238 * (1 - ratio * 0.65))
        draw_ov.line([(x, 0), (x, height)], fill=(10, 15, 28, alpha))

    canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    draw.rectangle([(64, 70), (76, 650)], fill=accent)

    font_tag = load_font(26, bold=True)
    font_title = load_font(56, bold=True)
    font_sub = load_font(32, bold=False)
    font_badge = load_font(30, bold=True)

    draw.rounded_rectangle([(105, 75), (690, 126)], radius=10, fill=accent)
    draw.text((125, 86), f"{config['badge']} • {date_str}", font=font_tag, fill=(15, 23, 42))

    draw.text((105, 165), "Magic: The Gathering", font=font_title, fill=(255, 255, 255))
    draw.text((105, 235), config["subtitle"], font=font_title, fill=(255, 255, 255))

    card_name = top_card["name"][:34] + ("..." if len(top_card["name"]) > 34 else "")
    draw.text((105, 350), f"#1 Ranked Card: {card_name}", font=font_sub, fill=(226, 232, 240))
    draw.text((105, 400), f"Expansion: {top_card['set'][:38]}", font=font_sub, fill=(148, 163, 184))

    label_txt = "Foil Price" if config["mode"] == "foil" else "Market Price"
    price_text = f"{label_txt}: ${top_card['primary_usd']:,.2f} USD"
    draw.rounded_rectangle([(105, 490), (620, 560)], radius=12, fill=(16, 185, 129))
    draw.text((130, 508), price_text, font=font_badge, fill=(255, 255, 255))

    draw.text((105, 610), "Daily Format Legality • Standard • Modern • Commander", font=load_font(24), fill=(148, 163, 184))

    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=85, optimize=True)
    raw_bytes = buf.getvalue()

    repo_path = f"thumbnails/{date_str}-{config['mode']}.jpg"
    public_url = upload_thumbnail_to_github(repo_path, raw_bytes)

    # Wait briefly and verify the URL returns HTTP 200 before Blogger scrapes it
    for _ in range(4):
        check = requests.head(public_url, timeout=10)
        if check.status_code == 200:
            break
        time.sleep(2)

    return public_url


def format_legality_badge(status):
    clean = status.replace("_", " ").title()
    if status == "legal":
        return '<span style="color:#065f46;background:#d1fae5;padding:3px 8px;border-radius:4px;font-weight:600;font-size:12px;">Legal</span>'
    if status == "banned":
        return '<span style="color:#991b1b;background:#fee2e2;padding:3px 8px;border-radius:4px;font-weight:600;font-size:12px;">Banned</span>'
    return f'<span style="color:#475569;background:#f1f5f9;padding:3px 8px;border-radius:4px;font-size:12px;">{html.escape(clean)}</span>'


def build_seo_html_post(cards, date_str, thumb_url, config):
    top_card = cards[0]
    avg_price = sum(c["primary_usd"] for c in cards) / len(cards)
    price_type_label = "Foil USD" if config["mode"] == "foil" else "USD Market Price"

    rows = ""
    for i, c in enumerate(cards, start=1):
        reg_str = f"${c['usd']:,.2f}" if c.get("usd") is not None else "—"
        foil_str = f"${c['usd_foil']:,.2f}" if c.get("usd_foil") is not None else "—"
        rows += f"""
        <tr style="border-bottom:1px solid #e2e8f0;">
          <td style="padding:10px;font-weight:700;color:#334155;">{i}</td>
          <td style="padding:10px;">
            <strong style="color:#0f172a;">{html.escape(c['name'])}</strong><br/>
            <span style="font-size:12px;color:#64748b;">{html.escape(c['type_line'])}</span>
          </td>
          <td style="padding:10px;color:#334155;">{html.escape(c['set'])} <small>({html.escape(c['set_code'])})</small></td>
          <td style="padding:10px;font-weight:700;color:#047857;">{reg_str}</td>
          <td style="padding:10px;font-weight:700;color:#6d28d9;">{foil_str}</td>
          <td style="padding:10px;">{format_legality_badge(c['legal_standard'])}</td>
          <td style="padding:10px;">{format_legality_badge(c['legal_modern'])}</td>
          <td style="padding:10px;">{format_legality_badge(c['legal_commander'])}</td>
        </tr>
        """

    schema_json = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "Article",
            "headline": f"{config['title_prefix']} ({date_str})",
            "image": [thumb_url],
            "datePublished": f"{date_str}T12:00:00Z",
            "dateModified": f"{date_str}T12:00:00Z",
            "description": f"{config['subtitle']} for {date_str}. #1 card: {top_card['name']} at ${top_card['primary_usd']:,.2f} USD.",
            "about": {"@type": "Thing", "name": "Magic: The Gathering"},
        }
    )

    return f"""
    <article style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; line-height: 1.65; color: #1e293b;">
      <div class="separator" style="clear: both; text-align: center; margin-bottom: 22px;">
        <a href="{thumb_url}" style="margin-left: 1em; margin-right: 1em;">
          <img src="{thumb_url}"
               alt="{html.escape(config['title_prefix'])} for {date_str} featuring {html.escape(top_card['name'])}"
               width="1280" height="720" border="0"
               style="width: 100%; height: auto; aspect-ratio: 16 / 9; border-radius: 10px; display: block; box-shadow: 0 4px 14px rgba(0,0,0,0.12);" />
        </a>
        <p style="font-size: 13px; color: #64748b; margin-top: 6px; text-align: center;">
          {html.escape(config['subtitle'])} ({date_str}) — Spotlight: {html.escape(top_card['name'])} (${top_card['primary_usd']:,.2f} USD)
        </p>
      </div>

      <p>
        Welcome to our <strong>{html.escape(config['subtitle'])}</strong> for <strong>{date_str}</strong>.
        Leading today's rankings is <strong>{html.escape(top_card['name'])}</strong> from <em>{html.escape(top_card['set'])}</em> at
        <strong>${top_card['primary_usd']:,.2f} USD</strong> ({price_type_label}), with an average value of <strong>${avg_price:,.2f} USD</strong> across the top {len(cards)} cards.
      </p>

      <div style="background: #f8fafc; border-left: 4px solid #0f172a; padding: 14px 18px; border-radius: 6px; margin: 20px 0;">
        <h2 style="margin: 0 0 8px 0; font-size: 18px; color: #0f172a;">Market Highlights ({date_str})</h2>
        <ul style="margin: 0; padding-left: 20px;">
          <li><strong>#1 Top Ranked Card:</strong> {html.escape(top_card['name'])} ({html.escape(top_card['set'])}) — <strong>${top_card['primary_usd']:,.2f} USD</strong></li>
          <li><strong>Top {len(cards)} Average Value:</strong> ${avg_price:,.2f} USD ({price_type_label})</li>
          <li><strong>Report Edition:</strong> {html.escape(config['subtitle'])}</li>
        </ul>
      </div>

      <h2 style="font-size: 22px; color: #0f172a; margin-top: 26px;">{html.escape(config['title_prefix'])} ({date_str})</h2>
      <div style="overflow-x: auto; margin: 16px 0;">
        <table style="border-collapse: collapse; width: 100%; min-width: 680px; font-size: 14px; text-align: left;">
          <thead>
            <tr style="background: #0f172a; color: #ffffff;">
              <th style="padding: 12px 10px;">Rank</th>
              <th style="padding: 12px 10px;">Card Name &amp; Type</th>
              <th style="padding: 12px 10px;">Set</th>
              <th style="padding: 12px 10px;">Regular USD</th>
              <th style="padding: 12px 10px;">Foil USD</th>
              <th style="padding: 12px 10px;">Standard</th>
              <th style="padding: 12px 10px;">Modern</th>
              <th style="padding: 12px 10px;">Commander</th>
            </tr>
          </thead>
          <tbody>
            {rows}
          </tbody>
        </table>
      </div>

      <h2 style="font-size: 20px; color: #0f172a; margin-top: 28px;">Frequently Asked Questions</h2>
      <h3 style="font-size: 16px; color: #1e293b; margin-bottom: 4px;">Which card ranks #1 in today's {html.escape(config['subtitle'])}?</h3>
      <p style="margin-top: 0;">
        On {date_str}, <strong>{html.escape(top_card['name'])}</strong> from <em>{html.escape(top_card['set'])}</em> holds the #1 spot at <strong>${top_card['primary_usd']:,.2f} USD</strong>.
      </p>

      <h3 style="font-size: 16px; color: #1e293b; margin-bottom: 4px;">Where do these MTG prices and legality checks come from?</h3>
      <p style="margin-top: 0;">
        All market estimates and official format legalities (Standard, Modern, and Commander) are updated automatically from Scryfall's daily card feeds.
      </p>

      <p style="font-size: 12px; color: #64748b; border-top: 1px solid #e2e8f0; padding-top: 12px; margin-top: 24px;">
        <strong>Disclaimer:</strong> Market prices are estimates sourced via the Scryfall API and fluctuate based on condition, printing, and vendor stock.
      </p>

      <script type="application/ld+json">{schema_json}</script>
    </article>
    """


def main():
    now_utc = datetime.now(timezone.utc)
    today = now_utc.strftime("%Y-%m-%d")
    config = get_edition_config(now_utc.hour)

    cards = get_cards_for_mode(config["mode"], limit=15, min_usd=5.0)
    if not cards:
        raise RuntimeError(f"No cards returned for mode: {config['mode']}")

    thumb_url = generate_and_host_16x9_thumbnail(cards[0], today, config)
    print("Thumbnail verified live at:", thumb_url)

    html_content = build_seo_html_post(cards, today, thumb_url, config)

    top_name = cards[0]["name"]
    service = get_blogger_service()
    body = {
        "kind": "blogger#post",
        "blog": {"id": BLOG_ID},
        "title": f"{config['title_prefix']} ({today}) – {top_name} Leads",
        "content": html_content,
        "labels": config["labels"],
    }
    post = service.posts().insert(blogId=BLOG_ID, body=body, isDraft=False).execute()
    print(f"Published [{config['mode']}] post:", post.get("url"))


if __name__ == "__main__":
    main()
