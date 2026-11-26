import boto3

s3_client = boto3.client('s3')
rekognition_client = boto3.client('rekognition', region_name='us-east-1')

# Labels that indicate a cat is probably in the frame
CAT_LABELS = {'Cat', 'Dog', 'Kitten', 'Tabby', 'Animal', 'Pet', 'Mammal', 'Feline'}

def lambda_handler(event, context):
    # Step 1: Get the uploaded image details from the S3 event
    bucket = event['Records'][0]['s3']['bucket']['name']
    key = event['Records'][0]['s3']['object']['key']
    
    # Step 2: Call Rekognition
    response = rekognition_client.detect_labels(
        Image={
            'S3Object': {
                'Bucket': bucket,
                'Name': key
            }
        },
        MaxLabels=50,
        MinConfidence=70
    )
    
    # Step 3: Extract labels with confidence scores
    all_labels = [
        {'name': label['Name'], 'confidence': round(label['Confidence'], 2)}
        for label in response['Labels']
    ]
    
    # Step 4: Check if any cat-related labels were detected
    detected_names = {label['name'] for label in all_labels}
    cat_hits = detected_names & CAT_LABELS  # intersection of detected vs whitelist
    cat_detected = len(cat_hits) > 0
    
    # Step 5: Log everything
    print(f"All labels: {all_labels}")
    print(f"Cat-related hits: {cat_hits}")
    print(f"Cat detected: {cat_detected}")
    
    return {
        'statusCode': 200,
        'body': {
            'cat_detected': cat_detected,
            'cat_hits': list(cat_hits),
            'all_labels': all_labels,
            'image': key
        }
    }
