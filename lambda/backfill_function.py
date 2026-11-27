import json
import os
from datetime import datetime
from decimal import Decimal

import boto3

s3 = boto3.client('s3')
rekognition = boto3.client('rekognition')
dynamodb = boto3.resource('dynamodb')

BUCKET = 'catwatch-photos-john'
TABLE_NAME = 'catwatch-sightings'

# Zones come from the ZONES_JSON environment variable (copied from the zone drawer):
# {"couch": [left, top, right, bottom], ...} as fractions of the photo (0 to 1)
ZONES = json.loads(os.environ.get('ZONES_JSON', '{}'))

# Only these count as "the cat". 'Pet' and 'Animal' usually have no box,
# and could be something else (like a stuffed animal).
CAT_NAMES = ('Cat', 'Kitten', 'Feline')


def cat_box(labels):
    """Where is the cat? Returns its box (lowercase keys, 0-1 fractions), or None."""
    for name in CAT_NAMES:
        label = labels.get(name)
        if not label:
            continue
        boxes = [i for i in label.get('Instances', []) if 'BoundingBox' in i]
        if boxes:
            best = max(boxes, key=lambda i: i['Confidence'])
            return {k.lower(): round(v, 4) for k, v in best['BoundingBox'].items()}
    return None


def zone_for(box):
    """Which zone is the center of the cat's box in? Returns a zone name, or 'floor'."""
    if not box:
        return 'unknown'
    cx = box['left'] + box['width'] / 2
    cy = box['top'] + box['height'] / 2
    for name, (left, top, right, bottom) in ZONES.items():
        if left <= cx <= right and top <= cy <= bottom:
            return name
    return 'floor'


def photo_time(key, fallback):
    """The Pi names photos 20261125-150951-interval.jpg: that's the local time the photo was taken."""
    name = key.rsplit('/', 1)[-1]
    try:
        return datetime.strptime(name[:15], '%Y%m%d-%H%M%S').isoformat()
    except ValueError:
        return fallback  # not a Pi-named file: use the upload time instead


def photo_brightness(bucket, key):
    """The Pi tags each photo with brightness (0 = black, 1 = white). None for older photos without it."""
    try:
        value = s3.head_object(Bucket=bucket, Key=key).get('Metadata', {}).get('brightness')
        return Decimal(value) if value else None
    except Exception:
        return None


def lambda_handler(event, context):
    table = dynamodb.Table(TABLE_NAME)

    # List photos in the bucket. Test event {"prefix": "photos/2026/11/27/"} limits it to one day.
    paginator = s3.get_paginator('list_objects_v2')
    pages = paginator.paginate(Bucket=BUCKET, Prefix=event.get('prefix', 'photos/'))

    processed = 0
    cats_found = 0

    for page in pages:
        for obj in page.get('Contents', []):
            key = obj['Key']

            # Only process jpg/jpeg/png
            if not key.lower().endswith(('.jpg', '.jpeg', '.png')):
                continue

            timestamp = photo_time(key, obj['LastModified'].isoformat())

            try:
                response = rekognition.detect_labels(
                    Image={'S3Object': {'Bucket': BUCKET, 'Name': key}},
                    MinConfidence=70
                )
            except Exception as e:
                print(f"Rekognition error on {key}: {e}")
                continue

            labels = {l['Name']: l for l in response['Labels']}
            processed += 1

            brightness = photo_brightness(BUCKET, key)

            cat_label = next((labels[n] for n in CAT_NAMES if n in labels), None)
            if not cat_label:
                # Still log it, so "not seen" and "too dark to see" show up in the data
                item = {
                    'timestamp': timestamp,
                    'cat_detected': False,
                    'location': 'not_seen',
                    's3_key': key,
                    'source': 'backfill',
                }
                if brightness is not None:
                    item['brightness'] = brightness
                table.put_item(Item=item)
                print(f"No cat in {key} (brightness {brightness})")
                continue

            box = cat_box(labels)
            location = zone_for(box)

            item = {
                'timestamp': timestamp,
                'cat_detected': True,
                'location': location,
                'confidence': str(round(cat_label['Confidence'], 2)),
                's3_key': key,
                'source': 'backfill',
            }
            if brightness is not None:
                item['brightness'] = brightness
            if box:
                # DynamoDB wants Decimal, not float
                item['box'] = {k: Decimal(str(v)) for k, v in box.items()}

            table.put_item(Item=item)

            cats_found += 1
            print(f"Cat found in {key} at {location}")

    print(f"Done. Processed {processed} images, found cats in {cats_found}.")
    return {'processed': processed, 'cats_found': cats_found}
