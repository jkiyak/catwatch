# CatWatch 🐱

A serverless cat monitoring system built on AWS. A Raspberry Pi captures photos on a set interval, uploads them to S3, and a pipeline of AWS services analyzes each photo and logs behavioral data. A live dashboard visualizes 7 days of activity.

Built as a hands-on AWS learning project while studying for the SAA-C03 certification.

---

## Architecture

```
Raspberry Pi (rpicam-still)
    → S3 (catwatch-images)
        → Lambda (catwatch-rekognition) [triggered on upload]
            → Rekognition (detect_labels)
            → DynamoDB (LJBehavior)

Browser
    → S3 Static Site (index.html)
        → API Gateway
            → Lambda (catwatch-dashboard)
                → DynamoDB (LJBehavior)
```

**Every component is serverless** — no EC2, no servers to manage, no idle cost.

---

## AWS Services Used

| Service | Role |
|---|---|
| S3 | Photo storage + static website hosting |
| Lambda | Write pipeline (Rekognition → DynamoDB) + read API (DynamoDB → JSON) |
| Rekognition | Label detection on each photo |
| DynamoDB | Time-series behavioral data store |
| API Gateway | HTTP API exposing the read Lambda publicly |
| IAM | Least-privilege roles for Pi uploader and Lambda functions |

---

## Hardware

| Component | Detail |
|---|---|
| Board | Raspberry Pi 5 2GB |
| Camera | Camera Module 3 Wide NoIR |
| Storage | 32GB microSD |
| Power | 27W USB-C PSU |
| Camera port | CAM1 (CAM0 latch broken) |

**Remote access:** Raspberry Pi Connect (`connect.raspberrypi.com`)

---

## How It Works

### Photo Capture (Pi)
`pi/catwatch.py` runs every 5 minutes via cron. It captures a photo using `rpicam-still`, uploads it to S3 under the `images/` prefix, and deletes the local copy.

```
*/5 * * * * /usr/bin/python3 /home/pi/catwatch/catwatch.py >> /home/pi/catwatch/catwatch.log 2>&1
```

### Analysis Pipeline (Lambda → Rekognition → DynamoDB)
Every S3 upload triggers `lambda/rekognition.py`. It calls Rekognition's `detect_labels` API (up to 10 labels, ≥70% confidence), extracts activity and location keywords, and writes a record to DynamoDB.

**DynamoDB schema:**
- Partition key: `date` (String, format: `YYYY-MM-DD`)
- Sort key: `timestamp` (String, ISO 8601)
- Fields: `labels`, `top_activity`, `top_location`, `raw_confidence`, `image_key`, `cat_detected`

### Dashboard API (Lambda → API Gateway)
`lambda/dashboard.py` queries the last 7 days from DynamoDB (one query per date, using the partition key), aggregates the data, and returns JSON. Exposed publicly via API Gateway HTTP API.

### Frontend (S3 Static Site)
`dashboard/index.html` is a single-file dashboard using Chart.js. On load it calls the API Gateway URL, receives JSON, and renders:
- Summary stat cards (total photos, detections, detection rate, top location)
- Hourly activity bar chart
- Location breakdown donut chart
- Recent detections list with Rekognition labels

---

## IAM Design

Least privilege applied at every layer:

| Principal | Permissions |
|---|---|
| `catwatch-pi` IAM user | `s3:PutObject` on `catwatch-images/images/*` only |
| `catwatch-rekognition` Lambda role | `AmazonRekognitionReadOnlyAccess`, `AmazonDynamoDBFullAccess`, `AmazonS3ReadOnlyAccess` |
| `catwatch-dashboard` Lambda role | `AmazonDynamoDBReadOnlyAccess` only |

---

## Known Limitations

**`top_activity` always returns Unknown**
Rekognition returns scene labels (`Furniture`, `Living Room`, `Electronics`) not behavioral labels (`Sleeping`, `Sitting`). The keyword list needs updating based on real label output from DynamoDB. Fix: review actual label values and remap to inferred activities.

**Location detection is scene-level, not cat-level**
`top_location` reflects what furniture is visible in the frame, not specifically where the cat is. Rekognition detects the whole scene. Proper fix would use bounding boxes to check spatial overlap between the Cat label and location labels.

**Windowsill blind spot**
The cat frequently sits on a backlit windowsill and appears as a silhouette. Rekognition consistently fails to detect the cat in this position. A second camera angle would be needed to cover it.

---

## What's Next

- [ ] Fix `top_activity` keyword mapping using real Rekognition label data
- [ ] SNS text alerts when cat is detected
- [ ] Bounding box location detection for accurate `top_location`
- [ ] Separate S3 buckets for photos (private) and dashboard (public)
- [ ] CloudFront + signed URLs for photo access

---

## Setup Notes

If replicating this project:
- Use `rpicam-still` not `libcamera-still` (deprecated on newer Raspberry Pi OS)
- DynamoDB Decimal values require a custom JSON encoder (`DecimalEncoder`) for Lambda responses
- API Gateway CORS headers must be set both in the Lambda response and in API Gateway itself
- Lambda default timeout (3s) is too short for 7-day DynamoDB queries — set to 30s
- CloudWatch logs are in UTC
