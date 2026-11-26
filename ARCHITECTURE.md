# catwatch: architecture

catwatch answers one question: **where is my cat, and what does its day look like?**
A Raspberry Pi takes a photo every few minutes and on motion, uploads it with metadata to S3, and
Rekognition finds the cat in each photo. The results build up into patterns: favorite spots,
nap times, meal times.

It's also a portfolio piece: an edge device, event-driven serverless (S3 → Lambda), a managed
AI service, least-privilege IAM, cost control, and (later) Terraform for the AWS side.

---

## How it fits together

```mermaid
flowchart LR
    Pi["Raspberry Pi 5<br/>catwatch.py<br/>photo every 5 min + on motion<br/>local spool + retry"]
    S3[("S3 bucket<br/>catwatch-photos-john<br/>photos/YYYY/MM/DD/")]
    L["Lambda recognizer<br/>runs on each new photo"]
    R["Rekognition<br/>DetectLabels<br/>Cat label + bounding box"]
    D[("DynamoDB<br/>one row per photo / sighting")]
    BF["Backfill Lambda<br/>re-checks every photo<br/>already in S3"]
    T["PC tools<br/>cat_report.py<br/>backfill_boxes.py<br/>zone-drawer.html"]

    Pi -->|upload + object metadata| S3
    S3 -->|ObjectCreated photos/*.jpg| L
    L <-->|S3 object reference| R
    L -->|PutItem| D
    BF -->|ListObjects| S3
    BF <--> R
    BF -->|PutItem| D
    D -->|Scan| T
    T -->|ZONES_JSON| L
```

- The Pi only takes and uploads photos. Everything after the upload is **event-driven**: a new
  object in S3 triggers the Lambda, so nothing runs when no photos arrive.
- The Lambda **doesn't download the photo**. It passes Rekognition the S3 location, and
  Rekognition reads the photo directly, using the Lambda role's permissions.
- Zones close the loop by hand: plot past cat boxes in the zone drawer, draw zones around the
  clusters, paste the result into the Lambda's `ZONES_JSON` environment variable.

---

## Components and status

| Component | File | What it does | Status |
| --- | --- | --- | --- |
| Capture service | `pi/catwatch.py` | Motion + interval photos, metadata sidecar, spool, upload | Running on the Pi as systemd `catwatch` |
| Prototype Lambda | `lambda/live_function.py` | Logs labels, no DynamoDB write. Counts `Dog`/`Animal`/`Pet` as "cat" | Superseded. Kept for history |
| Sightings Lambda (v1) | `lambda/backfill_function.py` (same row shape the live v1 wrote) | Cat-only rows in `catwatch-sightings` keyed by `timestamp` | Produces the rows `cat_report.py` reads |
| Recognizer Lambda (v2) | `lambda/lambda_function.py` | Row for **every** photo, skip rules, `day` + `captured_at` keys, zones | Written. Not confirmed deployed |
| Backfill Lambda | `lambda/backfill_function.py` | Runs Rekognition on every photo already in `photos/` | Manual run. Bucket + table hardcoded |
| Box backfill | `tools/backfill_boxes.py` | Adds a `box` to old rows that lack one; asks before spending | PC script |
| Report | `pi/cat_report.py` | Zone counts, by-hour table, longest stays | PC script (lives in `pi/` but runs on the PC) |
| Zone drawer | `tools/zone-drawer.html` | Plot box centers on a photo, draw zones, copy `ZONES_JSON`, test one box | Built. Zones not drawn yet (`zones.json` is empty) |

---

## Hardware

| Part | What | Notes |
| --- | --- | --- |
| Board | Raspberry Pi 5 | Check heat with `vcgencmd measure_temp`. Get a case with a fan if it's over 80°C |
| Camera | Camera Module 3 NoIR Wide (imx708) | Continuous autofocus. Pinkish colors by day. Needs an IR light to see at night |
| Fallback camera | Any USB webcam | `CATWATCH_CAMERA=auto` tries the Pi camera first, then USB via OpenCV |
| Mounting | Mounted upside down | Flipped in software with `CATWATCH_ROTATE=180` |
| Placement | Right end of the top kitchen shelf, aimed through the doorway | Keep the box fan off or out of frame, door open, Pi away from toaster/air fryer |
| OS | Raspberry Pi OS Lite 64-bit, hostname `catwatch` | systemd service `catwatch`, `Restart=always`. Remote access via Tailscale |
| To buy | Camera case with tripod mount | Maybe later: Pi 5 case with fan, 850nm IR light |

