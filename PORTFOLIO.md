# CatWatch: Serverless Pet Monitoring Pipeline

*Raspberry Pi 5, Python 3.12, AWS Lambda, S3, Rekognition, DynamoDB, IAM*

Built an end-to-end, event-driven computer vision pipeline that tracks where my cat spends time at home,
from an edge camera to structured data in AWS.

- **Edge capture:** Python service on a Raspberry Pi 5 + Camera Module 3 takes a photo every 5 minutes and on motion,
  tags each one with metadata (capture time, brightness, changed-since-last), and uploads it to S3. Photos are queued
  locally and retried when the network drops.
- **Event-driven processing:** S3 event notifications (filtered to `photos/*.jpg`) trigger a Lambda that reads the
  metadata and calls Rekognition `DetectLabels` with a configurable confidence threshold.
- **Cost control:** the Pi already tags each photo with brightness and changed-since-last, so the Lambda can skip
  redundant frames before calling Rekognition, which charges per image *(planned, not deployed yet)*.
- **Location tracking:** maps the cat's Rekognition bounding box to named room zones (bed, couch, rug) calibrated on a
  fixed camera view *(in progress)*.
- **Data model:** one DynamoDB item per cat sighting with photo time, zone, confidence, bounding box and image key,
  ready for heatmaps.
- **Security:** least-privilege IAM. The Pi's user can only write to `photos/*` in one bucket. The Lambda role is
  scoped to that bucket and that table. The Lambda's invoke permission is restricted to my account and bucket. Remote
  device access goes through Tailscale, with no open ports.

*Next:* API Gateway + a static S3/CloudFront dashboard with a heatmap, and the AWS side moved into Terraform.

---

## Resume bullets

- Built a serverless computer vision pipeline (Raspberry Pi 5, S3, Lambda, Rekognition, DynamoDB) that detects and
  logs a pet's location from a home camera every 5 minutes and on motion
- Built the edge ingestion path in Python: the Pi queues photos locally, retries uploads after network loss, and
  attaches capture metadata as S3 object metadata
- Applied least-privilege IAM across device, function and service roles, including resource-policy conditions on
  S3-to-Lambda invocation

---

## Interview notes

- **Zones are coordinate-based** (my own calibrated zones), not ML-trained. Say so up front; it's a deliberate
  engineering choice for a fixed camera.
- **Rekognition's IAM permission has to be `*`:** `DetectLabels` doesn't support resource-level permissions. S3 and
  DynamoDB are scoped to one bucket and one table.
- **Confused-deputy protection:** the invoke permission's `SourceAccount` and `SourceArn` conditions mean only my bucket
  in my account can trigger the function.
- **Right now only cat sightings get a row.** Logging no-cat photos too would show time out of view (next step).
- **Cost math:** Rekognition costs $0.001 per image, which is about $8.64 a month at a 5-minute interval if every photo
  were checked. That's why the skip rules are next to deploy.
- **Partition key choice (to revisit):** a key like `day` + time would let the dashboard Query one day or a range.
  A unique key per photo forces a full-table Scan for every stats request: fine at this size, worth fixing before an API.
- **Honesty line:** only call it deployed once rows are confirmed in DynamoDB. The heatmap and query layer are next.
