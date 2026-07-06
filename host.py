"""
host.py — runs on the machine you want to CONTROL REMOTELY (the "server").

It does two things over one TCP connection:
  1. Continuously captures the screen, JPEG-compresses it, and streams frames
     to the controller.
  2. Listens for mouse/keyboard command objects from the controller and
     replays them locally with pyautogui.

Run this on the target laptop:
    python host.py --port 5000 --password mysecret

SECURITY NOTE: This gives whoever connects full mouse/keyboard control of
this machine. Only run it on networks/people you trust, and always set
--password. For real internet use, put it behind a VPN (e.g. Tailscale/
WireGuard) rather than exposing the port publicly.
"""

import argparse
import hashlib
import io
import socket
import struct
import threading
import pickle
import time

import pyautogui
from PIL import ImageGrab

pyautogui.FAILSAFE = False  # don't abort on cursor hitting screen corner


def recv_exact(sock, n):
    """Read exactly n bytes from the socket, or return None on disconnect."""
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def send_msg(sock, msg_type: bytes, payload: bytes):
    """Frame format: 1 byte type + 4 byte length (big-endian) + payload."""
    header = msg_type + struct.pack(">I", len(payload))
    sock.sendall(header + payload)


def recv_msg(sock):
    header = recv_exact(sock, 5)
    if header is None:
        return None, None
    msg_type = header[0:1]
    length = struct.unpack(">I", header[1:5])[0]
    payload = recv_exact(sock, length) if length else b""
    return msg_type, payload


def authenticate(conn, password: str) -> bool:
    """Simple challenge: client sends sha256(password), we compare."""
    expected = hashlib.sha256(password.encode()).digest()
    msg_type, payload = recv_msg(conn)
    if msg_type != b"A" or payload != expected:
        send_msg(conn, b"F", b"auth failed")
        return False
    send_msg(conn, b"K", b"ok")
    return True


def screen_stream_loop(conn, stop_event, quality=50, max_fps=15):
    """Continuously grab the screen and send JPEG frames to the client."""
    frame_interval = 1.0 / max_fps
    while not stop_event.is_set():
        start = time.time()
        try:
            img = ImageGrab.grab()
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=quality)
            data = buf.getvalue()
            send_msg(conn, b"F", data)  # 'F' = frame
        except (BrokenPipeError, ConnectionResetError, OSError):
            stop_event.set()
            break
        elapsed = time.time() - start
        if elapsed < frame_interval:
            time.sleep(frame_interval - elapsed)


def input_listener_loop(conn, stop_event):
    """Receive control events ('C') from the client and replay them locally."""
    while not stop_event.is_set():
        msg_type, payload = recv_msg(conn)
        if msg_type is None:
            stop_event.set()
            break
        if msg_type == b"C":
            try:
                event = pickle.loads(payload)
                handle_control_event(event)
            except Exception as e:
                print("Failed to handle control event:", e)


def handle_control_event(event: dict):
    kind = event.get("kind")
    if kind == "move":
        pyautogui.moveTo(event["x"], event["y"])
    elif kind == "click":
        pyautogui.click(event["x"], event["y"], button=event.get("button", "left"))
    elif kind == "double_click":
        pyautogui.doubleClick(event["x"], event["y"])
    elif kind == "scroll":
        pyautogui.scroll(event["amount"], x=event["x"], y=event["y"])
    elif kind == "key_down":
        pyautogui.keyDown(event["key"])
    elif kind == "key_up":
        pyautogui.keyUp(event["key"])
    elif kind == "type":
        pyautogui.typewrite(event["text"], interval=0.01)
    elif kind == "hotkey":
        pyautogui.hotkey(*event["keys"])


def handle_client(conn, addr, password):
    print(f"[+] Connection from {addr}")
    if not authenticate(conn, password):
        print(f"[-] Auth failed from {addr}")
        conn.close()
        return

    print(f"[+] Authenticated {addr}. Starting session.")
    stop_event = threading.Event()

    screen_w, screen_h = pyautogui.size()
    send_msg(conn, b"S", pickle.dumps({"width": screen_w, "height": screen_h}))

    t1 = threading.Thread(target=screen_stream_loop, args=(conn, stop_event), daemon=True)
    t2 = threading.Thread(target=input_listener_loop, args=(conn, stop_event), daemon=True)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    conn.close()
    print(f"[-] Session with {addr} ended")


def main():
    parser = argparse.ArgumentParser(description="Remote desktop host (server)")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address")
    parser.add_argument("--port", type=int, default=5000, help="Port to listen on")
    parser.add_argument("--password", required=True, help="Shared password clients must supply")
    args = parser.parse_args()

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((args.host, args.port))
    server.listen(1)
    print(f"[i] Listening on {args.host}:{args.port} (single session at a time)")

    try:
        while True:
            conn, addr = server.accept()
            handle_client(conn, addr, args.password)  # one session at a time
    except KeyboardInterrupt:
        print("\n[i] Shutting down.")
    finally:
        server.close()


if __name__ == "__main__":
    main()
