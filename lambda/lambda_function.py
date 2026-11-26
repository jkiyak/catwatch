"""catwatch recognizer: runs on every new photo in s3://<bucket>/photos/*.jpg

1. Reads the photo's metadata (set by the Pi): capture time, brightness, changed-since-last.
2. Skips unchanged or dark photos (saves Rekognition money) but still logs a row for them.
3. Otherwise asks Rekognition DetectLabels: is there a cat, and where in the frame?
4. Writes one row per photo to DynamoDB (cat or no cat, so patterns include "not seen").

Environment variables (Lambda -> Configuration -> Environment variables):
  TABLE_NAME      catwatch-detections
  MIN_CONFIDENCE  70     (lowest label confidence Rekognition returns)
  MIN_BRIGHTNESS  0.08   (below this the room is too dark to bother)
  ZONES_JSON      {}     (later: {"bed": [0.05, 0.40, 0.45, 0.85], ...} as left, top, right, bottom)
"""
import json
import os
import urllib.parse
from decimal import Decimal

import boto3

s3_client = boto3.client("s3")
rekognition_client = boto3.client("rekognition", region_name="us-east-1")
table = boto3.resource("dynamodb").Table(os.environ.get("TABLE_NAME", "catwatch-detections"))

MIN_CONFIDENCE = float(os.environ.get("MIN_CONFIDENCE", "70"))
MIN_BRIGHTNESS = float(os.environ.get("MIN_BRIGHTNESS", "0.08"))
ZONES = json.loads(os.environ.get("ZONES_JSON", "{}") or "{}")

# A cat only counts if one of these shows up...
CAT_NAMES = {"Cat", "Kitten", "Feline"}
# ...but we still record these related labels, since Rekognition adds them alongside a cat
RELATED_LABELS = {"Cat", "Kitten", "Feline", "Tabby", "Animal", "Pet", "Mammal", "Dog"}


def zone_for(cx, cy):
    """Which named zone contains the point (cx, cy)? Coordinates are 0-1 fractions of the photo."""
    for name, (left, top, right, bottom) in ZONES.items():
        if left <= cx <= right and top <= cy <= bottom:
            return name
    return "floor" if ZONES else "unzoned"


def analyze(bucket, key, row):
    response = rekognition_client.detect_labels(
        Image={"S3Object": {"Bucket": bucket, "Name": key}},
        MaxLabels=50,
        MinConfidence=MIN_CONFIDENCE,
    )
    labels = response.get("Labels", [])
    names = {label["Name"] for label in labels}

    row["cat_hits"] = sorted(names & RELATED_LABELS)
    row["labels"] = [label["Name"] for label in labels][:15]

    cats = [label for label in labels if label["Name"] in CAT_NAMES]
    if not cats:
        row.update(cat_detected=False, zone="not_seen")
        return

    # Instances = each cat Rekognition found, with a box around it
    boxes = [i for c in cats for i in c.get("Instances", []) if i.get("BoundingBox")]
    print(f"Cat label found; {len(boxes)} bounding box(es)")

    if boxes:
        best = max(boxes, key=lambda i: i["Confidence"])
        bb = best["BoundingBox"]
        cx = bb["Left"] + bb["Width"] / 2
        cy = bb["Top"] + bb["Height"] / 2
        row.update(
            cat_detected=True,
            confidence=round(best["Confidence"], 2),
            box={k.lower(): round(v, 4) for k, v in bb.items()},
            zone=zone_for(cx, cy),
        )
    else:  # Rekognition is sure there's a cat but gave no box
        row.update(
            cat_detected=True,
            confidence=round(max(c["Confidence"] for c in cats), 2),
            zone="unknown",
        )


def lambda_handler(event, context):
    rows = []
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = urllib.parse.unquote_plus(record["s3"]["object"]["key"])

        meta = s3_client.head_object(Bucket=bucket, Key=key).get("Metadata", {})
        captured_at = meta.get("captured-at") or record.get("eventTime", "")

        row = {
            "day": captured_at[:10],                 # partition key, e.g. 2026-11-25
            "captured_at": captured_at,              # sort key, local time from the Pi
            "image_key": key,
            "hour_of_day": int(captured_at[11:13]) if len(captured_at) >= 13 else -1,
            "trigger": meta.get("trigger", "unknown"),
            "skipped": False,
        }

        if meta.get("changed-since-last") == "false":
            row.update(skipped=True, skip_reason="unchanged")  # cat (if any) is where it was last time
        elif float(meta.get("brightness", "1")) < MIN_BRIGHTNESS:
            row.update(skipped=True, skip_reason="dark")
        else:
            analyze(bucket, key, row)

        # DynamoDB wants Decimal, not float
        table.put_item(Item=json.loads(json.dumps(row), parse_float=Decimal))
        print(json.dumps(row))
        rows.append(row)

    return {"statusCode": 200, "body": rows}
