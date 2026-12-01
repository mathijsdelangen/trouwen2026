"""Eigen gezichtsherkenning: SCRFD (detectie) + ArcFace (herkenning) via
onnxruntime, zonder InsightFace-pakket. Resultaten staan in .local/faces.json
(metadata) en .local/embeddings.npy (genormaliseerde 512-d vectoren)."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

DET_SIZE = 1024          # detectieresolutie (lange zijde); hoger = kleinere gezichten
# Tweede pas voor grote close-ups (bijv. brillenfoto's): bij 1024 vallen die buiten
# het bereik van het model. Alleen gezichten die nog niet gevonden waren, komen erbij.
CLOSEUP_SIZE = 640
DETECTOR_VERSION = 2     # 1 = alleen DET_SIZE, 2 = plus CLOSEUP_SIZE
WORK_SIZE = 2400         # foto wordt eerst tot deze lange zijde verkleind
DET_THRESHOLD = 0.6
MIN_FACE_PX = 36         # kleinste gezichtszijde in werkresolutie
ARCFACE_DST = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                        [41.5493, 92.3655], [70.7299, 92.2041]], dtype=np.float32)


def load_photo(path: Path, size: int = WORK_SIZE) -> Image.Image:
    with Image.open(path) as image:
        image.draft("RGB", (size, size))  # snelle JPEG-decodering op lagere resolutie
        image = ImageOps.exif_transpose(image).convert("RGB")
    image.thumbnail((size, size), Image.Resampling.BILINEAR)
    return image


def similarity_transform(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Umeyama: 2x3-matrix die src zo goed mogelijk op dst afbeeldt."""
    src_mean, dst_mean = src.mean(0), dst.mean(0)
    src_c, dst_c = src - src_mean, dst - dst_mean
    cov = dst_c.T @ src_c / len(src)
    u, s, vt = np.linalg.svd(cov)
    d = np.ones(2)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:
        d[-1] = -1
    rotation = u @ np.diag(d) @ vt
    scale = (s * d).sum() / src_c.var(0).sum()
    translation = dst_mean - scale * rotation @ src_mean
    return np.hstack([scale * rotation, translation[:, None]])


def iou(box: np.ndarray, others: np.ndarray) -> np.ndarray:
    x1, y1 = np.maximum(box[0], others[:, 0]), np.maximum(box[1], others[:, 1])
    x2, y2 = np.minimum(box[2], others[:, 2]), np.minimum(box[3], others[:, 3])
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    area = lambda b: (b[..., 2] - b[..., 0]) * (b[..., 3] - b[..., 1])
    return inter / (area(box) + area(others) - inter)


def nms(boxes: np.ndarray, scores: np.ndarray, threshold: float = 0.4) -> list[int]:
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        xx1, yy1 = np.maximum(x1[i], x1[order[1:]]), np.maximum(y1[i], y1[order[1:]])
        xx2, yy2 = np.minimum(x2[i], x2[order[1:]]), np.minimum(y2[i], y2[order[1:]])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        order = order[1:][inter / (areas[i] + areas[order[1:]] - inter) <= threshold]
    return keep


