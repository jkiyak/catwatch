"""catwatch live function: runs on every new photo (S3 trigger on photos/*.jpg).

Same rules as backfill_function.py, so both write identical rows:
- the cat counts only if Rekognition returns Cat / Kitten / Feline
- location = the zone (from ZONES_JSON) holding the center of the cat's box, else 'floor'
- timestamp = local photo time from the file name, so re-runs overwrite instead of duplicating
"""
import json
import os
import urllib.parse
from datetime import datetime
from decimal import Decimal

import boto3

s3 = boto3.client('s3')
rekognition = boto3.client('rekognition')
dynamodb = boto3.resource('dynamodb')

TABLE_NAME = os.environ.get('DYNAMODB_TABLE', 'catwatch-sightings')

# {"couch": [left, top, right, bottom], ...} from the zone drawer, as fractions of the photo (0 to 1)
ZONES = json.loads(os.environ.get('ZONES_JSON', '{}'))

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
        return fallback


def photo_brightness(bucket, key):
    """The Pi tags each photo with brightness (0 = black, 1 = white). None if missing."""
    try:
        value = s3.head_object(Bucket=bucket, Key=key).get('Metadata', {}).get('brightness')
        return Decimal(value) if value else None
    except Exception:
        return None


def lambda_handler(event, context):
    table = dynamodb.Table(TABLE_NAME)
    results = []

    for record in event.get('Records', []):
        bucket = record['s3']['bucket']['name']
        key = urllib.parse.unquote_plus(record['s3']['object']['key'])
        timestamp = photo_time(key, record.get('eventTime', ''))

        response = rekognition.detect_labels(
            Image={'S3Object': {'Bucket': bucket, 'Name': key}},
            MinConfidence=70
        )
        labels = {l['Name']: l for l in response['Labels']}
        brightness = photo_brightness(bucket, key)

        cat_label = next((labels[n] for n in CAT_NAMES if n in labels), None)
        if not cat_label:
            # Still log it, so "not seen" and "too dark to see" show up in the data
            item = {
                'timestamp': timestamp,
                'cat_detected': False,
                'location': 'not_seen',
                's3_key': key,
                'source': 'live',
            }
            if brightness is not None:
                item['brightness'] = brightness
            table.put_item(Item=item)
            print(f"No cat in {key} (brightness {brightness})")
            results.append({'image': key, 'cat_detected': False, 'brightness': str(brightness)})
            continue

        box = cat_box(labels)
        location = zone_for(box)

        item = {
            'timestamp': timestamp,
            'cat_detected': True,
            'location': location,
            'confidence': str(round(cat_label['Confidence'], 2)),
            's3_key': key,
            'source': 'live',
        }
        if brightness is not None:
            item['brightness'] = brightness
        if box:
            item['box'] = {k: Decimal(str(v)) for k, v in box.items()}  # DynamoDB wants Decimal

        table.put_item(Item=item)
        print(f"Cat found in {key} at {location}")
        results.append({'image': key, 'cat_detected': True, 'location': location})

    return {'statusCode': 200, 'body': results}
