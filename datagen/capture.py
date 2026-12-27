"""模拟拍照：透视变形、旋转、光照不均、反光、阴影、模糊、噪点、JPEG 压缩。坐标框随图像一起变换。"""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

MAX_SIDE = 1800


def _transform_box(box, M, scale):
    x0, y0, x1, y1 = box
    pts = np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]]).reshape(-1, 1, 2)
    if M is not None:
        pts = cv2.perspectiveTransform(pts, M)
    pts = pts.reshape(-1, 2) * scale
    return [int(pts[:, 0].min()), int(pts[:, 1].min()), int(np.ceil(pts[:, 0].max())), int(np.ceil(pts[:, 1].max()))]


def apply(img: Image.Image, fields: dict, mode: str, seed: int):
    rng = np.random.default_rng(seed)
    arr = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)
    h, w = arr.shape[:2]
    M = None
    if mode == "clean":
        out = arr
        quality = 92
    else:
        hard = mode == "photo_hard"
        pad = int((0.1 if hard else 0.06) * max(w, h))
        W, H = w + 2 * pad, h + 2 * pad
        bg = tuple(int(v) for v in rng.choice([[60, 85, 120], [150, 150, 145], [40, 40, 45], [175, 190, 200],
                                                [90, 120, 150]]))
        src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
        ang = np.deg2rad(rng.uniform(-8, 8) if hard else rng.uniform(-3, 3))
        rot = np.array([[np.cos(ang), -np.sin(ang)], [np.sin(ang), np.cos(ang)]])
        center = np.array([W / 2, H / 2])
        jit = (0.06 if hard else 0.025) * min(w, h)
        dst = (src + pad - center) @ rot.T + center + rng.uniform(-jit, jit, (4, 2))
        M = cv2.getPerspectiveTransform(src, dst.astype(np.float32))
        out = cv2.warpPerspective(arr, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT,
                                  borderValue=bg).astype(np.float32)
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        a, b, c0 = rng.uniform(-0.25, 0.25), rng.uniform(-0.25, 0.25), rng.uniform(0.85, 1.02)
        light = c0 + a * (xx / W - 0.5) + b * (yy / H - 0.5)
        out *= light[..., None]
        if hard and rng.random() < 0.6:  # 反光
            gx, gy = rng.uniform(0.2, 0.8) * W, rng.uniform(0.2, 0.8) * H
            sx, sy = rng.uniform(0.08, 0.2) * W, rng.uniform(0.05, 0.15) * H
            glare = np.exp(-(((xx - gx) / sx) ** 2 + ((yy - gy) / sy) ** 2))
            out += glare[..., None] * rng.uniform(60, 140)
        if hard and rng.random() < 0.5:  # 阴影
            k = rng.uniform(-1, 1)
            edge = (xx / W) * np.cos(k) + (yy / H) * np.sin(k)
            t = rng.uniform(0.3, 0.7)
            shade = 1 - 0.35 / (1 + np.exp(-(edge - t) * 25))
            out *= shade[..., None]
        out = np.clip(out, 0, 255).astype(np.uint8)
        sigma = rng.uniform(0.8, 1.8) if hard else rng.uniform(0.0, 0.8)
        if sigma > 0.2:
            out = cv2.GaussianBlur(out, (0, 0), sigma)
        noise = rng.normal(0, 6 if hard else 3, out.shape)
        out = np.clip(out.astype(np.float32) + noise, 0, 255).astype(np.uint8)
        quality = int(rng.integers(62, 78) if hard else rng.integers(78, 88))
    scale = min(1.0, MAX_SIDE / max(out.shape[:2]))
    if scale < 1.0:
        out = cv2.resize(out, (int(out.shape[1] * scale), int(out.shape[0] * scale)), interpolation=cv2.INTER_AREA)
    oh, ow = out.shape[:2]
    new_fields = {}
    for k, v in fields.items():
        x0, y0, x1, y1 = _transform_box(v["bbox"], M, scale)
        new_fields[k] = {"value": v["value"],
                         "bbox": [max(0, x0), max(0, y0), min(ow, x1), min(oh, y1)]}
    ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    return buf.tobytes(), new_fields, (ow, oh)