class Engine:
    def __init__(self, models: Path):
        import onnxruntime as ort

        ort.set_default_logger_severity(3)
        det, rec = models / "det_10g.onnx", models / "w600k_r50.onnx"
        if not det.is_file() or not rec.is_file():
            raise RuntimeError(f"Modellen ontbreken in {models}. Zie de README.")
        options = ort.SessionOptions()
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.det = ort.InferenceSession(str(det), options, providers=["CPUExecutionProvider"])
        self.rec = ort.InferenceSession(str(rec), options, providers=["CPUExecutionProvider"])
        self.det_input = self.det.get_inputs()[0].name
        self.rec_input = self.rec.get_inputs()[0].name
        self.centers: dict[tuple, np.ndarray] = {}

    def detect(self, image: Image.Image, size: int = DET_SIZE):
        width, height = image.size
        scale = size / max(width, height)
        resized = image.resize((max(1, round(width * scale)), max(1, round(height * scale))), Image.Resampling.BILINEAR)
        canvas = np.zeros((size, size, 3), dtype=np.float32)
        canvas[:resized.height, :resized.width] = np.asarray(resized, dtype=np.float32)
        blob = ((canvas - 127.5) / 128.0).transpose(2, 0, 1)[None]
        outputs = self.det.run(None, {self.det_input: blob})
        boxes, scores, points = [], [], []
        for index, stride in enumerate((8, 16, 32)):
            score = outputs[index].reshape(-1)
            bbox = outputs[index + 3].reshape(-1, 4) * stride
            kps = outputs[index + 6].reshape(-1, 10) * stride
            key = (size, stride)
            if key not in self.centers:
                cells = size // stride
                grid = np.stack(np.mgrid[:cells, :cells][::-1], axis=-1).reshape(-1, 2) * stride
                self.centers[key] = np.repeat(grid, 2, axis=0).astype(np.float32)
            centers = self.centers[key]
            hit = score >= DET_THRESHOLD
            c = centers[hit]
            boxes.append(np.hstack([c - bbox[hit, :2], c + bbox[hit, 2:]]))
            points.append((np.tile(c, 5) + kps[hit]).reshape(-1, 5, 2))
            scores.append(score[hit])
        boxes, scores, points = np.vstack(boxes) / scale, np.concatenate(scores), np.vstack(points) / scale
        keep = nms(boxes, scores)
        return boxes[keep], scores[keep], points[keep]

    def detect_closeups(self, image: Image.Image, existing: np.ndarray):
        """Gezichten uit de close-up-pas die niet overlappen met `existing` (N x 4)."""
        boxes, scores, points = self.detect(image, CLOSEUP_SIZE)
        new = [i for i, box in enumerate(boxes) if not len(existing) or iou(box, existing).max() < 0.3]
        return boxes[new], scores[new], points[new]

    def detect_all(self, image: Image.Image):
        boxes, scores, points = self.detect(image)
        extra = self.detect_closeups(image, boxes)
        return (np.vstack([boxes, extra[0]]), np.concatenate([scores, extra[1]]),
                np.vstack([points, extra[2]]))

    def embed(self, image: Image.Image, points: np.ndarray) -> np.ndarray:
        matrix = similarity_transform(points, ARCFACE_DST)
        inverse = np.linalg.inv(np.vstack([matrix, [0, 0, 1]]))[:2]
        aligned = image.transform((112, 112), Image.Transform.AFFINE, inverse.reshape(-1).tolist(),
                                  resample=Image.Resampling.BILINEAR)
        blob = ((np.asarray(aligned, dtype=np.float32) - 127.5) / 127.5).transpose(2, 0, 1)[None]
        vector = self.rec.run(None, {self.rec_input: blob})[0][0]
        return vector / np.linalg.norm(vector)


def face_crop(image: Image.Image, box) -> Image.Image:
    x1, y1, x2, y2 = box
    side = max(x2 - x1, y2 - y1) * 1.5
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    crop = image.crop((round(cx - side / 2), round(cy - side / 2), round(cx + side / 2), round(cy + side / 2)))
    crop.thumbnail((200, 200), Image.Resampling.LANCZOS)
    return crop