---

## Edge capture (`pi/catwatch.py`)

1. The camera runs two streams: 1920×1080 for photos, 320×240 grayscale for motion checks.
2. Every `CHECK_EVERY` (1 s) it compares the small frame to the last one. A pixel "changed" if it moved more than
   `PIXEL_DELTA` (25 of 255).
3. It takes a photo when:
   - `INTERVAL_MIN` (5) minutes have passed → `interval`, or
   - at least `MOTION_FRACTION` (2%) of pixels changed and `COOLDOWN` (30 s) has passed → `motion`.
   - Also one `startup` photo, and `test` from `--test`.
4. Each photo lands in `spool/` with a `.json` sidecar holding its metadata.
5. The spool uploads right away. On failure it backs off 60 s and retries. The spool keeps at most
   `MAX_SPOOL` (500) photos and drops the oldest past that.

Settings come from `pi/catwatch.env` (gitignored; real env vars win).

### S3 layout

```
s3://catwatch-photos-john/photos/2026/11/23/20261123-143000-interval.jpg
s3://catwatch-photos-john/photos/2026/11/23/20261123-143212-motion.jpg
```

The file name is the Pi's **local** capture time plus the trigger (`startup`, `interval`, `motion`, `test`).

### Metadata on each photo (S3 object metadata)

| Key | Example | Why |
| --- | --- | --- |
| `device-id` | `catwatch-kitchen` | Lets a second camera be added later |
| `captured-at` | `2026-11-23T14:30:00-05:00` | When the photo was taken, not when it was uploaded |
| `trigger` | `interval` / `motion` | Which rule took the photo |
| `motion-score` | `0.0340` | Share of pixels that changed since the last frame |
| `brightness` | `0.410` | Average light level, 0–1. Low = dark room, photo likely useless |
| `changed-since-last` | `true` / `false` | Compared with the **last photo** (not last frame), same 2% threshold. False = same scene |

---

## Data design

There are **two row shapes** in the code right now. v1 is what the existing data and `cat_report.py` use. v2 is
the redesign in `lambda/lambda_function.py`. Moving to v2 is the main open migration.

### v1: cat sightings only (`catwatch-sightings`)

Written by the earlier live Lambda and by `backfill_function.py`. Read by `cat_report.py`.

| Field | Example |
| --- | --- |
| Key `timestamp` | `2026-11-25T15:09:51` (local time, parsed from the file name) |
| `location` | `bed` / `floor` / `unknown` (cat found, no box) |
| `confidence` | `"92.55"` (stored as a string) |
| `s3_key` | `photos/2026/11/25/20261125-150951-interval.jpg` |
| `box` | `{left, top, width, height}` as 0–1 fractions (added later by `backfill_boxes.py` where missing) |
| `box_missing` | `true` when a re-check found no cat box |
| `source` | `backfill` (rows from the backfill Lambda) |

Limits: no row when the cat isn't seen, so "time out of view" is invisible. One key per photo means every report is
a full-table Scan.

### v2: one row per photo (`lambda_function.py`)

| Field | Example |
| --- | --- |
| Partition key `day` | `2026-11-23` |
| Sort key `captured_at` | `2026-11-23T14:30:00-05:00` (from metadata; falls back to the S3 event time) |
| `image_key` | `photos/2026/11/23/20261123-143000-interval.jpg` |
| `hour_of_day` | `14` (local) |
| `trigger` | `interval` / `motion` |
| `skipped` + `skip_reason` | `true`, `unchanged` or `dark` (photo not sent to Rekognition) |
| `cat_detected` | `true` only when `Cat`, `Kitten` or `Feline` appears |
| `cat_hits` | related labels seen, e.g. `["Animal", "Cat", "Mammal", "Pet"]` |
| `confidence` | `92.55` (number) |
| `box` | `{left: 0.42, top: 0.55, width: 0.18, height: 0.20}` |
| `zone` | zone name / `floor` / `unzoned` (no zones set) / `unknown` (cat, no box) / `not_seen` |
| `labels` | top 15 label names |

`day` + `captured_at` lets a dashboard Query one day or a time range instead of scanning.

Environment variables: `TABLE_NAME` (code default `catwatch-detections`), `MIN_CONFIDENCE` (70),
`MIN_BRIGHTNESS` (0.08), `ZONES_JSON`.

