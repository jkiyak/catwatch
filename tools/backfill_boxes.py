"""Add the cat's bounding box to DynamoDB rows that don't have one yet.

For every row with an image key but no `box`, asks Rekognition again where the cat is
and saves the box onto that same row. Rows where Rekognition gives no cat box get
box_missing = true, so a re-run skips them.

Run from your PC (needs boto3: `pip install boto3`):
    python backfill_boxes.py --table catwatch-detections --bucket catwatch-photos-john --profile YOUR-PROFILE

It shows how many photos it will check and the cost, and asks before calling Rekognition.
"""
import argparse
from decimal import Decimal

import boto3

CAT_NAMES = ("Cat", "Kitten", "Feline")


def cat_box(response):
    """Where is the cat? Returns its box as fractions of the photo, or None."""
    for label in response["Labels"]:
        if label["Name"] in CAT_NAMES:
            boxes = [i for i in label.get("Instances", []) if "BoundingBox" in i]
            if boxes:
                best = max(boxes, key=lambda i: i["Confidence"])
                return {k.lower(): Decimal(str(round(v, 4))) for k, v in best["BoundingBox"].items()}
    return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--table", required=True)
    p.add_argument("--bucket", required=True)
    p.add_argument("--profile", default=None, help="AWS CLI profile (your SSO/admin login)")
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--key-field", default="s3_key", help="the column holding the photo's S3 key")
    p.add_argument("--yes", action="store_true", help="don't ask before calling Rekognition")
    args = p.parse_args()

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    rekognition = session.client("rekognition")
    table = session.resource("dynamodb").Table(args.table)

    # The table's own primary key, so we update the exact same row
    key_names = [k["AttributeName"] for k in table.key_schema]

    rows, scan = [], {}
    while True:
        page = table.scan(**scan)
        rows += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        scan["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    todo = [r for r in rows if r.get(args.key_field) and "box" not in r and not r.get("box_missing")]
    print(f"{len(rows)} rows in {args.table}; {len(todo)} need a box.")
    print(f"Rekognition cost: about ${len(todo) * 0.001:.2f}")
    if not todo:
        return
    if not args.yes and input("Go ahead? (y/n) ").strip().lower() != "y":
        print("Stopped. Nothing changed.")
        return

    found = missing = failed = 0
    for r in todo:
        s3_key = r[args.key_field]
        key = {k: r[k] for k in key_names}
        try:
            resp = rekognition.detect_labels(
                Image={"S3Object": {"Bucket": args.bucket, "Name": s3_key}},
                MaxLabels=50,
                MinConfidence=70,
            )
            box = cat_box(resp)
            if box:
                table.update_item(Key=key, UpdateExpression="SET box = :b",
                                  ExpressionAttributeValues={":b": box})
                found += 1
                print(f"box   {s3_key}  {dict((k, float(v)) for k, v in box.items())}")
            else:
                table.update_item(Key=key, UpdateExpression="SET box_missing = :t",
                                  ExpressionAttributeValues={":t": True})
                missing += 1
                print(f"none  {s3_key}  (no cat box this time)")
        except Exception as e:  # keep going; one bad photo shouldn't stop the run
            failed += 1
            print(f"ERROR {s3_key}: {e}")

    print(f"\nDone: {found} boxes saved, {missing} with no box, {failed} errors.")


if __name__ == "__main__":
    main()
