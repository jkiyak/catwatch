"""Re-assign zones for every sighting using the bounding box already saved on the row.

No Rekognition calls, so it's free: run it any time you redraw zones.

Run from your PC (needs boto3):
    python rezone.py --zones ..\\zones.json --profile sandbox            # dry run: shows what would change
    python rezone.py --zones ..\\zones.json --profile sandbox --apply    # actually updates the table

zones.json is the ZONES_JSON value from the zone drawer, saved as a file:
    {"computer_box": [0.55, 0.35, 0.75, 0.55], "rug": [0.3, 0.6, 0.8, 0.95]}
"""
import argparse
import json
from collections import Counter

import boto3


def zone_for(box, zones):
    """Which zone is the center of the cat's box in? Same rules as the Lambda."""
    if not box:
        return "unknown"
    cx = float(box["left"]) + float(box["width"]) / 2
    cy = float(box["top"]) + float(box["height"]) / 2
    for name, (left, top, right, bottom) in zones.items():
        if left <= cx <= right and top <= cy <= bottom:
            return name
    return "floor"


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--zones", required=True, help="path to zones.json")
    p.add_argument("--table", default="catwatch-sightings")
    p.add_argument("--profile", default=None)
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--apply", action="store_true", help="write the changes (without this it's a dry run)")
    args = p.parse_args()

    with open(args.zones, encoding="utf-8-sig") as f:
        zones = json.load(f)

    table = boto3.Session(profile_name=args.profile, region_name=args.region).resource("dynamodb").Table(args.table)
    key_names = [k["AttributeName"] for k in table.key_schema]

    rows, scan = [], {}
    while True:
        page = table.scan(**scan)
        rows += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    with_box = [r for r in rows if r.get("box")]
    changes = [(r, zone_for(r["box"], zones)) for r in with_box]
    changes = [(r, new) for r, new in changes if r.get("location") != new]

    before = Counter(r.get("location", "unknown") for r in with_box)
    after = Counter(zone_for(r["box"], zones) for r in with_box)
    print(f"{len(rows)} rows, {len(with_box)} with a box, {len(changes)} would change zone.\n")
    print(f"  {'zone':<16} {'before':>6} {'after':>6}")
    for z in sorted(set(before) | set(after), key=lambda z: -after[z]):
        print(f"  {z:<16} {before[z]:>6} {after[z]:>6}")

    if not args.apply:
        print("\nDry run: nothing written. Add --apply to update the table.")
        return

    for r, new in changes:
        table.update_item(
            Key={k: r[k] for k in key_names},
            UpdateExpression="SET #loc = :z",
            ExpressionAttributeNames={"#loc": "location"},  # 'location' is a DynamoDB reserved word
            ExpressionAttributeValues={":z": new},
        )
    print(f"\nUpdated {len(changes)} rows.")


if __name__ == "__main__":
    main()
