

"""Where does the cat hang out? Prints zone counts and an hour-by-hour breakdown
from the catwatch-sightings table.

Run from your PC (needs boto3: `pip install boto3`):
    python cat_report.py --profile YOUR-PROFILE
    python cat_report.py --since 2026-11-27T07:00 --until 2026-11-27T19:00

--since / --until compare against the row's timestamp (local photo time, e.g. 2026-11-27T13:05:00).
"""
import argparse
from collections import Counter, defaultdict

import boto3

BAR = "#"
DARK = 0.30  # average brightness below this: Rekognition likely can't find a dark cat (missed one at 0.229)


def bar(n, biggest, width=30):
    return BAR * max(1, round(n / biggest * width)) if n else ""


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--table", default="catwatch-sightings")
    p.add_argument("--profile", default=None, help="AWS CLI profile (your SSO/admin login)")
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--since", default="", help="only rows at or after this time, e.g. 2026-11-27T07:00")
    p.add_argument("--until", default="", help="only rows before this time, e.g. 2026-11-27T19:00")
    args = p.parse_args()

    table = boto3.Session(profile_name=args.profile, region_name=args.region).resource("dynamodb").Table(args.table)

    rows, scan = [], {}
    while True:  # a Scan reads the whole table: fine at this size
        page = table.scan(**scan)
        rows += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    rows = [r for r in rows if r.get("timestamp")
            and r["timestamp"] >= args.since
            and (not args.until or r["timestamp"] < args.until)]
    if not rows:
        print("No sightings in that time range.")
        return

    rows.sort(key=lambda r: r["timestamp"])
    seen = [r for r in rows if r.get("cat_detected") is not False]  # older rows have no flag: they're all sightings
    total = len(seen)

    print(f"\n{len(rows)} photos logged, cat seen in {total}, "
          f"{rows[0]['timestamp'][:16]} to {rows[-1]['timestamp'][:16]}\n")

    if seen:
        zones = Counter(r.get("location", "unknown") for r in seen)
        print("Where he was seen")
        biggest = max(zones.values())
        width = max(len(z) for z in zones)
        for zone, n in zones.most_common():
            print(f"  {zone:<{width}}  {n:>4}  {n / total:>4.0%}  {bar(n, biggest)}")
    else:
        width = 8

    print(f"\nBy hour  (light: average brightness of that hour's photos; under {DARK} is too dark to trust)")
    print(f"  {'hour':>4}  {'photos':>6}  {'seen':>4}  {'light':>5}  top zone")
    by_hour = defaultdict(list)
    for r in rows:
        by_hour[int(r["timestamp"][11:13])].append(r)
    for hour in range(24):
        hr = by_hour.get(hour)
        if not hr:
            continue
        hit = [r for r in hr if r.get("cat_detected") is not False]
        lights = [float(r["brightness"]) for r in hr if r.get("brightness") is not None]
        light = sum(lights) / len(lights) if lights else None
        top = Counter(r.get("location", "unknown") for r in hit).most_common(1)[0][0] if hit else "-"
        flag = "  (too dark)" if light is not None and light < DARK else ""
        label = f"{hour % 12 or 12}{'am' if hour < 12 else 'pm'}"
        light_txt = f"{light:.2f}" if light is not None else "  -"
        print(f"  {label:>4}  {len(hr):>6}  {len(hit):>4}  {light_txt:>5}  {top}{flag}")

    print("\nLongest stays (back-to-back sightings in the same zone, under 10 min apart)")
    if not seen:
        print()
        return
    stays, start, prev = [], seen[0], seen[0]
    for r in seen[1:] + [None]:
        same = (r is not None and r.get("location") == prev.get("location")
                and minutes_between(prev["timestamp"], r["timestamp"]) <= 10)
        if not same:
            stays.append((minutes_between(start["timestamp"], prev["timestamp"]), start, prev))
            start = r
        prev = r if r is not None else prev
    for mins, a, b in sorted(stays, key=lambda s: -s[0])[:5]:
        if mins == 0:
            break
        print(f"  {a.get('location', 'unknown'):<{width}}  {mins:>4.0f} min  {a['timestamp'][11:16]} to {b['timestamp'][11:16]}")
    print()


def minutes_between(t1, t2):
    from datetime import datetime
    return (datetime.fromisoformat(t2[:19]) - datetime.fromisoformat(t1[:19])).total_seconds() / 60


if __name__ == "__main__":
    main()
