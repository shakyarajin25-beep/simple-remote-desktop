"""
controller.py — runs on YOUR laptop (the "viewer/controller").

Connects to host.py running on the target machine, displays its screen in a
window, and forwards your mouse clicks/movement and keyboard input to it.

Run:
    python controller.py --ip 192.168.1.42 --port 5000 --password mysecret

Controls:
    - Move/click/scroll in the window        -> forwarded to remote mouse
    - Type while the window has focus         -> forwarded to remote keyboard
    - Press ESC                               -> disconnect
"""

import argparse
import hashlib
import io
import socket
import struct
import pickle
import threading
import queue

import cv2
import numpy as np
from PIL import Image
from pynput import keyboard as pynput_keyboard


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def send_msg(sock, msg_type: bytes, payload: bytes):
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


# Maps pynput Key objects to pyautogui key name strings for common keys.
SPECIAL_KEY_MAP = {
    pynput_keyboard.Key.space: "space",
    pynput_keyboard.Key.enter: "enter",
    pynput_keyboard.Key.backspace: "backspace",
    pynput_keyboard.Key.tab: "tab",
    pynput_keyboard.Key.esc: "esc",
    pynput_keyboard.Key.shift: "shift",
    pynput_keyboard.Key.ctrl_l: "ctrl",
    pynput_keyboard.Key.ctrl_r: "ctrl",
    pynput_keyboard.Key.alt_l: "alt",
    pynput_keyboard.Key.alt_r: "alt",
    pynput_keyboard.Key.up: "up",
    pynput_keyboard.Key.down: "down",
    pynput_keyboard.Key.left: "left",
    pynput_keyboard.Key.right: "right",
    pynput_keyboard.Key.delete: "delete",
    pynput_keyboard.Key.home: "home",
    pynput_keyboard.Key.end: "end",
}


class RemoteDesktopClient:
    def __init__(self, ip, port, password):
        self.ip = ip
        self.port = port
        self.password = password
        self.sock = None
        self.remote_size = (1920, 1080)
        self.window_name = "Remote Desktop (ESC to quit)"
        self.send_queue = queue.Queue()
        self.running = True
        self.last_frame_size = (800, 600)  # displayed window size, for scaling clicks

    def connect(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.connect((self.ip, self.port))

        pw_hash = hashlib.sha256(self.password.encode()).digest()
        send_msg(self.sock, b"A", pw_hash)
        msg_type, payload = recv_msg(self.sock)
        if msg_type != b"K":
            raise ConnectionRefusedError("Authentication failed (wrong password?)")

        msg_type, payload = recv_msg(self.sock)
        if msg_type == b"S":
            info = pickle.loads(payload)
            self.remote_size = (info["width"], info["height"])
        print(f"[+] Connected. Remote resolution: {self.remote_size}")

    def sender_loop(self):
        while self.running:
            try:
                event = self.send_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                send_msg(self.sock, b"C", pickle.dumps(event))
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.running = False
                break

    def mouse_callback(self, event, x, y, flags, param):
        disp_w, disp_h = self.last_frame_size
        rw, rh = self.remote_size
        rx = int(x * rw / disp_w)
        ry = int(y * rh / disp_h)

        if event == cv2.EVENT_MOUSEMOVE:
            self.send_queue.put({"kind": "move", "x": rx, "y": ry})
        elif event == cv2.EVENT_LBUTTONDOWN:
            self.send_queue.put({"kind": "click", "x": rx, "y": ry, "button": "left"})
        elif event == cv2.EVENT_RBUTTONDOWN:
            self.send_queue.put({"kind": "click", "x": rx, "y": ry, "button": "right"})
        elif event == cv2.EVENT_LBUTTONDBLCLK:
            self.send_queue.put({"kind": "double_click", "x": rx, "y": ry})
        elif event == cv2.EVENT_MOUSEWHEEL:
            amount = 1 if flags > 0 else -1
            self.send_queue.put({"kind": "scroll", "amount": amount * 50, "x": rx, "y": ry})

    def on_key_press(self, key):
        try:
            if hasattr(key, "char") and key.char is not None:
                self.send_queue.put({"kind": "type", "text": key.char})
                return
        except Exception:
            pass
        name = SPECIAL_KEY_MAP.get(key)
        if name:
            self.send_queue.put({"kind": "key_down", "key": name})

    def on_key_release(self, key):
        name = SPECIAL_KEY_MAP.get(key)
        if name:
            self.send_queue.put({"kind": "key_up", "key": name})

    def run(self):
        self.connect()

        threading.Thread(target=self.sender_loop, daemon=True).start()
        key_listener = pynput_keyboard.Listener(
            on_press=self.on_key_press, on_release=self.on_key_release
        )
        key_listener.start()

        cv2.namedWindow(self.window_name)
        cv2.setMouseCallback(self.window_name, self.mouse_callback)

        try:
            while self.running:
                msg_type, payload = recv_msg(self.sock)
                if msg_type is None:
                    print("[-] Disconnected from host.")
                    break
                if msg_type == b"F":
                    img = Image.open(io.BytesIO(payload)).convert("RGB")
                    frame = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
                    self.last_frame_size = (frame.shape[1], frame.shape[0])
                    cv2.imshow(self.window_name, frame)

                if cv2.waitKey(1) & 0xFF == 27:  # ESC
                    print("[i] ESC pressed, disconnecting.")
                    break
        finally:
            self.running = False
            key_listener.stop()
            cv2.destroyAllWindows()
            if self.sock:
                self.sock.close()


def main():
    parser = argparse.ArgumentParser(description="Remote desktop controller (client)")
    parser.add_argument("--ip", required=True, help="IP address of the host machine")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--password", required=True)
    args = parser.parse_args()

    client = RemoteDesktopClient(args.ip, args.port, args.password)
    client.run()


if __name__ == "__main__":
    main()
