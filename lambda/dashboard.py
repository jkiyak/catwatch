import boto3
import json
from datetime import datetime, timezone, timedelta
from collections import defaultdict
from decimal import Decimal

dynamodb = boto3.resource('dynamodb', region_name='us-east-1')
table = dynamodb.Table('LJBehavior')

class DecimalEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, Decimal):
            return float(obj)
        return super().default(obj)

def lambda_handler(event, context):
    # Query the last 7 days by date (partition key)
    today = datetime.now(timezone.utc)
    dates = [(today - timedelta(days=i)).strftime('%Y-%m-%d') for i in range(7)]

    all_items = []
    for date in dates:
        response = table.query(
            KeyConditionExpression=boto3.dynamodb.conditions.Key('date').eq(date)
        )
        all_items.extend(response.get('Items', []))

    # Summary stats
    total = len(all_items)
    cat_detected_count = sum(1 for i in all_items if i.get('cat_detected') == True)
    detection_rate = round((cat_detected_count / total * 100), 1) if total > 0 else 0

    # Detections by hour (UTC)
    by_hour = defaultdict(int)
    for item in all_items:
        if item.get('cat_detected'):
            hour = int(item['timestamp'][11:13])
            by_hour[hour] += 1
    by_hour_list = [by_hour.get(h, 0) for h in range(24)]

    # Location breakdown (cat-detected records only)
    location_counts = defaultdict(int)
    for item in all_items:
        if item.get('cat_detected'):
            loc = item.get('top_location', 'Unknown')
            location_counts[loc] += 1

    # Most recent 5 detections
    detected_items = [i for i in all_items if i.get('cat_detected')]
    detected_items.sort(key=lambda x: x['timestamp'], reverse=True)
    recent = [
        {
            'timestamp': i['timestamp'],
            'location': i.get('top_location', 'Unknown'),
            'labels': i.get('labels', [])
        }
        for i in detected_items[:5]
    ]

    payload = {
        'total_photos': total,
        'cat_detected_count': cat_detected_count,
        'detection_rate': detection_rate,
        'by_hour': by_hour_list,
        'location_counts': dict(location_counts),
        'recent_detections': recent,
        'dates_queried': dates
    }

    return {
        'statusCode': 200,
        'headers': {
            'Access-Control-Allow-Origin': '*',
            'Content-Type': 'application/json'
        },
        'body': json.dumps(payload, cls=DecimalEncoder)
    }
