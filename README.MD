# CatWatch 🐈

**A serverless computer vision pipeline that tracks where my cat spends his day.**

A Raspberry Pi camera takes a photo every 5 minutes and whenever it sees motion. Each photo lands in Amazon S3,
which triggers a Lambda function that asks Amazon Rekognition whether the cat is in frame and where. The cat's
position is matched to zones I drew around the room (the computer area, the rug, the food bowls, the cat tree),
and every photo is logged to DynamoDB along with its light level, so the data shows both where he was and when
the camera could actually see.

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
    Pi["Raspberry Pi 5<br/>Camera Module 3 NoIR"]
    S3[("S3 bucket<br/>photos/YYYY/MM/DD/")]
    L["Lambda<br/>catwatch-check-s3-upload"]
    R["Rekognition<br/>DetectLabels"]
    D[("DynamoDB<br/>catwatch-sightings")]
    Rep["Reports<br/>zones, hours, light"]

    Pi -->|upload + metadata| S3
    S3 -->|ObjectCreated event| L
    L <-->|is there a cat? where?| R
    L -->|one row per photo| D
    D --> Rep
```

1. **Capture (edge).** A Python service on the Pi takes a photo every 5 minutes, plus extra photos on motion.
   It attaches metadata (capture time, brightness, changed-since-last) and uploads to S3. If the network drops,
   photos queue on the Pi and upload when it comes back.
2. **Trigger.** An S3 event notification, filtered to `photos/` and `.jpg`, invokes the Lambda for each new photo.
3. **Detect.** The Lambda calls Rekognition `DetectLabels`. A photo counts as a sighting only when `Cat`, `Kitten`
   or `Feline` is returned with a bounding box. Broader labels like `Pet` or `Animal` alone don't count, so a
   stuffed animal can't pass as the cat.
4. **Locate.** The center of the cat's bounding box is checked against named zones: rectangles drawn once on a
   photo of the room with the included zone drawer, stored in `zones.json` and the Lambda's `ZONES_JSON` setting.
   Outside every zone counts as `floor`.
5. **Store.** Every photo gets a row: sightings with zone, confidence, bounding box and brightness; no-cat photos
   as `not_seen` with brightness. That's what separates "he wasn't there" from "it was too dark to tell."

## Results so far

From **623 photos** (Nov 23–27, 2026), the cat was seen in **87**:

| Spot | Sightings | Share |
| --- | ---: | ---: |
| Computer area | 28 | 32% |
| Rug | 24 | 28% |
| Food and water | 15 | 17% |
| Couch | 7 | 8% |
| Table | 6 | 7% |

- **Feeding window:** the food bowls are his top spot from 2–4pm, including his longest single stay (20 min).
- **Mornings and midday** he's mostly around the computer area.
- **Evenings** (after about 6pm) aren't reliable yet: I'm home and moving around, which triggers motion photos
  of me rather than him, and the room's light is uneven (see below).

Reports come from `tools/cat_report.py`: sightings per zone, an hour-by-hour table with each hour's average
light level, and his longest stays.

## What I've learned: known limits

- **Low light.** A test photo at average brightness 0.229 came back with no cat even though he was on the bed.
  Rekognition saw the bed, couch and TV, but no cat-like label down to 30% confidence. So lowering the threshold
  wouldn't help; the fix is better light. Hours with average brightness under 0.30 are flagged as untrustworthy.
- **Average brightness can mislead.** A lamp, window or TV raises the average while the cat sits in a dark patch.
- **One camera can't see depth.** A box on a cushion and the chair next to it overlap from the camera's view, so I
  merged them into one `computer_area` zone rather than guess.
- **Zone order matters.** Where zones overlap, the first listed wins, so small, specific zones go before big ones
  like `rug`.

## Security

- **Least privilege everywhere.** The Pi's IAM user can only upload to `photos/` in one bucket. The Lambda's role
  can read that bucket, call `DetectLabels`, and write to one table.
- **Rekognition needs `"Resource": "*"`** because `DetectLabels` doesn't support resource-level permissions. It's
  still limited to that single action.
- **Locked-down trigger.** The Lambda's resource policy only lets S3 invoke it from my bucket in my account
  (`SourceArn` + `SourceAccount` conditions).
- **Private bucket** with Block Public Access on. No credentials in this repo, and no photos of the apartment.
- **Remote access** to the Pi goes through Tailscale. No ports are open to the internet.

## Cost

Rekognition is the only meaningful cost at **$0.001 per image**. At one photo every 5 minutes that's at most about
**$8.64/month** if every photo is checked. A full backfill of 621 photos cost about $0.62. S3, Lambda and DynamoDB
at this volume cost well under $1–2/month.

## Repo layout

```
pi/          Capture service (catwatch.py), systemd unit
lambda/      live_function.py (runs on every new photo) and backfill_function.py (reprocesses old photos;
             a test event like {"prefix": "photos/2026/11/27/"} limits it to one day)
tools/       zone-drawer.html   draw zones on a room photo, plot sightings, copy ZONES_JSON
             cat_report.py      zones, hour-by-hour with light levels, longest stays
             rezone.py          re-assign zones from saved boxes (no Rekognition cost)
             backfill_boxes.py  one-time: add bounding boxes to older rows
zones.json   current zones (same value as the Lambdas' ZONES_JSON)
ARCHITECTURE.md, SETUP.md   design notes and Pi setup guide
```

## Roadmap

**Done**

- [x] Pi capture with interval + motion triggers and S3 metadata
- [x] S3 → Lambda → Rekognition pipeline
- [x] Bounding-box zones, drawn with a custom zone tool and checked against plotted sightings
- [x] Every photo logged, with brightness, so "not seen" and "too dark" are distinguishable
- [x] Reporting: top spots, hour-by-hour with light levels, longest stays
- [x] Free re-zoning from saved boxes, and a one-day-at-a-time backfill

**Next**

- [ ] **Cost guardrail:** an AWS Budget at $30/month with alerts at 50%, 80% and forecasted 100%
- [ ] **850nm IR illuminator** for the NoIR camera, so evening and night photos are usable, then re-test the
      photo that failed at 0.229 brightness
- [ ] **Spot-check accuracy:** review a sample of `not_seen` photos to measure how often Rekognition misses him,
      in daylight vs. low light
- [ ] **Calibrate the "too dark" cutoff** from real data: the brightness where sightings stop
- [ ] **Report page:** a generated HTML page with his top 5 spots, a cropped photo of him in each (cropped to his
      bounding box, so the room isn't shown), a heatmap over the room, and his daily rhythm
- [ ] **Hosted page:** publish that page on S3 + CloudFront, regenerated daily by a scheduled Lambda, with
      cropped cat photos only and the photo bucket kept private

**Later**

- [ ] Skip unchanged and dark photos before calling Rekognition (the Pi metadata is already in place)
- [ ] Ignore the TV's area in motion detection to cut junk photos
- [ ] Merge the live and backfill functions into one, and share zones from one place (S3 or SSM Parameter Store)
- [ ] API Gateway + Lambda `GET /stats` for a live dashboard
- [ ] Rethink the DynamoDB key (day + time) so the dashboard can Query instead of Scan
- [ ] Infrastructure as code with Terraform
