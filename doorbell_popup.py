#!/usr/bin/env python3
import os
import re
import signal
import sys
import threading
import time
import urllib.request
from ctypes import POINTER, c_char_p, c_int, c_long, c_void_p, cast, cdll, sizeof

sys.path.insert(0, "/opt/doorbell/src")
from sdk.hcnetsdk import (
    COMM_ALARM_ACS,
    COMM_ALARM_V30,
    COMM_ALARM_VIDEO_INTERCOM,
    COMM_ISAPI_ALARM,
    COMM_UPLOAD_VIDEO_INTERCOM_EVENT,
    DWORD,
    LONG,
    NET_DVR_DEVICEINFO_V30,
    NET_DVR_SETUPALARM_PARAM_V50,
    NET_DVR_VIDEO_INTERCOM_ALARM,
    WORD,
    VideoInterComAlarmType,
    fMessageCallBack,
)

DOORBELL_IP = os.environ.get("DOORBELL_IP", "172.17.0.99")
DOORBELL_PORT = int(os.environ.get("DOORBELL_PORT", "8000"))
DOORBELL_USER = os.environ.get("DOORBELL_USER", "admin")
DOORBELL_PASS = os.environ.get("DOORBELL_PASS", "")

DECODER_URL = os.environ.get("DECODER_URL", "http://172.17.0.69")
DECODER_USER = os.environ.get("DECODER_USER", "admin")
DECODER_PASS = os.environ.get("DECODER_PASS", "")
CAMERA_CHANNEL_ID = int(os.environ.get("CAMERA_CHANNEL_ID", "1"))
POPUP_DURATION_SEC = float(os.environ.get("POPUP_DURATION_SEC", "30"))
DEBOUNCE_SEC = float(os.environ.get("DEBOUNCE_SEC", "3"))

POPUP_XML = f"""<WallWindow version="2.0" xmlns="http://www.isapi.org/ver20/XMLSchema">
  <wndOperateMode>uniformCoordinate</wndOperateMode>
  <Rect>
    <Coordinate><x>0</x><y>0</y></Coordinate>
    <width>1920</width>
    <height>1920</height>
  </Rect>
  <windowMode>1</windowMode>
  <wndShowMode>subWndMode</wndShowMode>
  <SubWindowList>
    <SubWindow>
      <id>1</id>
      <SubWindowParam>
        <signalMode>stream id</signalMode>
        <streamingChannelID>{CAMERA_CHANNEL_ID}</streamingChannelID>
      </SubWindowParam>
    </SubWindow>
  </SubWindowList>
</WallWindow>"""


def log(msg: str) -> None:
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


class DecoderClient:
    def __init__(self, base_url: str, username: str, password: str) -> None:
        self.base_url = base_url.rstrip("/")
        mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        mgr.add_password(None, self.base_url, username, password)
        self.opener = urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(mgr))
        self.lock = threading.Lock()
        self.active_win_id = None
        self.close_timer = None
        self.last_trigger = 0.0

    def _request(self, method: str, path: str, body: str | None = None) -> str:
        data = body.encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/xml"} if body is not None else {}
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        with self.opener.open(req, timeout=5) as resp:
            return resp.read().decode("utf-8", errors="replace")

    def trigger_popup(self) -> None:
        now = time.monotonic()
        with self.lock:
            if now - self.last_trigger < DEBOUNCE_SEC and self.active_win_id is not None:
                log("Ring debounced; popup already active")
                return
            self.last_trigger = now

            if self.active_win_id is not None:
                log(f"Extending active popup window {self.active_win_id} for {POPUP_DURATION_SEC:.0f}s")
                self._schedule_close_locked()
                return

            try:
                resp = self._request("POST", "/ISAPI/DisplayDev/VideoWall/1/windows", POPUP_XML)
                m = re.search(r"<ID>(\d+)</ID>", resp)
                if not m:
                    log(f"Failed to parse popup window ID from decoder response: {resp}")
                    return
                self.active_win_id = m.group(1)
                log(f"Opened full-screen CAMERA {CAMERA_CHANNEL_ID} popup (win_id={self.active_win_id})")
                self._schedule_close_locked()
            except Exception as exc:
                log(f"Error opening decoder popup: {exc}")

    def _schedule_close_locked(self) -> None:
        if self.close_timer is not None:
            self.close_timer.cancel()
        self.close_timer = threading.Timer(POPUP_DURATION_SEC, self.close_popup)
        self.close_timer.daemon = True
        self.close_timer.start()

    def close_popup(self) -> None:
        with self.lock:
            win_id = self.active_win_id
            self.active_win_id = None
            if self.close_timer is not None:
                self.close_timer.cancel()
                self.close_timer = None
        if win_id is None:
            return
        try:
            self._request("DELETE", f"/ISAPI/DisplayDev/VideoWall/1/windows/{win_id}")
            log(f"Closed full-screen popup (win_id={win_id})")
        except Exception as exc:
            log(f"Error closing decoder popup win_id={win_id}: {exc}")


