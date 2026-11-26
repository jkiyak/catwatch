# catwatch setup

Put all 5 files in a folder called `catwatch` in your Downloads before you start.

---

## 1. Flash the SD card (on your PC)

1. Open **Raspberry Pi Imager**.
2. OS: **Raspberry Pi OS Lite (64-bit)**. If it's an original Pi Zero or Pi 1, pick the 32-bit Lite.
3. Click **Edit settings** (the gear / "OS customisation") and set:
   - Hostname: `catwatch`
   - Username + password: pick anything, but remember the username
   - Wi-Fi: your new network name + password, country `US`
   - Locale: timezone `America/New_York`
   - Services tab: **Enable SSH** (password auth)
4. Write it, put the card in the Pi, power it on, and **wait about 2 minutes**.

## 2. Log in (PowerShell)

```powershell
ssh YOURUSER@catwatch.local
```
Type `yes` the first time. If `catwatch.local` doesn't resolve, find the Pi's IP in your router's app and use that instead.

## 3. Install stuff (on the Pi)

```bash
sudo apt update && sudo apt full-upgrade -y
sudo apt install -y --no-install-recommends python3-picamera2 python3-boto3 python3-numpy python3-opencv awscli
```

Check the camera:
- Pi camera module: `rpicam-hello --list-cameras` should list a camera
- USB webcam: `ls /dev/video*` should show `/dev/video0`

## 4. AWS: rotate the old key + check the policy (AWS console)

1. **S3**: find your old cat bucket and write down its name. (Or make a new one, keeping Block Public Access ON.)
2. **IAM → Users → catwatch-pi → Permissions**: open the custom policy and make it match `iam-policy.json`, with your bucket name swapped in.
3. **Security credentials → Create access key → CLI**. Keep that tab open.
4. Deactivate the old April key (don't delete it yet).

Back on the Pi:
```bash
aws configure --profile catwatch
```
Paste the new key ID and secret, region `us-east-1` (or wherever the bucket lives), output `json`.

## 5. Copy the code over (PowerShell on your PC, NOT the Pi)

```powershell
scp -r $HOME\Downloads\catwatch YOURUSER@catwatch.local:~/
```

## 6. Set the bucket name (on the Pi)

```bash
nano ~/catwatch/catwatch.env
```
Change `CHANGE-ME` to your bucket name. Save with `Ctrl+O`, `Enter`, `Ctrl+X`.

## 7. Test it

```bash
python3 ~/catwatch/catwatch.py --test
```
You want to see **TEST PASSED**. Then check the bucket in S3: there should be a photo under `photos/YYYY/MM/DD/`.

## 8. Make it run forever (survives reboots)

```bash
sed "s/PI_USER/$USER/g" ~/catwatch/catwatch.service | sudo tee /etc/systemd/system/catwatch.service
sudo systemctl daemon-reload
sudo systemctl enable --now catwatch
```

Watch it live (`Ctrl+C` to stop watching; the service keeps running):
```bash
journalctl -u catwatch -f
```

---

## If something breaks

| You see | Fix |
|---|---|
| `AccessDenied` | The policy's bucket name doesn't match, or the key in `aws configure` is the old/deactivated one |
| `could not find profile` | Run `aws configure --profile catwatch` as your normal user, not with `sudo` |
| `no USB camera at /dev/video0` and no Pi camera | Reseat the ribbon cable (blue side faces the right way), then reboot |
| Way too many photos | Raise `CATWATCH_MOTION_FRACTION` in `catwatch.env` (try `0.05`), then `sudo systemctl restart catwatch` |
| Misses the cat | Lower it (try `0.01`) |
| Photos stuck in `~/catwatch/spool` | Wi-Fi or AWS problem. They upload by themselves once it's fixed |
