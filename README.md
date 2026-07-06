# Simple Remote Desktop (AnyDesk-style, local Python)

A minimal two-file remote-control tool:

- `host.py` — run on the machine you want to control *remotely*. Streams its
  screen and executes mouse/keyboard commands it receives.
- `controller.py` — run on the machine you're sitting at. Shows the remote
  screen in a window and forwards your mouse/keyboard to the host.

## 1. Install dependencies (on BOTH machines)

```bash
pip install -r requirements.txt
```

On Linux you may also need:
```bash
sudo apt install python3-tk python3-dev scrot   # for pyautogui screen/input support
```
On macOS, grant Terminal/Python **Accessibility** and **Screen Recording**
permissions in System Settings > Privacy & Security (required for
pyautogui/pynput to control the mouse/keyboard and for screen capture).

## 2. Run the host (target laptop — the one being controlled)

```bash
python host.py --port 5000 --password choose_a_strong_password
```

This binds to `0.0.0.0:5000` so it accepts a connection from any device that
can reach it — that's why the password matters.

## 3. Run the controller (your laptop)

Same Wi-Fi/LAN:
```bash
python controller.py --ip 192.168.1.42 --port 5000 --password choose_a_strong_password
```
(Find the host's LAN IP with `ipconfig` on Windows or `ip addr` / `ifconfig`
on Linux/macOS.)

A window opens showing the remote screen. Move/click inside it to control the
remote mouse; type while it's focused to send keystrokes. Press **ESC** to
disconnect.

## Controlling over the internet (not just same Wi-Fi)

Two practical options, easiest first:

1. **Zero-config VPN (recommended):** install [Tailscale](https://tailscale.com)
   or WireGuard on both machines. They get private IPs (e.g. `100.x.x.x`) that
   work from anywhere without opening router ports. Use that IP with
   `--ip`.
2. **Port forwarding:** forward TCP port 5000 on the host's router to the
   host machine, then connect using the host's public IP. Only do this if you
   understand the exposure — anyone who finds the open port can attempt to
   connect (mitigated by the password, but it's a much bigger attack surface
   than a VPN).

## How it works

- One TCP socket, custom framing: `[1-byte type][4-byte length][payload]`.
- Frame type `A` = auth (SHA-256 of password), `K`/`F` = auth-ok, `F` = JPEG
  screen frame, `C` = pickled control-event dict, `S` = screen size on
  connect.
- Host captures the screen with `PIL.ImageGrab`, JPEG-compresses it, and
  streams at up to 15 fps.
- Controller decodes frames with OpenCV/Pillow and displays them; mouse
  clicks are scaled from window coordinates to the host's real resolution
  and sent as pickled dicts; keyboard uses `pynput` to capture your keys and
  replays them on the host with `pyautogui`.

## Limitations / things to harden before relying on this daily

- **One session at a time**, no reconnect/resume logic.
- **No TLS** — traffic (including the password hash and every keystroke) is
  unencrypted on the wire. Fine over a VPN tunnel (Tailscale/WireGuard
  already encrypt), risky over raw internet/public Wi-Fi. For real TLS,
  wrap the sockets with Python's `ssl` module and a self-signed cert, or
  just tunnel everything over Tailscale/WireGuard instead of doing this
  yourself.
- **No clipboard sync, file transfer, or audio** — screen + mouse + keyboard
  only.
- **Password is a shared secret**, not per-user auth — anyone with it can
  connect.
- Frame rate/quality are tuned for LAN; over slower links, lower `quality`
  and `max_fps` in `host.py`'s `screen_stream_loop`.

This is meant as a solid, readable starting point (and a fun project to
extend) — not a drop-in replacement for a hardened commercial tool if you
need enterprise security guarantees.