def main() -> int:
    if not DOORBELL_PASS or not DECODER_PASS:
        log("DOORBELL_PASS and DECODER_PASS environment variables must be set")
        return 1

    stop_event = threading.Event()
    decoder = DecoderClient(DECODER_URL, DECODER_USER, DECODER_PASS)

    def handle_sig(signum, frame):
        log(f"Received signal {signum}, shutting down...")
        stop_event.set()

    def handle_test_ring(signum, frame):
        log("Received SIGUSR1: simulating doorbell ring")
        threading.Thread(target=decoder.trigger_popup, daemon=True).start()

    signal.signal(signal.SIGTERM, handle_sig)
    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGUSR1, handle_test_ring)

    lib = cdll.LoadLibrary("/opt/doorbell/lib-amd64/libhcnetsdk.so")
    lib.NET_DVR_Login_V30.argtypes = [c_char_p, WORD, c_char_p, c_char_p, POINTER(NET_DVR_DEVICEINFO_V30)]
    lib.NET_DVR_Logout_V30.argtypes = [c_int]
    lib.NET_DVR_GetErrorMsg.argtypes = [POINTER(c_long)]
    lib.NET_DVR_GetErrorMsg.restype = c_char_p
    lib.NET_DVR_SetDVRMessageCallBack_V50.argtypes = [c_int, fMessageCallBack, c_void_p]
    lib.NET_DVR_SetupAlarmChan_V50.argtypes = [LONG, NET_DVR_SETUPALARM_PARAM_V50, c_char_p, DWORD]

    if not lib.NET_DVR_Init():
        log("NET_DVR_Init failed")
        return 1
    lib.NET_DVR_SetValidIP(0, True)
    lib.NET_DVR_SetReconnect(5000, True)

    @fMessageCallBack
    def on_message(command, alarmer_p, alarm_info_p, buf_len, user_p):
        try:
            if command == COMM_ALARM_VIDEO_INTERCOM:
                info = cast(alarm_info_p, POINTER(NET_DVR_VIDEO_INTERCOM_ALARM)).contents
                alarm_type = info.byAlarmType
                try:
                    name = VideoInterComAlarmType(alarm_type).name
                except ValueError:
                    name = f"UNKNOWN({alarm_type})"
                log(f"VideoIntercomAlarm: type={name} ({alarm_type})")
                if alarm_type == VideoInterComAlarmType.DOORBELL_RINGING:
                    threading.Thread(target=decoder.trigger_popup, daemon=True).start()
            elif command in (COMM_UPLOAD_VIDEO_INTERCOM_EVENT, COMM_ALARM_V30, COMM_ISAPI_ALARM, COMM_ALARM_ACS):
                log(f"Other SDK event received: command=0x{command:x} len={buf_len}")
            else:
                log(f"Unhandled SDK command=0x{command:x} len={buf_len}")
        except Exception as exc:
            log(f"Callback exception: {exc}")
        return True

    if not lib.NET_DVR_SetDVRMessageCallBack_V50(0, on_message, None):
        log(f"NET_DVR_SetDVRMessageCallBack_V50 failed err={lib.NET_DVR_GetLastError()}")
        lib.NET_DVR_Cleanup()
        return 1

    user_id = -1
    alarm_handle = -1

    while not stop_event.is_set():
        if user_id < 0:
            dev = NET_DVR_DEVICEINFO_V30()
            user_id = lib.NET_DVR_Login_V30(
                DOORBELL_IP.encode("utf-8"),
                DOORBELL_PORT,
                DOORBELL_USER.encode("utf-8"),
                DOORBELL_PASS.encode("utf-8"),
                dev,
            )
            if user_id < 0:
                log(f"Login to {DOORBELL_IP}:{DOORBELL_PORT} failed err={lib.NET_DVR_GetLastError()}; retrying in 10s")
                stop_event.wait(10)
                continue
            log(f"Logged into doorbell {DOORBELL_IP}:{DOORBELL_PORT} (user_id={user_id}, devType={dev.wDevType})")

        if alarm_handle < 0:
            param = NET_DVR_SETUPALARM_PARAM_V50()
            param.dwSize = sizeof(NET_DVR_SETUPALARM_PARAM_V50)
            param.byLevel = 1
            param.byAlarmInfoType = 1
            param.byFaceAlarmDetection = 1
            param.byDeployType = 1
            param.bySupport = param.bySupport & ~0x02
            alarm_handle = lib.NET_DVR_SetupAlarmChan_V50(user_id, param, None, 0)
            if alarm_handle < 0:
                log(f"SetupAlarmChan_V50 failed err={lib.NET_DVR_GetLastError()}; re-logging in 10s")
                lib.NET_DVR_Logout_V30(user_id)
                user_id = -1
                stop_event.wait(10)
                continue
            log(f"Armed doorbell alarm listener (alarm_handle={alarm_handle}); waiting for rings...")

        stop_event.wait(5)

    decoder.close_popup()
    if alarm_handle >= 0:
        lib.NET_DVR_CloseAlarmChan_V30(alarm_handle)
    if user_id >= 0:
        lib.NET_DVR_Logout_V30(user_id)
    lib.NET_DVR_Cleanup()
    log("Stopped cleanly")
    return 0


if __name__ == "__main__":
    sys.exit(main())
