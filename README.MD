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

**Live report: [LJ's favorite spots](https://d115iwatwvxugg.cloudfront.net)**, hosted on S3 + CloudFront.

---

## How it works

```mermaid
flowchart LR
    Pi["Raspberry Pi 5<br/>Camera Module 3 NoIR"]
    S3[("S3 bucket<br/>photos/YYYY/MM/DD/")]
    L["Lambda<br/>catwatch-check-s3-upload"]
    R["Rekognition<br/>DetectLabels"]
    D[("DynamoDB<br/>catwatch-sightings")]
    Rep["make_report.py<br/>report page"]
    Site[("S3 site bucket<br/>private")]
    CF["CloudFront<br/>HTTPS + OAC"]

    Pi -->|upload + metadata| S3
    S3 -->|ObjectCreated event| L
    L <-->|is there a cat? where?| R
    L -->|one row per photo| D
    D --> Rep
    Rep -->|index.html| Site
    Site --> CF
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
6. **Publish.** `tools/make_report.py` builds a one-file report page (top spots with a cropped photo of him in each,
   a heatmap, his hour-by-hour rhythm), uploaded to a private S3 bucket and served through CloudFront with Origin
   Access Control. The public version draws the room from the zones instead of showing a real photo of it.

## Results so far

Counting only photos taken since the camera settled into its current spot (Nov 25 evening through Dec 4),
LJ was seen in **63 of 997 photos**:

| Spot | Sightings | Share |
| --- | ---: | ---: |
| Food and water | 26 | 41% |
| Computer area (a box on a cushion by the desk) | 15 | 24% |
| Rug | 10 | 16% |
| Floor | 4 | 6% |
| Couch | 4 | 6% |
| Table | 2 | 3% |
| Bed | 1 | 2% |
| Toy box | 1 | 2% |

- **He grazes.** Food and water is his top spot, with visits spread across the day instead of one or two meals.
- **The computer box was a phase.** All 15 of its sightings came in the first few days; he stopped using it after that.
- **Busiest hours** are around 5am, 1pm and 5pm.
- **Light is no longer the problem.** Every hour now averages 0.42 brightness or more, above the 0.30 "too dark" line.
- **Not seen usually means out of view.** A random spot-check of 10 `not_seen` photos (`tools/spot_check.py`) found
  him in none of them, so most of the 93% "not seen" is likely time spent where the camera can't see (under the bed, the
  litter box), not Rekognition missing him.

## What I've learned: known limits

- **Low light.** A test photo at average brightness 0.229 came back with no cat even though he was on the bed.
  Rekognition saw the bed, couch and TV, but no cat-like label down to 30% confidence. So lowering the threshold
  wouldn't help; the fix is better light. Hours with average brightness under 0.30 are flagged as untrustworthy.
- **Average brightness can mislead.** A lamp, window or TV raises the average while the cat sits in a dark patch.
- **One camera can't see depth.** A box on a cushion and the chair next to it overlap from the camera's view, so I
  merged them into one `computer_area` zone rather than guess.
- **The camera moved.** It was in a different spot on Nov 23 and 24. Sightings from those days landed in the wrong
  zones, which made `computer_area` look far more popular than it is. I found it with `tools/camera_check.py`, which
  compares the outlines in each day's photos against the photo the zones were drawn on, and excluded everything
  before the camera settled (`--since 2026-11-25T19:00`).
- **Zones must cover where the cat sits, not just the object.** When he eats, he sits in front of the bowls, so the
  center of his box lands below them. Stretching the food zone moved 23 sightings from `rug` to `food_and_water`.
- **CloudFront AccessDenied wasn't a permissions problem.** With a private bucket, a missing file also comes back as
  AccessDenied. The bare domain failed until the distribution's default root object was set to `index.html`.
- **Zone order matters.** Where zones overlap, the first listed wins, so small, specific zones go before big ones
  like `rug`.
- **Resolution change (Dec 4, 2026, 3:51pm):** photos went from 1920×1080 to the camera's full 4608×2592, to help
  detect LJ when he's far from the camera. Compare sighting rates before and after this point.

## Security

- **Least privilege everywhere.** The Pi's IAM user can only upload to `photos/` in one bucket. The Lambda's role
  can read that bucket, call `DetectLabels`, and write to one table.
- **Rekognition needs `"Resource": "*"`** because `DetectLabels` doesn't support resource-level permissions. It's
  still limited to that single action.
- **Locked-down trigger.** The Lambda's resource policy only lets S3 invoke it from my bucket in my account
  (`SourceArn` + `SourceAccount` conditions).
- **Private bucket** with Block Public Access on. No credentials in this repo, and no photos of the apartment.
- **Remote access** to the Pi goes through Tailscale. No ports are open to the internet.

- **Hardened site.** CloudFront serves the report with AWS's managed SecurityHeadersPolicy (HSTS, no-sniff,frame protection), and a $30/month AWS Budget alerts me at 50%, 80% and forecasted 100%.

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
             make_report.py     builds the report page (photo, illustrated, blueprint... backgrounds)
             camera_check.py    finds days when the camera moved, as a contact sheet of photos + scores
             cat_report.py      zones, hour-by-hour with light levels, longest stays
             spot_check.py      random sample of not_seen photos as a contact sheet, to measure misses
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
- [x] Detected camera moves and limited the data to one consistent camera position
- [x] Report page with cropped photos of him, a heatmap and his daily rhythm
- [x] Hosted on S3 + CloudFront with Origin Access Control (bucket stays private), with a privacy-safe illustrated
      room instead of a real photo
- [x] A full week of data from the fixed camera position, plus a spot-check of `not_seen` photos to measure misses
- [x] Higher-resolution photos (1920×1080 → 4608×2592) from Dec 4, 2026, 3:51pm

**Next**

- [ ] **Nightly rebuild:** an EventBridge schedule runs a Lambda that rebuilds the page from DynamoDB, uploads it and
      refreshes CloudFront, so the site is always current
- [x] **Cost guardrail:** an AWS Budget at $30/month with alerts at 50%, 80% and forecasted 100%
- [ ] **850nm IR illuminator** so evening and night photos are usable

**Later**

- [ ] **Terraform** for the whole AWS side: buckets, table, Lambdas, roles, CloudFront
- [ ] **GitHub Actions with OIDC** (no stored AWS keys) to deploy Lambda and Terraform changes on push
- [ ] Skip unchanged and dark photos before calling Rekognition (the Pi metadata is already in place)
- [ ] Ignore the TV's area in motion detection to cut junk photos
- [ ] Merge the live and backfill functions, and share zones from one place (S3 or SSM Parameter Store)
- [ ] Rethink the DynamoDB key (day + time) so reports can Query instead of Scan
