# CatWatch 🐈

**A serverless computer vision pipeline that tracks where my cat spends his day.**

A Raspberry Pi camera takes a photo every 5 minutes and whenever it sees motion. Each photo lands in Amazon S3,
which triggers a Lambda function that asks Amazon Rekognition whether the cat is in frame and where. The cat's
position is matched to zones I drew around the room (the couch, the computer box, the floor), and every sighting
is saved to DynamoDB for reporting.

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![AWS Lambda](https://img.shields.io/badge/AWS-Lambda-FF9900?logo=awslambda&logoColor=white)
![Amazon S3](https://img.shields.io/badge/Amazon-S3-569A31?logo=amazons3&logoColor=white)
![Rekognition](https://img.shields.io/badge/Amazon-Rekognition-01A88D)
![DynamoDB](https://img.shields.io/badge/Amazon-DynamoDB-4053D6?logo=amazondynamodb&logoColor=white)
![Raspberry Pi](https://img.shields.io/badge/Raspberry%20Pi-5-A22846?logo=raspberrypi&logoColor=white)

---

## How it works

```mermaid
flowchart LR
    Pi["Raspberry Pi 5<br/>Camera Module 3"]
    S3[("S3 bucket<br/>photos/YYYY/MM/DD/")]
    L["Lambda<br/>catwatch-check-s3-upload"]
    R["Rekognition<br/>DetectLabels"]
    D[("DynamoDB<br/>catwatch-sightings")]
    Rep["Reports<br/>zones by hour"]

    Pi -->|upload + metadata| S3
    S3 -->|ObjectCreated event| L
    L <-->|is there a cat? where?| R
    L -->|one row per sighting| D
    D --> Rep
```

1. **Capture (edge).** A Python service on the Pi takes a photo every 5 minutes, plus extra photos on motion.
   It attaches metadata (capture time, brightness, changed-since-last) and uploads to S3. If the network drops,
   photos queue on the Pi and upload when it comes back.
2. **Trigger.** An S3 event notification, filtered to `photos/` and `.jpg`, invokes the Lambda for each new photo.
3. **Detect.** The Lambda calls Rekognition `DetectLabels`. A photo counts as a sighting only when `Cat`, `Kitten`
   or `Feline` is returned with a bounding box. Broader labels like `Pet` or `Animal` alone don't count.
4. **Locate.** The center of the cat's bounding box is checked against named zones, rectangles drawn once on a
   photo of the room with the included zone drawer tool. Outside every zone counts as `floor`.
5. **Store.** Each sighting is written to DynamoDB with the photo time, zone, confidence, bounding box and S3 key.

## First results

A backfill run over the existing photos processed **449 photos** and found the cat in **66**, each placed in a zone.
Zone and hour-by-hour reports come from `tools/cat_report.py`.

## Security

- **Least privilege everywhere.** The Pi's IAM user can only upload to `photos/` in one bucket. The Lambda's role
  can read that bucket, call `DetectLabels`, and write to one table.
- **Rekognition needs `"Resource": "*"`** because `DetectLabels` doesn't support resource-level permissions. It's
  still limited to that single action.
- **Locked-down trigger.** The Lambda's resource policy only lets S3 invoke it from my bucket in my account
  (`SourceArn` + `SourceAccount` conditions).
- **Private bucket** with Block Public Access on. No credentials in this repo.
- **Remote access** to the Pi goes through Tailscale. No ports are open to the internet.

## Cost

Rekognition is the only meaningful cost at **$0.001 per image**. At one photo every 5 minutes that's at most
about **$8.64/month** if every photo is checked. S3, Lambda and DynamoDB at this volume cost well under $1–2/month.

## Repo layout

```
pi/        Capture service, systemd unit, settings template, IAM policy for the Pi
lambda/    Live function (runs per photo) and backfill function (reprocesses old photos)
tools/     Zone drawer (HTML), report script, box backfill script
docs/      Architecture notes and Pi setup guide
```

## Roadmap

- [x] Pi capture with interval + motion triggers and S3 metadata
- [x] S3 → Lambda → Rekognition pipeline
- [x] Bounding-box zones and DynamoDB sightings
- [ ] Skip unchanged and dark photos before calling Rekognition (Pi metadata is already in place)
- [ ] Log no-cat photos too, to measure time out of view
- [ ] API Gateway + Lambda `GET /stats`
- [ ] Dashboard on S3 + CloudFront: heatmap over a room photo
- [ ] Infrastructure as code with Terraform
