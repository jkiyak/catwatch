"""Build catwatch-report.html: his top spots with a photo of him in each, a heatmap, and his daily rhythm.

Everything (photos included) is embedded in one HTML file, so you can open it offline or screenshot it.
Photos come from S3 and are cropped to the cat's bounding box, so only the cat shows, not the room.
The heatmap uses one full room photo as its background; pass --no-room to leave the room out
(do that for anything you share publicly).

Run from your PC (needs boto3 and Pillow: `pip install boto3 pillow`):
    python make_report.py --profile sandbox
    python make_report.py --profile sandbox --since 2026-11-28T07:00 --until 2026-11-28T18:00
    python make_report.py --profile sandbox --room-style blueprint   # safe to share: outlines on navy
    python make_report.py --profile sandbox --room-style watercolor  # safe to share: soft colors + outlines
    python make_report.py --profile sandbox --no-room              # no background at all
"""
import argparse
import base64
import html
import io
import json
from collections import Counter, defaultdict
from datetime import datetime

import boto3
from PIL import Image, ImageFilter, ImageOps


# ---------- data ----------
def scan_all(table):
    rows, kw = [], {}
    while True:
        page = table.scan(**kw)
        rows += page["Items"]
        if "LastEvaluatedKey" not in page:
            return rows
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def box_of(row):
    b = row.get("box")
    if not b:
        return None
    return {k: float(b[k]) for k in ("left", "top", "width", "height")}


# ---------- images ----------
def fetch(s3, bucket, key):
    body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    return Image.open(io.BytesIO(body)).convert("RGB")


def crop_to_cat(img, box, pad=1.2, out_w=420):
    """Crop around the cat's box with some breathing room, as a square-ish card image."""
    W, H = img.size
    cx = (box["left"] + box["width"] / 2) * W
    cy = (box["top"] + box["height"] / 2) * H
    side = max(box["width"] * W, box["height"] * H) * (1 + pad)
    side = max(side, min(W, H) * 0.18)  # never zoom in so far it's just fur
    l, t = max(0, cx - side / 2), max(0, cy - side / 2)
    r, b = min(W, l + side), min(H, t + side)
    crop = img.crop((int(l), int(t), int(r), int(b)))
    crop.thumbnail((out_w, out_w))
    return crop


