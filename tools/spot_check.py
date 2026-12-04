"""Spot-check the photos where Rekognition found no cat: is he really not there, or did it miss him?

Picks random `not_seen` photos from the hours you choose, downloads them, and saves spot-check.jpg:
a numbered grid you can scan in one go. Count how many actually show LJ.

Run from your PC (needs boto3 and Pillow):
    python spot_check.py --since 2026-11-25T19:00                 # 10 photos from 10am-noon
    python spot_check.py --since 2026-11-25T19:00 --hours 5-8 --n 12
"""
import argparse
import io
import random

import boto3
from PIL import Image, ImageDraw


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--profile", default=None)
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--table", default="catwatch-sightings")
    p.add_argument("--bucket", default="catwatch-photos-john")
    p.add_argument("--since", default="")
    p.add_argument("--hours", default="10-11", help="hour range to sample, e.g. 10-11 = 10:00 to 11:59")
    p.add_argument("--n", type=int, default=10)
    p.add_argument("--seed", type=int, default=None, help="pick the same photos again")
    p.add_argument("--out", default="spot-check.jpg")
    args = p.parse_args()

    lo, hi = (int(h) for h in args.hours.split("-"))
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    table = session.resource("dynamodb").Table(args.table)
    s3 = session.client("s3")

    rows, kw = [], {}
    while True:
        page = table.scan(**kw)
        rows += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        kw["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    pool = [r for r in rows
            if r.get("location") == "not_seen" and r.get("timestamp", "") >= args.since
            and lo <= int(r["timestamp"][11:13]) <= hi]
    if not pool:
        print("No not_seen photos in that range.")
        return
    random.seed(args.seed)
    picks = sorted(random.sample(pool, min(args.n, len(pool))), key=lambda r: r["timestamp"])
    print(f"{len(pool)} not_seen photos between {lo}:00 and {hi}:59; checking {len(picks)}:\n")

    tw, th, cols = 480, 270, 2
    rows_n = (len(picks) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows_n * (th + 28)), (20, 20, 20))
    draw = ImageDraw.Draw(sheet)
    for i, r in enumerate(picks):
        img = Image.open(io.BytesIO(s3.get_object(Bucket=args.bucket, Key=r["s3_key"])["Body"].read())).convert("RGB")
        x, y = (i % cols) * tw, (i // cols) * (th + 28)
        sheet.paste(img.resize((tw, th)), (x, y))
        label = f"#{i + 1}  {r['timestamp'][5:16].replace('T', ' ')}  light {float(r.get('brightness', 0)):.2f}"
        draw.text((x + 8, y + th + 8), label, fill=(240, 240, 240))
        print(f"  #{i + 1:<3} {r['timestamp'][:16]}  {r['s3_key']}")
    sheet.save(args.out, quality=88)
    print(f"\nSaved {args.out}. Count how many of the {len(picks)} actually show LJ.")
    print("Zoom in on the far corners: the bed, the windowsill and under the desk are where misses hide.")


if __name__ == "__main__":
    main()