---

## Where's the cat

1. **Is there a cat?** One of `Cat`, `Kitten`, `Feline` at confidence ≥ `MIN_CONFIDENCE` (70).
   `Pet`/`Animal` alone don't count: they usually have no box and could be a stuffed animal.
2. **Where is it?** Take the highest-confidence box and its center. Boxes are fractions of the photo,
   so 0.42 means 42% of the way across.
3. **Which zone?** First zone in `ZONES_JSON` whose rectangle holds the center:
   `{"bed": [left, top, right, bottom], ...}`. Overlaps: earlier zone wins.
4. Outside every zone → `floor`. No zones configured → `unzoned` (v2). No cat → `not_seen` (v2 only).

Zones to start with: **bed, couch, rug, desk chair, TV stand, doorway**. Add food bowls if they're in view.
Draw them around where the plotted dots cluster, not where you guess the cat goes.

The plain `Cat` label is enough for a one-cat apartment. Custom Labels (training a model to tell this cat apart
from others) costs far more.

### Reports today (`cat_report.py`)

- Where he was seen: count and share per zone
- By hour: sightings per hour and the top zone that hour
- Longest stays: back-to-back sightings in the same zone less than 10 min apart
- `--since` / `--until` filter on `timestamp`

---

## IAM

| Who | Allowed | Not allowed |
| --- | --- | --- |
| `catwatch-pi` (IAM user, keys on the Pi only, profile `catwatch`) | `s3:PutObject`, `s3:GetObject` on `photos/*`. `s3:ListBucket` on the bucket (`head_bucket` check) | Everything else |
| Recognizer Lambda role | `s3:GetObject` on `photos/*` (covers `head_object`, and Rekognition reads with it). `rekognition:DetectLabels` on `*` (no resource-level support). `dynamodb:PutItem` on the table. CloudWatch Logs | Everything else |
| Backfill Lambda role | Same as above plus `s3:ListBucket` on the bucket | — |
| You on the PC (SSO/admin profile) | `dynamodb:Scan`/`UpdateItem` and Rekognition for the PC tools | — |
| S3 → Lambda | Resource-based policy on the Lambda with `SourceAccount` + `SourceArn` conditions (confused-deputy protection) | Without it, the trigger silently does nothing |

- The bucket keeps **Block Public Access** on.
- Rekognition must be in the **same region** as the bucket (`us-east-1`).
- Later: replace the Pi's long-lived key with IoT Core certificates or IAM Roles Anywhere.

---

## Cost

Rekognition `DetectLabels` costs $0.001 per image (first million per month). The free tier covers 1,000 a month,
but only while the account is in its free tier period.

| Interval | Photos per month | Rekognition if every photo is checked |
| --- | --- | --- |
| Every 1 min | 43,200 | about $43 |
| Every 5 min | 8,640 | about $8.64 |
| Every 10 min | 4,320 | about $4.32 |

Motion photos add to these. v2 skips `changed-since-last: false` and dark photos before calling Rekognition, which
is the main cost lever. The backfill Lambda and `backfill_boxes.py` re-check photos, so each run costs $0.001 per
photo again (`backfill_boxes.py` prints the cost and asks first).
S3, Lambda and DynamoDB at this size should total under $1–2 a month. Check Cost Explorer after a week.

---

## Repo layout

```
catwatch/
    ARCHITECTURE.md       ← this file
    PORTFOLIO.md          ← writeup, resume bullets, interview notes
    README.MD             ← older plain-text copy of PORTFOLIO.md
    SETUP.md              ← flashing the SD card, Pi install steps
    zones.json            ← empty; meant to hold the drawn zones
    lambda/
        lambda_function.py    ← recognizer v2 (S3 event → skip rules → Rekognition → DynamoDB)
        backfill_function.py  ← one-off: run Rekognition on every photo already in S3 (v1 rows)
        live_function.py      ← first prototype, logs only
    pi/
        catwatch.py           ← capture + upload (runs on the Pi)
        catwatch.env          ← real settings (gitignored)
        catwatch.service      ← systemd unit (replace PI_USER)
        cat_report.py         ← zone/hour report from DynamoDB (runs on the PC)
    tools/
        zone-drawer.html      ← plot cat boxes, draw zones, copy ZONES_JSON
        backfill_boxes.py     ← add missing boxes to old rows
        catwatch.py           ← duplicate of pi/catwatch.py
```

