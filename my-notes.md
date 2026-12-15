# catwatch cheatsheet

## AWS login (PowerShell, every new session)
aws sso login --profile sandbox
$env:AWS_PROFILE="sandbox"
aws sts get-caller-identity          # should show the sandbox account

## Reports (run from the tools folder)
cd tools
python cat_report.py --since 2026-11-25T19:00                            # everything since the camera settled
python cat_report.py --since 2026-11-25T19:00 --until 2026-12-04T15:51   # BEFORE high-res
python cat_report.py --since 2026-12-04T15:51                            # AFTER high-res
python spot_check.py --since 2026-12-04T15:51 --n 10                     # check not_seen photos -> spot-check.jpg
python camera_check.py                                                   # did the camera move?

## Rebuild + publish the website
python make_report.py --room-style illustrated --since 2026-11-25T19:00 --out index.html
aws s3 cp index.html s3://SITE-BUCKET-NAME/index.html
aws cloudfront create-invalidation --distribution-id DIST-ID --paths "/*"

## Pi (after ssh in over Tailscale)
sudo systemctl status catwatch       # is it running?
journalctl -u catwatch -n 20         # last 20 log lines
journalctl -u catwatch -f            # live log (Ctrl+C to stop)
sudo systemctl restart catwatch      # after changing catwatch.py
sudo systemctl stop catwatch         # before a test photo
python3 ~/catwatch/catwatch.py --test
sudo systemctl start catwatch        # turn it back on after a test

## Git (from the top catwatch folder)
git status
git add .
git commit -m "what I changed"
git push

## Reminders
- Windows = python, Pi = python3
- Pi commands only work after ssh; PC commands only work in PowerShell
- Room photos never go on GitHub or the public site (illustrated only)
