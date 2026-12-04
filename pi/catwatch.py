#!/usr/bin/env python3
"""catwatch: watch for motion, snap a photo, upload it to S3.

Works with a Raspberry Pi camera module (picamera2) or a USB webcam (OpenCV).
Settings live in catwatch.env next to this file.

Run once to test:   python3 catwatch.py --test
Run forever:        python3 catwatch.py        (or via the systemd service)
"""
import json
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent


# ---------- settings ----------
def load_env_file(path):
    """Read KEY=VALUE lines from catwatch.env. Real env vars win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file(HERE / "catwatch.env")

BUCKET = os.environ.get("CATWATCH_BUCKET", "CHANGE-ME")
PREFIX = os.environ.get("CATWATCH_PREFIX", "photos")
AWS_PROFILE = os.environ.get("CATWATCH_PROFILE", "catwatch") or None
CAMERA = os.environ.get("CATWATCH_CAMERA", "auto")          # auto | pi | usb
ROTATE = int(os.environ.get("CATWATCH_ROTATE", "0"))         # 0 or 180 (camera mounted upside down)
CHECK_EVERY = float(os.environ.get("CATWATCH_CHECK_EVERY", "1"))       # seconds between motion checks
PIXEL_DELTA = int(os.environ.get("CATWATCH_PIXEL_DELTA", "25"))        # how much a pixel must change (0-255)
MOTION_FRACTION = float(os.environ.get("CATWATCH_MOTION_FRACTION", "0.02"))  # share of pixels that must change
COOLDOWN = float(os.environ.get("CATWATCH_COOLDOWN", "30"))            # min seconds between motion photos
INTERVAL_MIN = float(os.environ.get("CATWATCH_INTERVAL_MIN", "5"))     # photo every N minutes no matter what (0 = off)
DEVICE_ID = os.environ.get("CATWATCH_DEVICE_ID", "catwatch-kitchen")
SPOOL = Path(os.environ.get("CATWATCH_SPOOL", str(HERE / "spool")))
MAX_SPOOL = int(os.environ.get("CATWATCH_MAX_SPOOL", "500"))           # keep at most this many unsent photos

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("catwatch")


# ---------- cameras ----------
class PiCamera:
    """Raspberry Pi camera module via picamera2."""

    def __init__(self):
        from libcamera import Transform
        from picamera2 import Picamera2

        self.cam = Picamera2()
        flip = 1 if ROTATE == 180 else 0  # 180 degrees = flip both ways
        config = self.cam.create_video_configuration(
            main={"size": (4608, 2592)},
            lores={"size": (320, 240)},
            transform=Transform(hflip=flip, vflip=flip),
        )
        self.cam.configure(config)
        self.cam.start()
        try:
            # Camera Module 3 has autofocus; keep it focusing on its own
            from libcamera import controls

            self.cam.set_controls({"AfMode": controls.AfModeEnum.Continuous})
        except Exception:
            pass  # older cameras have no autofocus, that's fine
        time.sleep(2)  # let exposure settle

    def small_gray(self):
        # lores stream is YUV420; the first 240 rows are the brightness (Y) channel
        frame = self.cam.capture_array("lores")
        return frame[:240, :320].astype(np.int16)

    def save_photo(self, path):
        self.cam.capture_file(str(path))

    def close(self):
        self.cam.stop()


class UsbCamera:
    """USB webcam via OpenCV."""

    def __init__(self, index=0):
        import cv2

        self.cv2 = cv2
        self.cap = cv2.VideoCapture(index)
        if not self.cap.isOpened():
            raise RuntimeError(f"no USB camera at /dev/video{index}")
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        time.sleep(2)

    def _read(self):
        ok, frame = self.cap.read()
        if not ok:
            raise RuntimeError("USB camera read failed")
        return frame

    def small_gray(self):
        gray = self.cv2.cvtColor(self._read(), self.cv2.COLOR_BGR2GRAY)
        return self.cv2.resize(gray, (320, 240)).astype(np.int16)

    def save_photo(self, path):
        for _ in range(3):  # throw away buffered frames so the photo is current
            self.cap.read()
        frame = self._read()
        if ROTATE == 180:
            frame = self.cv2.rotate(frame, self.cv2.ROTATE_180)
        self.cv2.imwrite(str(path), frame)

    def close(self):
        self.cap.release()


def open_camera():
    if CAMERA in ("auto", "pi"):
        try:
            cam = PiCamera()
            log.info("using Pi camera module")
            return cam
        except Exception as e:
            if CAMERA == "pi":
                raise
            log.info("no Pi camera (%s), trying USB", e)
    cam = UsbCamera()
    log.info("using USB webcam")
    return cam


# ---------- S3 ----------
def make_s3():
    import boto3

    return boto3.Session(profile_name=AWS_PROFILE).client("s3")


def check_bucket(s3):
    try:
        s3.head_bucket(Bucket=BUCKET)
        log.info("S3 bucket %s is reachable", BUCKET)
        return True
    except Exception as e:
        log.warning("can't reach bucket %s yet: %s", BUCKET, e)
        return False


def s3_key(photo):
    # 20261123-103300-motion.jpg -> photos/2026/11/23/20261123-103300-motion.jpg
    n = photo.name
    return f"{PREFIX}/{n[0:4]}/{n[4:6]}/{n[6:8]}/{n}"


def upload_pending(s3):
    """Upload everything in the spool. Returns False if an upload failed."""
    for photo in sorted(SPOOL.glob("*.jpg")):
        key = s3_key(photo)
        sidecar = photo.with_suffix(".json")
        meta = json.loads(sidecar.read_text()) if sidecar.exists() else {}
        try:
            s3.upload_file(
                str(photo), BUCKET, key,
                ExtraArgs={"ContentType": "image/jpeg", "Metadata": meta},
            )
        except Exception as e:
            log.warning("upload failed, will retry later: %s", e)
            return False
        photo.unlink()
        sidecar.unlink(missing_ok=True)
        log.info("uploaded s3://%s/%s %s", BUCKET, key, meta)
    return True


def trim_spool():
    photos = sorted(SPOOL.glob("*.jpg"))
    for old in photos[: max(0, len(photos) - MAX_SPOOL)]:
        old.unlink()
        old.with_suffix(".json").unlink(missing_ok=True)
        log.warning("spool full, dropped %s", old.name)


# ---------- main ----------
def snap(cam, reason, gray, motion_score, last_photo_gray):
    """Save a photo plus a .json sidecar with its metadata (uploaded as S3 object metadata)."""
    now = datetime.now().astimezone()
    name = now.strftime("%Y%m%d-%H%M%S") + f"-{reason}.jpg"
    path = SPOOL / name
    cam.save_photo(path)
    changed = (
        True if last_photo_gray is None
        else changed_fraction(last_photo_gray, gray) >= MOTION_FRACTION
    )
    meta = {  # S3 metadata values must be strings
        "device-id": DEVICE_ID,
        "captured-at": now.isoformat(timespec="seconds"),
        "trigger": reason,
        "motion-score": f"{motion_score:.4f}",
        "brightness": f"{float(np.mean(gray)) / 255:.3f}",
        "changed-since-last": "true" if changed else "false",
    }
    path.with_suffix(".json").write_text(json.dumps(meta))
    log.info("snapped %s (changed=%s, brightness=%s)", name, meta["changed-since-last"], meta["brightness"])
    trim_spool()
    return path


def changed_fraction(a, b):
    return float(np.mean(np.abs(a - b) > PIXEL_DELTA))


def run_test():
    """Take one photo, upload it, exit. Proves camera + AWS both work."""
    cam = open_camera()
    try:
        snap(cam, "test", cam.small_gray(), 0.0, None)
    finally:
        cam.close()
    s3 = make_s3()
    if not check_bucket(s3) or not upload_pending(s3):
        log.error("TEST FAILED: photo is saved in %s but didn't upload", SPOOL)
        return 1
    log.info("TEST PASSED: check the bucket in the S3 console")
    return 0


def run_forever():
    cam = open_camera()
    s3 = make_s3()
    check_bucket(s3)

    prev = cam.small_gray()
    snap(cam, "startup", prev, 0.0, None)
    last_photo_gray = prev
    last_interval_shot = time.monotonic()
    last_motion_shot = float("-inf")  # cooldown only starts after the first motion photo
    next_upload_try = 0.0

    try:
        while True:
            time.sleep(CHECK_EVERY)
            cur = cam.small_gray()
            frac = changed_fraction(prev, cur)
            prev = cur
            now = time.monotonic()

            reason = None
            if INTERVAL_MIN > 0 and now - last_interval_shot >= INTERVAL_MIN * 60:
                reason = "interval"
                last_interval_shot = now
            elif frac >= MOTION_FRACTION and now - last_motion_shot >= COOLDOWN:
                reason = "motion"
                last_motion_shot = now
                log.info("motion: %.1f%% of pixels changed", frac * 100)

            if reason:
                snap(cam, reason, cur, frac, last_photo_gray)
                last_photo_gray = cur
                next_upload_try = 0.0  # try right away

            if now >= next_upload_try and any(SPOOL.glob("*.jpg")):
                if not upload_pending(s3):
                    next_upload_try = now + 60  # wifi down? back off a minute
    finally:
        cam.close()


def main():
    if BUCKET == "CHANGE-ME":
        log.error("set CATWATCH_BUCKET in %s first", HERE / "catwatch.env")
        return 1
    SPOOL.mkdir(parents=True, exist_ok=True)
    if "--test" in sys.argv:
        return run_test()
    run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
