"""Did the camera move? Compares photos from every day against your zone photo.

Samples a few photos per day from S3, scores how well each one lines up with the reference photo
(the one you drew zones on), and saves camera-check.jpg: a grid of thumbnails, each labeled with
its time and score. Scores compare the *edges* in the picture (furniture outlines), so lights on or
off matter much less than the camera pointing somewhere else.

Score guide: close to the reference's own score (1.00) = same view. A clear drop that stays low
for a whole stretch of time = the camera was in a different spot then.

Run from your PC (needs boto3 and Pillow):
    python camera_check.py --profile sandbox
    python camera_check.py --profile sandbox --every 2      # a photo every 2 hours instead of 3
"""
import argparse
import io
import re
from collections import OrderedDict

import boto3
from PIL import Image, ImageDraw, ImageFilter, ImageOps

NAME = re.compile(r"(\d{8})-(\d{2})(\d{2})(\d{2})-([a-z]+)\.jpg$")
SMALL = (96, 54)


def edges(img):
    """Small grayscale edge map: outlines of furniture, walls, doorways."""
    g = ImageOps.grayscale(img).resize((SMALL[0] * 4, SMALL[1] * 4))
    g = ImageOps.autocontrast(g).filter(ImageFilter.FIND_EDGES).resize(SMALL)
    return list(g.getdata())


def similarity(a, b):
    """Correlation between two edge maps: 1.0 = identical layout, ~0 = unrelated."""
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    da = [x - ma for x in a]
    db = [y - mb for y in b]
    num = sum(x * y for x, y in zip(da, db))
    den = (sum(x * x for x in da) * sum(y * y for y in db)) ** 0.5
    return num / den if den else 0.0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--profile", default=None)
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--bucket", default="catwatch-photos-john")
    p.add_argument("--reference", default="photos/2026/11/27/20261127-052851-motion.jpg",
                   help="S3 key of the photo you drew zones on")
    p.add_argument("--every", type=int, default=3, help="hours between sampled photos")
    p.add_argument("--out", default="camera-check.jpg")
    args = p.parse_args()

    s3 = boto3.Session(profile_name=args.profile, region_name=args.region).client("s3")

    def load(key):
        return Image.open(io.BytesIO(s3.get_object(Bucket=args.bucket, Key=key)["Body"].read())).convert("RGB")

    # One photo per time slot (e.g. every 3 hours), preferring interval photos (taken no matter what)
    picks = OrderedDict()
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=args.bucket, Prefix="photos/"):
        for obj in page.get("Contents", []):
            m = NAME.search(obj["Key"])
            if not m:
                continue
            day, hh, mm, _, trigger = m.groups()
            slot = (day, int(hh) // args.every)
            if slot not in picks or (trigger == "interval" and "interval" not in picks[slot]):
                picks[slot] = obj["Key"]
    picks = OrderedDict(sorted(picks.items()))
    print(f"Checking {len(picks)} photos against {args.reference} ...")

    ref = edges(load(args.reference))
    results = []
    for (day, _), key in picks.items():
        try:
            img = load(key)
        except Exception as ex:
            print(f"  skip {key}: {ex}")
            continue
        score = similarity(ref, edges(img))
        m = NAME.search(key)
        label = f"{day[4:6]}/{day[6:8]} {m.group(2)}:{m.group(3)}"
        results.append((label, score, img))
        print(f"  {label}  score {score:.2f}  {key}")

    # Contact sheet: 4 thumbnails per row, labeled with time and score
    tw, th, cols = 320, 180, 4
    rows = (len(results) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * (th + 26)), (20, 20, 20))
    draw = ImageDraw.Draw(sheet)
    for i, (label, score, img) in enumerate(results):
        x, y = (i % cols) * tw, (i // cols) * (th + 26)
        sheet.paste(img.resize((tw, th)), (x, y))
        draw.rectangle((x, y + th, x + tw, y + th + 26), fill=(20, 20, 20))
        draw.text((x + 8, y + th + 7), f"{label}   score {score:.2f}", fill=(240, 240, 240))
    sheet.save(args.out, quality=85)
    print(f"\nSaved {args.out}: {len(results)} thumbnails. Look for where the scores (and the view) change.")


if __name__ == "__main__":
    main()