def edge_strength(img):
    """0-255 map of the room's strong outlines (furniture, walls), with wall/ceiling grain smoothed away."""
    small = ImageOps.grayscale(img).resize((480, max(1, img.height * 480 // img.width)))
    small = small.filter(ImageFilter.GaussianBlur(1.2))
    edges = small.filter(ImageFilter.FIND_EDGES).point(lambda v: 0 if v < 12 else min(255, v * 8))
    return edges.resize(img.size, Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.8))


def sketch(img):
    """Grey pencil lines on white."""
    lines = ImageOps.invert(edge_strength(img))
    return Image.merge("RGB", [lines.point(lambda v: int(120 + v * 0.53))] * 3)


def blueprint(img):
    """Light-blue lines on deep navy, like an architect's plan."""
    e = edge_strength(img)
    navy, ink = (18, 34, 66), (150, 205, 255)
    return Image.merge("RGB", [e.point(lambda v, a=a, b=b: int(a + (b - a) * v / 255)) for a, b in zip(navy, ink)])


def watercolor(img):
    """Soft blurred colors with the furniture outlines drawn over them."""
    wash = blur(img)
    wash = Image.blend(wash, Image.new("RGB", img.size, (250, 246, 238)), 0.35)  # lighten like paper
    lines = ImageOps.invert(edge_strength(img)).point(lambda v: int(70 + v * 0.73))
    return Image.composite(wash, Image.new("RGB", img.size, (60, 55, 50)), lines)


def blur(img):
    """Heavy blur: colors and big shapes only."""
    small = img.resize((max(1, img.width // 24), max(1, img.height // 24)))
    return small.resize(img.size, Image.BILINEAR).filter(ImageFilter.GaussianBlur(6))


def data_uri(img, quality=82):
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


# ---------- page ----------
def hour_label(h):
    return f"{h % 12 or 12}{'a' if h < 12 else 'p'}"


def pretty(zone):
    return zone.replace("_", " ")


def build_html(summary, spots, dots, zones, room_uri, rhythm, hours, room_class="photo"):
    e = html.escape
    cards = "".join(f"""
      <article class="card">
        {'<img src="' + s['img'] + '" alt="The cat on the ' + e(pretty(s['zone'])) + '">' if s['img'] else '<div class="noimg">no photo with a box</div>'}
        <div class="meta">
          <span class="rank">#{i + 1}</span>
          <h3>{e(pretty(s['zone']))}</h3>
          <p class="big">{s['pct']:.0f}%</p>
          <p class="muted">{s['n']} sightings{(' · photo from ' + e(s['when'])) if s['when'] else ''}</p>
        </div>
      </article>""" for i, s in enumerate(spots))

    zone_rects = "".join(
        f'<g><rect x="{l * 100:.2f}%" y="{t * 100:.2f}%" width="{(r - l) * 100:.2f}%" height="{(b - t) * 100:.2f}%" class="zone"/>'
        f'<text x="{l * 100 + 0.6:.2f}%" y="{t * 100 + 3.2:.2f}%" class="zlabel">{e(pretty(name))}</text></g>'
        for name, (l, t, r, b) in zones.items())
    dot_svg = "".join(f'<circle cx="{x * 100:.2f}%" cy="{y * 100:.2f}%" r="1.1%" class="dot"/>' for x, y in dots)
    room = (f'<img class="room {room_class}" src="{room_uri}" alt="The room, seen from the camera">' if room_uri
            else '<div class="room blank"></div>')

    peak = max((c for row in rhythm.values() for c in row.values()), default=1) or 1
    head = "".join(f"<th>{hour_label(h)}</th>" for h in hours)
    body = "".join(
        f"<tr><th class='z'>{e(pretty(z))}</th>" + "".join(
            f"<td style='--a:{rhythm[z].get(h, 0) / peak:.2f}' title='{e(pretty(z))}, {hour_label(h)}: {rhythm[z].get(h, 0)}'>"
            f"{rhythm[z].get(h, '') or ''}</td>" for h in hours) + "</tr>"
        for z in rhythm)

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CatWatch report</title>
<style>
:root{{color-scheme:light dark;--bg:light-dark(#fbfaf7,#14130f);--ink:light-dark(#1d1b16,#f1ede4);--muted:light-dark(#6b665c,#a8a296);
--card:light-dark(#ffffff,#1f1d18);--line:light-dark(#e7e2d8,#34312a);--accent:#e07a2e}}
*{{box-sizing:border-box;min-width:0}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}}
main{{max-width:1180px;margin:0 auto;padding:32px max(4vw,16px) 56px}}
h1{{font-size:clamp(28px,4vw,44px);line-height:1.05;margin:0 0 6px}}
h2{{font-size:22px;margin:44px 0 6px}} .lead{{color:var(--muted);margin:0 0 18px;max-width:70ch}}
.stats{{display:flex;flex-wrap:wrap;gap:28px;margin:18px 0 8px}} .stats b{{display:block;font-size:30px}} .stats span{{color:var(--muted);font-size:14px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:16px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden}}
.card img,.noimg{{width:100%;aspect-ratio:1;object-fit:cover;display:block;background:var(--line)}}
.noimg{{display:grid;place-items:center;color:var(--muted);font-size:14px}}
.meta{{padding:12px 14px 14px;position:relative}} .meta h3{{margin:0;font-size:18px;text-transform:capitalize}}
.rank{{position:absolute;right:14px;top:12px;color:var(--muted);font-weight:600}}
.big{{font-size:28px;font-weight:700;margin:2px 0 0;color:var(--accent)}} .muted{{color:var(--muted);font-size:14px;margin:0}}
.map{{position:relative;border-radius:14px;overflow:hidden;border:1px solid var(--line)}}
.room{{display:block;width:100%}} .room.photo{{filter:saturate(.55) brightness(.8)}} .room.blank{{aspect-ratio:16/9;background:var(--card)}}
.map svg{{position:absolute;inset:0;width:100%;height:100%}}
.zone{{fill:none;stroke:#fff;stroke-opacity:.8;stroke-width:1.5;stroke-dasharray:4 4;filter:drop-shadow(0 0 1px rgba(0,0,0,.7))}}
.zlabel{{fill:#fff;font-size:12px;paint-order:stroke;stroke:#000;stroke-width:3px;stroke-opacity:.6}}
.dot{{fill:var(--accent);fill-opacity:.55;stroke:#fff;stroke-opacity:.7;stroke-width:1}}
.scroll{{overflow-x:auto}} table{{border-collapse:collapse;font-size:13px}}
th,td{{padding:6px 5px;text-align:center;border:1px solid var(--line)}} th.z{{text-align:left;text-transform:capitalize;white-space:nowrap;padding-right:12px}}
thead th{{color:var(--muted);font-weight:500}}
td{{min-width:30px;background:color-mix(in srgb,var(--accent) calc(var(--a)*100%),transparent);font-variant-numeric:tabular-nums}}
footer{{margin-top:40px;color:var(--muted);font-size:13px}}
</style></head><body><main>
<h1>Where {e(summary['name'])} spends his day</h1>
<p class="lead">{e(summary['range'])}. Every photo from the cat camera is checked by Amazon Rekognition; each sighting is
placed in a zone of the room by where his body is in the frame.</p>
<div class="stats">
  <div><b>{summary['photos']}</b><span>photos checked</span></div>
  <div><b>{summary['seen']}</b><span>sightings</span></div>
  <div><b>{e(pretty(summary['top']))}</b><span>favorite spot</span></div>
</div>

<h2>His top {len(spots)} spots</h2>
<p class="lead">Share of all sightings, with a recent photo of him in each spot.</p>
<section class="cards">{cards}</section>

<h2>Heatmap</h2>
<p class="lead">Each dot is one sighting, placed at the center of where he was in the photo. Dashed boxes are the zones.</p>
<div class="map">{room}<svg aria-hidden="true">{zone_rects}{dot_svg}</svg></div>

<h2>Daily rhythm</h2>
<p class="lead">Sightings per hour in each spot. Darker means more.</p>
<div class="scroll"><table><thead><tr><th></th>{head}</tr></thead><tbody>{body}</tbody></table></div>

<footer>Generated {e(summary['generated'])} by tools/make_report.py · Raspberry Pi 5 → S3 → Lambda → Rekognition → DynamoDB</footer>
</main></body></html>"""


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--profile", default=None)
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--table", default="catwatch-sightings")
    p.add_argument("--bucket", default="catwatch-photos-john")
    p.add_argument("--zones", default="../zones.json")
    p.add_argument("--since", default="")
    p.add_argument("--until", default="")
    p.add_argument("--top", type=int, default=5)
    p.add_argument("--name", default="my cat", help="the cat's name, for the page title")
    p.add_argument("--no-room", action="store_true", help="leave out the room photo (same as --room-style none)")
    p.add_argument("--room-style", choices=["photo", "blueprint", "watercolor", "sketch", "blur", "none"], default="photo",
                   help="heatmap background: the real photo, a privacy-safe sketch or blur, or nothing")
    p.add_argument("--room-key", default="", help="S3 key of the photo to use behind the heatmap")
    p.add_argument("--cards", choices=["newest", "best"], default="newest",
                   help="photo on each top-spot card: newest = his most recent clear sighting there, "
                        "best = the highest-confidence sighting in the whole date range")
    p.add_argument("--out", default="catwatch-report.html")
    args = p.parse_args()

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    s3 = session.client("s3")
    table = session.resource("dynamodb").Table(args.table)
    try:
        with open(args.zones, encoding="utf-8-sig") as f:
            zones = json.load(f)
    except (OSError, ValueError):
        zones = {}
        print(f"(no zones from {args.zones}; the heatmap will show dots only)")

    rows = [r for r in scan_all(table) if r.get("timestamp")
            and r["timestamp"] >= args.since and (not args.until or r["timestamp"] < args.until)]
    rows.sort(key=lambda r: r["timestamp"])
    seen = [r for r in rows if r.get("cat_detected") is not False and r.get("location") not in (None, "not_seen")]
    if not seen:
        print("No sightings in that time range.")
        return

    counts = Counter(r["location"] for r in seen)
    top = [z for z, _ in counts.most_common(args.top)]

    print(f"{len(rows)} photos, {len(seen)} sightings. Fetching {len(top)} photos for the top spots...")
    spots = []
    for zone in top:
        candidates = [r for r in seen if r["location"] == zone and box_of(r)]
        if args.cards == "best":
            best = max(candidates, key=lambda r: float(r.get("confidence", 0)), default=None)
        else:
            # rows are sorted oldest -> newest, so the last match is the most recent.
            # Prefer a clear sighting (confidence 80+); if there isn't one, take the most recent of any.
            clear = [r for r in candidates if float(r.get("confidence", 0)) >= 80]
            best = (clear or candidates or [None])[-1]
        img_uri, when = None, ""
        if best:
            try:
                img_uri = data_uri(crop_to_cat(fetch(s3, args.bucket, best["s3_key"]), box_of(best)))
                when = datetime.fromisoformat(best["timestamp"][:19]).strftime("%b %d, %I:%M %p").replace(" 0", " ")
            except Exception as ex:
                print(f"  couldn't load {best['s3_key']}: {ex}")
        spots.append({"zone": zone, "n": counts[zone], "pct": counts[zone] / len(seen) * 100, "img": img_uri, "when": when})

    dots = [(b["left"] + b["width"] / 2, b["top"] + b["height"] / 2) for b in map(box_of, seen) if b]

    if args.no_room:
        args.room_style = "none"
    room_uri = None
    if args.room_style != "none":
        if args.room_key:  # you picked the background yourself
            bright = [{"s3_key": args.room_key}]
        else:
            # The newest day's photos match where the camera is now (zones were drawn on the current view).
            # Among that day's no-cat photos, the brightest makes the cleanest backdrop.
            empty = [r for r in rows if r.get("location") == "not_seen" and r.get("brightness") is not None]
            newest_day = max((r["timestamp"][:10] for r in empty), default="")
            bright = sorted((r for r in empty if r["timestamp"].startswith(newest_day)),
                            key=lambda r: float(r["brightness"]), reverse=True)
        for r in bright[:3]:
            try:
                room = fetch(s3, args.bucket, r["s3_key"])
                room.thumbnail((1400, 1400))
                styles = {"sketch": sketch, "blueprint": blueprint, "watercolor": watercolor, "blur": blur}
                if args.room_style in styles:
                    room = styles[args.room_style](room)
                room_uri = data_uri(room, quality=78)
                break
            except Exception as ex:
                print(f"  couldn't load room photo {r['s3_key']}: {ex}")

    hours = sorted({int(r["timestamp"][11:13]) for r in seen})
    hours = list(range(hours[0], hours[-1] + 1))
    rhythm = {z: Counter(int(r["timestamp"][11:13]) for r in seen if r["location"] == z) for z in top}

    first = datetime.fromisoformat(rows[0]["timestamp"][:19])
    last = datetime.fromisoformat(rows[-1]["timestamp"][:19])
    summary = {
        "name": args.name,
        "range": f"{first:%b %d} to {last:%b %d, %Y}".replace(" 0", " "),
        "photos": len(rows), "seen": len(seen), "top": top[0],
        "generated": datetime.now().strftime("%b %d, %Y %I:%M %p").replace(" 0", " "),
    }
    page = build_html(summary, spots, dots, zones, room_uri, rhythm, hours, args.room_style)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(page)
    print(f"Wrote {args.out}. Open it in your browser.")


if __name__ == "__main__":
    main()
