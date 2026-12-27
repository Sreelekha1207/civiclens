import io
import random

from PIL import Image, ImageDraw


def make_photo(seed=0, fmt="JPEG"):
    """A synthetic photo: a coarse grid of random brightness blocks. Different seeds look different."""
    rng = random.Random(seed)
    img = Image.new("RGB", (240, 160))
    d = ImageDraw.Draw(img)
    for gx in range(12):
        for gy in range(8):
            v = rng.randint(0, 255)
            d.rectangle([gx * 20, gy * 20, gx * 20 + 19, gy * 20 + 19], fill=(v, v // 2 + 40, 255 - v))
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def login(client, username, password):
    r = client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def register(client, username, password="secret123", email=None):
    body = {"username": username, "password": password}
    if email:
        body["email"] = email
    r = client.post("/api/register", json=body)
    assert r.status_code == 201, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def submit(client, headers, lat, lng, photo, **extra):
    data = {"lat": str(lat), "lng": str(lng), "category": "pothole", "severity": "4"}
    data.update(extra)
    data = {k: v for k, v in data.items() if v is not None}
    return client.post("/api/reports", headers=headers, data=data,
                       files={"photo": ("p.jpg", photo, "image/jpeg")})
