# Hikvision Doorbell Full-Screen Popup

Lightweight Python daemon for a Debian/Proxmox LXC container that listens for doorbell ring events from a **Hikvision DS-KD8003-IME2(B)** via the Hikvision `HCNetSDK` (port `8000`) and automatically pops a full-screen **`CAMERA 1`** `WallWindow` (`0,0`, `1920x1920`) over the camera grid on a **Hikvision DS-6904UDI(B)** video wall decoder via ISAPI, then auto-closes it after 30 seconds.

## Why SDK Port 8000?
On the `DS-KD8003-IME2(B)` outdoor station, HTTP/HTTPS ISAPI endpoints are disabled in firmware (`invalidOperation`), so ring events (`COMM_ALARM_VIDEO_INTERCOM` / `VideoInterComAlarmType.DOORBELL_RINGING`) must be received over Hikvision's binary SDK port `8000` (`libhcnetsdk.so`).

## Setup (Debian / Proxmox LXC)

1. Install prerequisites and download the Linux `amd64` Hikvision SDK libraries + ctypes wrapper from [`pergolafabio/Hikvision-Addons`](https://github.com/pergolafabio/Hikvision-Addons):
   ```bash
   apt-get update && apt-get install -y curl ca-certificates python3 tar
   mkdir -p /opt/doorbell
   curl -fsSL https://github.com/pergolafabio/Hikvision-Addons/archive/refs/heads/main.tar.gz \
     | tar -xz --strip-components=2 -C /opt/doorbell Hikvision-Addons-main/hikvision-doorbell
   ```

2. Copy `doorbell_popup.py` to `/opt/doorbell/doorbell_popup.py` and `doorbell-popup.service` to `/etc/systemd/system/doorbell-popup.service`.

3. Create `/etc/doorbell-popup.env` from `doorbell-popup.env.example` with your credentials:
   ```bash
   cp doorbell-popup.env.example /etc/doorbell-popup.env
   chmod 600 /etc/doorbell-popup.env
   ```

4. Enable and start the service:
   ```bash
   systemctl daemon-reload
   systemctl enable --now doorbell-popup.service
   ```

## Testing Without Pressing the Doorbell

Send `SIGUSR1` to simulate a doorbell ring and trigger the full-screen popup + 30s auto-close:
```bash
systemctl kill -s USR1 doorbell-popup.service
```

Watch live events and popup logs:
```bash
journalctl -u doorbell-popup.service -f
```
