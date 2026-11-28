import gzip
import io
import json
import os
import time
from datetime import datetime, timezone

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

BLOG_ID = os.environ["BLOG_ID"]
CLIENT_ID = os.environ["CLIENT_ID"]
CLIENT_SECRET = os.environ["CLIENT_SECRET"]
REFRESH_TOKEN = os.environ["REFRESH_TOKEN"]

SCRYFALL_HEADERS = {
    "User-Agent": "TCGnifyBloggerBot/1.0 (https://github.com/MrrRaveen/tcgnify-blogger)",
    "Accept": "application/json;q=0.9,*/*;q=0.8",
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
            print(f"Attempt {attempt + 1}: Missing 'jsonl_download_uri' in payload: {str(data)[:300]}")
        else:
            print(f"Attempt {attempt + 1}: Scryfall returned HTTP {resp.status_code}: {resp.text[:200]}")

        if attempt < max_retries - 1:
            time.sleep(5 * (attempt + 1))

    status = last_resp.status_code if last_resp is not None else "unknown"
    body = last_resp.text[:300] if last_resp is not None else "no response"
    raise RuntimeError(f"Failed to get valid Scryfall bulk-data info (HTTP {status}): {body}")


def get_top_priced_cards(limit=15, min_usd=5.0):
    bulk_info = fetch_bulk_data_info()
    download_url = bulk_info["jsonl_download_uri"]

    cards_resp = requests.get(download_url, headers=SCRYFALL_HEADERS, timeout=120, stream=True)
    cards_resp.raise_for_status()

    priced = []
    with gzip.GzipFile(fileobj=io.BytesIO(cards_resp.content)) as gz:
        for line in gz:
            line = line.strip()
            if not line:
                continue
            try:
                c = json.loads(line.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue

            usd = c.get("prices", {}).get("usd")
            if usd:
                try:
                    val = float(usd)
                    if val >= min_usd:
                        legalities = c.get("legalities", {})
                        priced.append(
                            {
                                "name": c.get("name", "Unknown Card"),
                                "set": c.get("set_name", "Unknown Set"),
                                "usd": val,
                                "legal_standard": legalities.get("standard", "unknown"),
                                "legal_commander": legalities.get("commander", "unknown"),
                            }
                        )
                except (ValueError, TypeError):
                    continue

    priced.sort(key=lambda x: x["usd"], reverse=True)
    return priced[:limit]


def build_html_post(cards, date_str):
    rows = ""
    for i, c in enumerate(cards, start=1):
        rows += f"""
        <tr>
          <td>{i}</td>
          <td><strong>{c['name']}</strong></td>
          <td>{c['set']}</td>
          <td>${c['usd']:.2f}</td>
          <td>{c['legal_standard'].title()}</td>
          <td>{c['legal_commander'].title()}</td>
        </tr>
        """

    return f"""
    <p>Daily market snapshot and format legality table for Magic: The Gathering cards on <strong>{date_str}</strong>.</p>
    <table border="1" cellpadding="8" cellspacing="0" style="border-collapse: collapse; width: 100%;">
      <thead>
        <tr>
          <th>#</th>
          <th>Card Name</th>
          <th>Set</th>
          <th>USD Price</th>
          <th>Standard</th>
          <th>Commander</th>
        </tr>
      </thead>
      <tbody>
        {rows}
      </tbody>
    </table>
    <p><small>Data source: Scryfall API. Prices are estimates and may change daily.</small></p>
    """


def main():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    cards = get_top_priced_cards(limit=15, min_usd=5.0)
    html_content = build_html_post(cards, today)

    service = get_blogger_service()
    body = {
        "kind": "blogger#post",
        "blog": {"id": BLOG_ID},
        "title": f"MTG Card Prices & Format Legality Tracker ({today})",
        "content": html_content,
        "labels": ["MTG", "TCG Prices", "Format Legality"],
    }
    post = service.posts().insert(blogId=BLOG_ID, body=body, isDraft=False).execute()
    print("Published post:", post.get("url"))


if __name__ == "__main__":
    main()