class FaceIndex:
    """Alle gezichten met vectoren; scant incrementeel."""

    def __init__(self, data: Path, source: Path):
        self.data, self.source = data, source
        self.meta_path, self.emb_path = data / "faces.json", data / "embeddings.npy"
        self.lock = threading.RLock()
        self.photos: dict[str, dict] = {}
        self.faces: list[dict] = []        # index == rij in embeddings
        self.embeddings = np.zeros((0, 512), dtype=np.float32)
        self.ids: dict[str, int] = {}
        self.status = {"state": "idle", "done": 0, "total": 0, "error": None}
        self._stop = threading.Event()
        if self.meta_path.is_file() and self.emb_path.is_file():
            meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
            self.photos, self.faces = meta["photos"], meta["faces"]
            self.embeddings = np.load(self.emb_path)
            self.ids = {face["id"]: i for i, face in enumerate(self.faces)}

    def save(self) -> None:
        with self.lock:
            self.data.mkdir(parents=True, exist_ok=True)
            tmp_meta, tmp_emb = self.meta_path.with_suffix(".tmp"), self.data / "embeddings.tmp.npy"
            tmp_meta.write_text(json.dumps({"photos": self.photos, "faces": self.faces}), encoding="utf-8")
            np.save(tmp_emb, self.embeddings)
            os.replace(tmp_emb, self.emb_path)
            os.replace(tmp_meta, self.meta_path)

    @staticmethod
    def signature(path: Path) -> str:
        stat = path.stat()
        return f"{stat.st_size}-{stat.st_mtime_ns}"

    def pending(self, photos: list[str]) -> list[str]:
        """Nieuwe of gewijzigde foto's: volledig (opnieuw) scannen."""
        return [p for p in photos
                if self.photos.get(p, {}).get("sig") != self.signature(self.source / p)]

    def outdated(self, photos: list[str]) -> list[str]:
        """Al gescande foto's van een oudere detector: alleen de close-up-pas erbij."""
        todo = set(self.pending(photos))
        return [p for p in photos
                if p not in todo and self.photos[p].get("det", 1) < DETECTOR_VERSION]

    def scan(self, photos: list[str], models: Path) -> None:
        full = self.pending(photos)
        todo = full + self.outdated(photos)
        full = set(full)
        self._stop.clear()
        self.status = {"state": "running", "done": 0, "total": len(todo), "error": None}
        try:
            engine = Engine(models)
            with ThreadPoolExecutor(max_workers=3) as pool:
                loaded = pool.map(lambda p: (p, load_photo(self.source / p)), todo)
                for count, (path, image) in enumerate(loaded, 1):
                    if self._stop.is_set():
                        break
                    if path in full:
                        found = self._faces(engine, image, path, *engine.detect_all(image))
                        with self.lock:
                            self._replace(path, found, image.size)
                    else:
                        w, h = image.size
                        with self.lock:
                            known = [self.faces[self.ids[f]]["box"] for f in self.photos[path]["faces"]]
                        existing = np.array([[b[0] * w, b[1] * h, b[2] * w, b[3] * h] for b in known]).reshape(-1, 4)
                        found = self._faces(engine, image, path, *engine.detect_closeups(image, existing))
                        with self.lock:
                            self._add(path, found)
                    with self.lock:
                        self.status["done"] = count
                        if count % 20 == 0:
                            self.save()
            self.save()
            self.status["state"] = "stopped" if self._stop.is_set() else "done"
        except Exception as error:
            self.save()
            self.status.update(state="error", error=str(error))
            raise

    def _faces(self, engine: Engine, image: Image.Image, path: str, boxes, scores, points) -> list:
        crops = self.data / "crops"
        crops.mkdir(parents=True, exist_ok=True)
        w, h = image.size
        found = []
        for box, score, kps in zip(boxes, scores, points):
            if min(box[2] - box[0], box[3] - box[1]) < MIN_FACE_PX:
                continue
            face_id = hashlib.sha1(f"{path}|{box.round().tolist()}".encode()).hexdigest()[:20]
            vector = engine.embed(image, kps)
            face_crop(image, box).save(crops / f"{face_id}.jpg", quality=85)
            found.append(({"id": face_id, "photo": path, "score": round(float(score), 3),
                           "box": [round(float(v), 4) for v in (box[0] / w, box[1] / h, box[2] / w, box[3] / h)]},
                          vector))
        return found

    def _replace(self, path: str, found: list, size) -> None:
        keep = [i for i, face in enumerate(self.faces) if face["photo"] != path]
        self.faces = [self.faces[i] for i in keep] + [meta for meta, _ in found]
        vectors = [v for _, v in found]
        self.embeddings = np.vstack([self.embeddings[keep]] + ([np.stack(vectors)] if vectors else [])).astype(np.float32)
        self.ids = {face["id"]: i for i, face in enumerate(self.faces)}
        self.photos[path] = {"sig": self.signature(self.source / path), "size": list(size),
                             "faces": [meta["id"] for meta, _ in found], "det": DETECTOR_VERSION}

    def _add(self, path: str, found: list) -> None:
        """Gezichten toevoegen zonder bestaande (en hun toewijzingen) te raken."""
        found = [(meta, v) for meta, v in found if meta["id"] not in self.ids]
        if found:
            self.faces = self.faces + [meta for meta, _ in found]
            self.embeddings = np.vstack([self.embeddings, np.stack([v for _, v in found])]).astype(np.float32)
            self.ids = {face["id"]: i for i, face in enumerate(self.faces)}
            self.photos[path]["faces"] = self.photos[path]["faces"] + [meta["id"] for meta, _ in found]
        self.photos[path]["det"] = DETECTOR_VERSION

    def stop(self) -> None:
        self._stop.set()

    def vectors(self, ids) -> np.ndarray:
        rows = [self.ids[i] for i in ids if i in self.ids]
        return self.embeddings[rows] if rows else np.zeros((0, 512), dtype=np.float32)


def cluster(vectors: np.ndarray, threshold: float = 0.42) -> list[list[int]]:
    """Greedy centroid-clustering met daarna één herverdeelronde."""
    if not len(vectors):
        return []
    centroids = np.zeros_like(vectors)
    sums = np.zeros_like(vectors)
    count = 0
    for i, vector in enumerate(vectors):
        if count:
            sims = centroids[:count] @ vector
            best = int(sims.argmax())
            if sims[best] >= threshold:
                sums[best] += vector
                centroids[best] = sums[best] / np.linalg.norm(sums[best])
                continue
        centroids[count] = sums[count] = vector
        count += 1
    assigned = (vectors @ centroids[:count].T).argmax(1)
    groups: dict[int, list[int]] = {}
    for i, g in enumerate(assigned):
        groups.setdefault(int(g), []).append(i)
    return sorted(groups.values(), key=len, reverse=True)
