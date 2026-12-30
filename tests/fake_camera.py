"""
fake_camera.py: behaves like an ESP32 camera running ESPHome's camera web server.

  port     live MJPEG at one picture per second, for ONE viewer at a time
           (a second viewer waits, exactly like the real board)
  port+1   one still per request

Same header, boundary and order of bytes as ESPHome's camera_web_server.cpp.
Send the letter "x" to port+2 to switch the stills on or off (off = HTTP 500).

Run:  python tests/fake_camera.py 8080 [pictures per second]
"""
import io
import socket
import sys
import threading
import time

from PIL import Image, ImageDraw

BOUND = "123456789000000000000987654321"
START = time.time()
OFF = {"stills": False}


def picture() -> bytes:
    """2048x1536 like the real one, with a moving block so a video visibly moves."""
    img = Image.effect_noise((512, 384), 30).convert("RGB").resize((2048, 1536))
    d = ImageDraw.Draw(img)
    x = int((time.time() - START) * 150) % 1800
    d.rectangle([x, 600, x + 240, 900], fill=(200, 40, 40))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=80)
    return out.getvalue()


def serve(port, handler):
    s = socket.create_server(("0.0.0.0", port), backlog=2)
    while True:
        c, _ = s.accept()
        try:
            c.settimeout(5)
            c.recv(2048)
            handler(c)                     # one at a time: nobody else is served until this ends
        except OSError:
            pass
        finally:
            c.close()


def stream(fps):
    def run(c):
        c.sendall((f"HTTP/1.0 200 OK\r\nConnection: close\r\nContent-Type: multipart/x-mixed-replace;"
                   f"boundary={BOUND}\r\n\r\n--{BOUND}\r\n").encode())
        while True:
            pic = picture()
            c.sendall(f"Content-Type: image/jpeg\r\nContent-Length: {len(pic)}\r\n\r\n".encode())
            c.sendall(pic)
            c.sendall(f"\r\n--{BOUND}\r\n".encode())
            time.sleep(1 / fps)
    return run


def still(c):
    if OFF["stills"]:
        c.sendall(b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        return
    pic = picture()
    c.sendall(f"HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: {len(pic)}\r\n\r\n".encode() + pic)


def toggle(c):
    OFF["stills"] = not OFF["stills"]
    c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    fps = float(sys.argv[2]) if len(sys.argv) > 2 else 1
    for off, h in ((1, still), (2, toggle)):
        threading.Thread(target=serve, args=(port + off, h), daemon=True).start()
    serve(port, stream(fps))