Not in the repo yet: `catwatch.env.example`, the IAM policy JSON files, `infra/` (Terraform).

Deploying Pi code from the PC:

```powershell
scp ".\pi\catwatch.py" jkiyak@catwatch.local:~/catwatch/
ssh jkiyak@catwatch.local "sudo systemctl restart catwatch"
```

---

## Known issues in the code

- **Interval setting is ignored.** `catwatch.env` sets `CATWATCH_HEARTBEAT_MIN`, but `catwatch.py` reads
  `CATWATCH_INTERVAL_MIN`. The Pi runs on the default (5 min). Rename the env line.
- **Table name mismatch.** v2's default is `catwatch-detections`; existing data is in `catwatch-sightings`. Set
  `TABLE_NAME` explicitly, or create the new table on purpose.
- **Schema split.** `cat_report.py` reads `timestamp`/`location`; v2 writes `captured_at`/`zone`. The report needs
  updating when v2 goes live.
- **`backfill_function.py`** hardcodes the bucket and table, writes `unknown` (not `floor`) when there's no box,
  and re-checks every photo on every run with no skip list.
- **`live_function.py`** treats `Dog`, `Animal`, `Pet` as a cat hit. Fine as a prototype, wrong as a detector.
- **`tools/catwatch.py`** duplicates `pi/catwatch.py`. Delete one so they can't drift.

---

## Done

- [x] Pi 5 + Camera Module 3 running catwatch as a systemd service (flipped 180° in software)
- [x] Photo every 5 minutes + on motion, with S3 object metadata on every upload; local spool with retry
- [x] Bucket `catwatch-photos-john` and least-privilege `catwatch-pi` user in the sandbox account
- [x] Remote SSH from anywhere through Tailscale
- [x] Lambda triggered by `photos/*.jpg`, calling Rekognition (`Cat` at 92.55% on a real photo)
- [x] Table `catwatch-sightings` holding cat sightings (v1 rows)
- [x] Backfill Lambda for photos already in S3, and `backfill_boxes.py` for missing boxes
- [x] `cat_report.py`: zone shares, by-hour table, longest stays
- [x] Zone drawer: plot box centers, draw zones, export `ZONES_JSON`, test a box
- [x] Recognizer v2 written: every-photo rows, skip rules, `day` + `captured_at` keys

## Next steps

**Now: finish v2 and zones**

- [ ] Fix `CATWATCH_HEARTBEAT_MIN` → `CATWATCH_INTERVAL_MIN` in `catwatch.env`
- [ ] Decide the table: new `catwatch-detections` (`day` + `captured_at`) or migrate `catwatch-sightings`
- [ ] Deploy `lambda_function.py`, run a test event, confirm a row and `1 bounding box(es)` in the log
- [ ] Plot existing boxes in the zone drawer, draw zones, set `ZONES_JSON`, save a copy to `zones.json`
- [ ] Update `cat_report.py` for v2 fields and use a Query by `day` instead of a Scan

**Then: tidy up**

- [ ] Check Cost Explorer after the first week of v2 (Rekognition is the only real cost)
- [ ] Delete the leftover resource-policy statement `2dc5756d` (the `bucket/*` one that never matches)
- [ ] Narrow the Lambda's S3 read from the whole bucket to `photos/*`
- [ ] S3 lifecycle rule: expire `photos/` after 30 days
- [ ] Remove `tools/catwatch.py`; add `catwatch.env.example` and the IAM policy JSON to the repo

**Then: show the patterns**

- [ ] API Gateway + Lambda `GET /stats`, Query by `day` (not a Scan)
- [ ] Dashboard on S3 + CloudFront: heatmap dots over a room photo, plus a bar chart of zones

**Later**

- [ ] Move the AWS side into Terraform (bucket, table, Lambdas, roles, trigger)
- [ ] Pi hardening: `unattended-upgrades`, SSH keys, disable Tailscale key expiry
- [ ] Camera case with a tripod mount; maybe an IR light for night photos

See `PORTFOLIO.md` for the writeup, resume bullets and interview notes.

---

## Open questions

- v2 table: start fresh with `catwatch-detections`, or migrate the v1 rows?
- Where are the food bowls? In view from the shelf, or a second spot?
- Night photos: buy an IR light, or only track daytime?
- Keep the interval at 5 minutes, or adjust after week one's cost and photos?
- Keep photos 30 days, or move them to Glacier for a year of history?
