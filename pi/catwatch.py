import boto3
import subprocess
from datetime import datetime
import os

BUCKET_NAME = "catwatch-images"
REGION = "us-east-1"
IMAGE_DIR = "/home/pi/catwatch"
os.makedirs(IMAGE_DIR, exist_ok=True)

def capture_image():
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    filename = f"catwatch_{timestamp}.jpg"
    filepath = os.path.join(IMAGE_DIR, filename)
    subprocess.run([
        "rpicam-still", "-o", filepath,
        "--width", "1920", "--height", "1080",
        "--nopreview", "-t", "1000"
    ], check=True)
    return filepath, filename

def upload_to_s3(filepath, filename):
    s3 = boto3.client("s3", region_name=REGION)
    s3.upload_file(filepath, BUCKET_NAME, f"images/{filename}")
    print(f"Uploaded {filename} to s3://{BUCKET_NAME}/images/{filename}")

def cleanup(filepath):
    os.remove(filepath)

if __name__ == "__main__":
    try:
        filepath, filename = capture_image()
        upload_to_s3(filepath, filename)
        cleanup(filepath)
    except Exception as e:
        print(f"Error: {e}")
