import boto3
import json
from datetime import datetime, timezone
from decimal import Decimal

rekognition = boto3.client('rekognition')
dynamodb = boto3.resource('dynamodb')
table = dynamodb.Table('LJBehavior')

def analyze_and_store(image_key, bucket_name):
    response = rekognition.detect_labels(
        Image={'S3Object': {'Bucket': bucket_name, 'Name': image_key}},
        MaxLabels=10,
        MinConfidence=70
    )
    labels = response['Labels']
    label_names = [label['Name'] for label in labels]
    confidence_map = {
        label['Name']: Decimal(str(round(label['Confidence'], 1)))
        for label in labels
    }

    # NOTE: These keyword lists need updating based on real Rekognition output.
    # Rekognition returns scene labels like "Furniture", "Living Room" not
    # "Sleeping" or "Sitting". Review actual label values in DynamoDB and
    # update these lists to match.
    activity_keywords = ['Sleeping', 'Sitting', 'Walking', 'Running', 'Playing', 'Eating']
    location_keywords = ['Couch', 'Floor', 'Bed', 'Window', 'Chair', 'Table']

    top_activity = next((l for l in label_names if l in activity_keywords), 'Unknown')
    top_location = next((l for l in label_names if l in location_keywords), 'Unknown')
    cat_detected = 'Cat' in label_names

    now = datetime.now(timezone.utc)
    timestamp = now.isoformat()
    date_str = now.strftime('%Y-%m-%d')

    table.put_item(Item={
        'date': date_str,
        'timestamp': timestamp,
        'labels': label_names,
        'top_activity': top_activity,
        'top_location': top_location,
        'raw_confidence': confidence_map,
        'image_key': image_key,
        'cat_detected': cat_detected
    })

    print(f"Stored: {top_activity} on {top_location} | Cat detected: {cat_detected} at {timestamp}")
    return label_names

def lambda_handler(event, context):
    bucket = event['Records'][0]['s3']['bucket']['name']
    key = event['Records'][0]['s3']['object']['key']
    results = analyze_and_store(key, bucket)
    return {
        'statusCode': 200,
        'body': json.dumps({'labels': results})
    }
