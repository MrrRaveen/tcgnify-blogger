# thumbnails/generator.py
import io
import os
from PIL import Image, ImageDraw, ImageFont

from utils.github import upload_file

WIDTH = 1280
HEIGHT = 720

BRAND_BG = (15, 23, 42)
BRAND_ACCENT = (14, 165, 233)
BRAND_TEXT = (241, 245, 249)
BRAND_MUTED = (148, 163, 184)
GAIN_COLOR = (34, 197, 94)
LOSS_COLOR = (239, 68, 68)


def _load_font(size, bold=False):
    """DejaVu is present on ubuntu-latest; fall back gracefully anywhere else."""
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
        if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap_lines(draw, text, font, max_width):
    words = text.split()
    lines, current = [], ""
    for word in words:
        candidate = f"{current} {word}".strip()
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if bbox[2] - bbox[0] <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _draw_wrapped(draw, text, xy, font, fill, max_width, line_spacing=10):
    x, y = xy
    for line in _wrap_lines(draw, text, font, max_width):
        draw.text((x, y), line, font=font, fill=fill)
        bbox = draw.textbbox((0, 0), line, font=font)
        y += (bbox[3] - bbox[1]) + line_spacing
    return y


def generate_thumbnail(
    card_name: str,
    price,
    pct_change,
    date_str: str,
    slot_cfg,
    data_dir: str = "thumbnails",
    dry_run: bool = False,
) -> str:
    """
    Render a 1280x720 branded PNG and return a URL to embed in the article.
    If a GitHub token is present and dry_run is False, the image is committed
    to the repo and the raw.githubusercontent.com URL is returned.
    Otherwise the local path is returned.
    """
    img = Image.new("RGB", (WIDTH, HEIGHT), BRAND_BG)
    draw = ImageDraw.Draw(img)

    # Accent band
    draw.rectangle([(0, 0), (WIDTH, 12)], fill=BRAND_ACCENT)

    # Brand
    draw.text((60, 50), "TCGnify", font=_load_font(36, bold=True), fill=BRAND_ACCENT)

    # Slot badge
    badge = getattr(slot_cfg, "badge_text", "TCGnify")
    badge_font = _load_font(22, bold=True)
    bbox = draw.textbbox((0, 0), badge, font=badge_font)
    badge_w = (bbox[2] - bbox[0]) + 40
    badge_x = WIDTH - 60 - badge_w
    draw.rounded_rectangle([(badge_x, 45), (WIDTH - 60, 100)], radius=20, fill=BRAND_ACCENT)
    draw.text((badge_x + 20, 55), badge, font=badge_font, fill=BRAND_BG)

    # Card name
    y = _draw_wrapped(
        draw, card_name, (60, 170), _load_font(60, bold=True), BRAND_TEXT, WIDTH - 120
    )

    # Price
    price_text = f"${price:,.2f}" if price is not None else "—"
    draw.text((60, y + 30), price_text, font=_load_font(120, bold=True), fill=BRAND_TEXT)

    # Movement
    if pct_change is not None:
        color = GAIN_COLOR if pct_change >= 0 else LOSS_COLOR
        sign = "+" if pct_change >= 0 else ""
        draw.text(
            (60, y + 190),
            f"{sign}{pct_change:.2f}%",
            font=_load_font(56, bold=True),
            fill=color,
        )

    # Footer
    draw.text((60, HEIGHT - 80), f"Snapshot: {date_str}",
              font=_load_font(28), fill=BRAND_MUTED)
    source = "Data: Scryfall  •  tcgnify.blogspot.com"
    sb = draw.textbbox((0, 0), source, font=_load_font(22))
    draw.text((WIDTH - 60 - (sb[2] - sb[0]), HEIGHT - 70), source,
              font=_load_font(22), fill=BRAND_MUTED)

    # Save locally
    os.makedirs(data_dir, exist_ok=True)
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in card_name.lower())[:40]
    filename = f"thumb-{slot_cfg.slot}-{date_str}-{safe}.png"
    local_path = os.path.join(data_dir, filename)

    buffer = io.BytesIO()
    img.save(buffer, format="PNG", optimize=True)
    raw_bytes = buffer.getvalue()
    with open(local_path, "wb") as fh:
        fh.write(raw_bytes)

    # Upload (never during dry runs)
    if not dry_run and os.getenv("GITHUB_TOKEN"):
        try:
            repo_path = f"thumbnails/{filename}"
            upload_file(repo_path, raw_bytes, f"Add thumbnail {filename}")
            repo = os.getenv("GITHUB_REPOSITORY", "MrrRaveen/tcgnify-blogger")
            branch = os.getenv("GITHUB_BRANCH", "main")
            return f"https://raw.githubusercontent.com/{repo}/{branch}/{repo_path}"
        except Exception:
            # Never let a thumbnail upload failure abort publishing.
            pass

    return local_path
