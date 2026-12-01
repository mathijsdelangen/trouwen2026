"""Daggasten, wie-staat-waar-op, en het bouwen van de persoonlijke pagina's."""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import secrets
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from faces import FaceIndex, cluster

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SOURCE = REPO / "assets" / "fotos_om_te_delen"
GUESTS_FILE = REPO / "daggasten.txt"
DATA = HERE / ".local"
OUTPUT = REPO / "g"
SITE = HERE / "site"
PHOTO_EXT = {".jpg", ".jpeg", ".png"}
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{20,}$")
MARKER = ".gastpagina"
IGNORED = "-"                       # gezicht hoort bij niemand van de lijst
COUPLE = ["Mathijs", "Chantal"]     # herkennen, maar geen eigen pagina
SUGGEST = 0.40                      # vanaf deze gelijkenis staat een voorstel aangevinkt

# Afgeleide bestanden per foto op de gastpagina: (achtervoegsel, lange zijde, formaat, kwaliteit).
# EXIF (camera, locatie) wordt niet meegenomen. Verhoog RENDER_VERSION na een wijziging,
# dan worden alle bestanden opnieuw gemaakt en de oude opgeruimd.
VARIANTS = [
    (".jpg", 4000, "JPEG", 92),     # downloaden en afdrukken
    ("-v.webp", 2000, "WEBP", 82),  # fotoviewer
    (".webp", 720, "WEBP", 78),     # galerij
]
RENDER_VERSION = 2

# Video onder "Heb je jezelf al gespot?" op elke pagina; ontbreekt het bestand, dan geen blok.
VIDEO = REPO / "assets" / "feest_video.mp4"

# Volgorde en titels van de onderdelen op de gastpagina (map -> titel).
SECTIONS = [
    ("Moments to focus on/GETTING READY", "Getting ready"),
    ("Moments to focus on/CEREMONIE", "Ceremonie"),
    ("Moments to focus on/The MOMENTS", "Samen"),
    ("Moments to focus on/RECEPTIE _ DINER", "Receptie & diner"),
    ("Moments to focus on/PARTY_", "Feest"),
    ("Moments to focus on/PREVIEW", "Hoogtepunten"),
    ("Photobooth", "Photobooth"),
    ("Brillenfotos", "Brillenfoto's"),
    ("The perfect wedding", "Van de gasten"),
]


def section_of(path: str) -> tuple[int, str]:
    for index, (prefix, title) in enumerate(SECTIONS):
        if path == prefix or path.startswith(prefix + "/"):
            return index, title
    return len(SECTIONS), "Overig"


def photo_order(path: str):
    return section_of(path)[0], path


# ---------------------------------------------------------------- daggasten

@dataclass
class Person:
    full: str
    first: str


@dataclass
class Party:
    key: str
    people: list[Person] = field(default_factory=list)
    page: bool = True

    @property
    def names(self) -> str:
        firsts = [p.first for p in self.people]
        return firsts[0] if len(firsts) == 1 else ", ".join(firsts[:-1]) + " & " + firsts[-1]


def read_guests(path: Path = GUESTS_FILE) -> list[Party]:
    parties = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        names = [part.strip() for part in line.split("&") if part.strip()]
        if names:
            parties.append(Party(key=" & ".join(names),
                                 people=[Person(full=n, first=n.split()[0]) for n in names]))
    return parties


def all_photos(source: Path = SOURCE) -> list[str]:
    found = []
    for root, _, files in os.walk(source):
        for name in files:
            if Path(name).suffix.lower() in PHOTO_EXT:
                found.append((Path(root) / name).relative_to(source).as_posix())
    return sorted(found, key=photo_order)


# ---------------------------------------------------------------- selection

class Selection:
    """Eigen JSON: linkcodes, wie-is-wie en handmatige fotocorrecties."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.RLock()
        self.revision = 0
        self.data = {"version": 2, "tokens": {}, "assign": {}, "reject": {}, "added": {}, "removed": {},
                     "base_url": "https://www.mathijsenchantal.nl", "salt": secrets.token_hex(16)}
        if path.is_file():
            self.data.update(json.loads(path.read_text(encoding="utf-8")))

    def save(self) -> None:
        with self.lock:
            self.revision += 1
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)

    def token(self, party: Party) -> str:
        with self.lock:
            if party.key not in self.data["tokens"]:
                self.data["tokens"][party.key] = secrets.token_urlsafe(16)
                self.save()
            return self.data["tokens"][party.key]


class Curator:
    def __init__(self, data_dir: Path = DATA, source: Path = SOURCE, guests: Path = GUESTS_FILE):
        self.source = source.resolve()
        self.guests_file = guests
        self.data_dir = data_dir
        self.selection = Selection(data_dir / "selectie.json")
        self.index = FaceIndex(data_dir, self.source)
        self.video = VIDEO
        self._photos: list[str] | None = None
        self._clusters = (None, [])
        self.scan_thread: threading.Thread | None = None

    # -- basis
    def parties(self, with_couple: bool = False) -> list[Party]:
        parties = read_guests(self.guests_file)
        if with_couple:
            parties.append(Party(key="Bruidspaar", page=False,
                                 people=[Person(full=n, first=n) for n in COUPLE]))
        return parties

    def people(self) -> set[str]:
        return {p.full for party in self.parties(True) for p in party.people}

    def photos(self) -> list[str]:
        if self._photos is None:
            self._photos = all_photos(self.source)
        return self._photos

    def assign(self) -> dict[str, str]:
        return self.selection.data["assign"]

    def faces_of(self, person: str) -> list[str]:
        return [f for f, p in self.assign().items() if p == person and f in self.index.ids]

    def face_info(self, face_id: str, score=None) -> dict:
        face = self.index.faces[self.index.ids[face_id]]
        return {"id": face_id, "photo": face["photo"], "box": face["box"],
                "person": self.assign().get(face_id), "score": None if score is None else round(float(score), 3)}

    def person_photos(self) -> dict[str, set[str]]:
        result: dict[str, set[str]] = {}
        for face_id, person in self.assign().items():
            if person != IGNORED and face_id in self.index.ids:
                result.setdefault(person, set()).add(self.index.faces[self.index.ids[face_id]]["photo"])
        return result

    # -- scannen
    def start_scan(self) -> None:
        if self.scan_thread and self.scan_thread.is_alive():
            raise ValueError("Er loopt al een scan.")
        self._photos = None
        self.scan_thread = threading.Thread(
            target=self.index.scan, args=(self.photos(), self.data_dir / "models"), daemon=True)
        self.scan_thread.start()

    # -- overzicht
    def overview(self) -> dict:
        with self.index.lock:
            by_person = self.person_photos()
            assigned = self.assign()
            counts: dict[str, int] = {}
            for face_id, person in assigned.items():
                if face_id in self.index.ids:
                    counts[person] = counts.get(person, 0) + 1
            parties = []
            for party in self.parties(True):
                photos = self.party_photos(party, by_person) if party.page else []
                parties.append({
                    "key": party.key, "names": party.names, "page": party.page,
                    "token": self.selection.token(party) if party.page else None,
                    "count": sum(1 for p in photos if p["included"]),
                    "people": [{"full": p.full, "first": p.first, "faces": counts.get(p.full, 0),
                                "photos": len(by_person.get(p.full, ()))} for p in party.people],
                })
            open_faces = sum(1 for f in self.index.ids if f not in assigned)
            return {"parties": parties, "base_url": self.selection.data["base_url"],
                    "scan": self.index.status, "scanned": len(self.index.photos), "total": len(self.photos()),
                    "faces": len(self.index.faces), "open": open_faces, "ignored": counts.get(IGNORED, 0),
                    "pending": len(self.index.pending(self.photos())) + len(self.index.outdated(self.photos()))}

    # -- wie is dit? (clusters van nog niet toegewezen gezichten)
    def clusters(self, offset: int = 0, limit: int = 30) -> dict:
        with self.index.lock:
            key = (len(self.index.faces), id(self.index.embeddings), self.selection.revision)
            if self._clusters[0] != key:
                assigned = self.assign()
                open_ids = [f["id"] for f in self.index.faces if f["id"] not in assigned]
                # grote, scherpe gezichten eerst: die vormen betere clusters
                open_ids.sort(key=lambda i: -self._quality(i))
                groups = cluster(self.index.vectors(open_ids))
                self._clusters = (key, [[open_ids[i] for i in g] for g in groups])
            groups = self._clusters[1]
            refs = self._person_vectors()
            result = []
            for ids in groups[offset:offset + limit]:
                guess = None
                if refs:
                    centroid = self.index.vectors(ids).mean(0)
                    centroid /= np.linalg.norm(centroid) or 1
                    scores = {p: float(np.sort(v @ centroid)[-3:].mean()) for p, v in refs.items()}
                    best = max(scores, key=scores.get)
                    if scores[best] >= SUGGEST - 0.05:
                        guess = {"person": best, "score": round(scores[best], 3)}
                result.append({"faces": [self.face_info(i) for i in ids[:60]], "ids": ids, "size": len(ids),
                               "photos": len({self.index.faces[self.index.ids[i]]["photo"] for i in ids}),
                               "guess": guess})
            return {"clusters": result, "more": len(groups) > offset + limit, "total": len(groups)}

    def _quality(self, face_id: str) -> float:
        face = self.index.faces[self.index.ids[face_id]]
        x1, y1, x2, y2 = face["box"]
        size = self.index.photos[face["photo"]]["size"]
        return face["score"] * min((x2 - x1) * size[0], (y2 - y1) * size[1])

    def _person_vectors(self) -> dict[str, np.ndarray]:
        refs: dict[str, list[str]] = {}
        for face_id, person in self.assign().items():
            if person != IGNORED and face_id in self.index.ids:
                refs.setdefault(person, []).append(face_id)
        return {p: self.index.vectors(ids) for p, ids in refs.items()}

    # -- per persoon: gerangschikte kandidaten
    def candidates(self, person: str, limit: int = 40) -> dict:
        if person not in self.people():
            raise ValueError("Onbekende persoon.")
        with self.index.lock:
            mine = self.faces_of(person)
            rejected = set(self.selection.data["reject"].get(person, []))
            assigned = self.assign()
            known = [f for f in mine]
            result = {"person": person, "confirmed": [self.face_info(f) for f in mine], "candidates": []}
            if not known:
                result["companions"] = self.companions(person)
                return result
            mine_photos = {self.index.faces[self.index.ids[f]]["photo"] for f in mine}
            refs = self.index.vectors(known)
            open_ids = [f["id"] for f in self.index.faces
                        if f["id"] not in assigned and f["id"] not in rejected and f["photo"] not in mine_photos]
            if not open_ids:
                return result
            sims = self.index.vectors(open_ids) @ refs.T
            k = min(3, sims.shape[1])
            scores = np.sort(sims, axis=1)[:, -k:].mean(1)
            order = np.argsort(-scores)
            picked, photos = [], set()
            for i in order:
                face = self.index.faces[self.index.ids[open_ids[i]]]
                if face["photo"] in photos:      # één keer per foto: de beste
                    continue
                photos.add(face["photo"])
                picked.append(self.face_info(open_ids[i], scores[i]))
                if len(picked) >= limit:
                    break
            result["candidates"] = picked
            result["suggest"] = SUGGEST
            return result

    def companions(self, person: str, limit: int = 12) -> dict:
        """Voor iemand zonder gezichten: wie staat vaak samen met de groepsgenoten
        op de foto? Ook gezichten die op 'Niemand van de lijst' staan, tellen mee."""
        party = next(p for p in self.parties(True) if person in {x.full for x in p.people})
        mates = [x.full for x in party.people if x.full != person]
        by_person = self.person_photos()
        photos = set().union(*(by_person.get(m, set()) for m in mates)) if mates else set()
        assigned = self.assign()
        rejected = set(self.selection.data["reject"].get(person, []))
        ids = [f["id"] for f in self.index.faces
               if f["photo"] in photos and assigned.get(f["id"], IGNORED) == IGNORED and f["id"] not in rejected]
        ids.sort(key=lambda i: -self._quality(i))
        groups = []
        for members in cluster(self.index.vectors(ids)):
            face_ids = [ids[i] for i in members]
            shared = {self.index.faces[self.index.ids[f]]["photo"] for f in face_ids}
            groups.append({"ids": face_ids, "faces": [self.face_info(f) for f in face_ids[:30]],
                           "size": len(face_ids), "photos": len(shared)})
        groups.sort(key=lambda g: -g["photos"])
        return {"mates": [m.split()[0] for m in mates], "mate_photos": len(photos), "groups": groups[:limit]}

    def set_faces(self, person: str | None, yes: list[str], no: list[str] = ()) -> None:
        if person not in self.people() | {IGNORED, None}:
            raise ValueError("Onbekende persoon.")
        with self.selection.lock:
            assign, reject = self.selection.data["assign"], self.selection.data["reject"]
            for face_id in yes:
                if face_id not in self.index.ids:
                    continue
                if person is None:
                    assign.pop(face_id, None)
                    continue
                if person != IGNORED:
                    # één persoon komt maar één keer per foto voor
                    photo = self.index.faces[self.index.ids[face_id]]["photo"]
                    for other in self.index.photos[photo]["faces"]:
                        if other != face_id and assign.get(other) == person:
                            assign.pop(other)
                assign[face_id] = person
            if person not in (None, IGNORED) and no:
                reject[person] = sorted(set(reject.get(person, [])) | set(no))
            self.selection.save()

    def photo_faces(self, path: str) -> dict:
        self.resolve(path)
        with self.index.lock:
            ids = self.index.photos.get(path, {}).get("faces", [])
            return {"path": path, "faces": [self.face_info(f) for f in ids if f in self.index.ids]}

    # -- foto's per groep
    def party_photos(self, party: Party, by_person=None) -> list[dict]:
        by_person = self.person_photos() if by_person is None else by_person
        added = set(self.selection.data["added"].get(party.key, []))
        removed = set(self.selection.data["removed"].get(party.key, []))
        found: dict[str, list[str]] = {}
        for person in party.people:
            for path in by_person.get(person.full, ()):
                found.setdefault(path, []).append(person.first)
        return [{"path": path, "who": found.get(path, []), "manual": path in added,
                 "included": path in added or path not in removed, "section": section_of(path)[1]}
                for path in sorted(set(found) | added, key=photo_order)]

    def find_party(self, key: str) -> Party:
        for party in self.parties():
            if party.key == key:
                return party
        raise ValueError("Onbekende groep.")

    def set_photo(self, key: str, path: str, include: bool) -> None:
        party = self.find_party(key)
        self.resolve(path)
        auto = any(p["path"] == path and p["who"] for p in self.party_photos(party))
        with self.selection.lock:
            added = set(self.selection.data["added"].get(key, [])) - {path}
            removed = set(self.selection.data["removed"].get(key, [])) - {path}
            if include and not auto:
                added.add(path)
            if not include and auto:
                removed.add(path)
            self.selection.data["added"][key] = sorted(added)
            self.selection.data["removed"][key] = sorted(removed)
            self.selection.save()

    def browse(self, folder: str | None) -> dict:
        photos = self.photos()
        folders = [{"title": t, "count": sum(1 for p in photos if section_of(p)[1] == t)} for _, t in SECTIONS]
        return {"folders": [f for f in folders if f["count"]],
                "photos": [{"path": p, "scanned": p in self.index.photos}
                           for p in photos if folder is None or section_of(p)[1] == folder]}

    def set_base_url(self, url: str) -> None:
        if not re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", url):
            raise ValueError("Ongeldige basis-url.")
        with self.selection.lock:
            self.selection.data["base_url"] = url.rstrip("/")
            self.selection.save()

    # -- beelden
    def resolve(self, path: str) -> Path:
        full = (self.source / path).resolve()
        if not full.is_relative_to(self.source) or path not in set(self.photos()):
            raise ValueError("Ongeldig fotopad.")
        return full

    def thumbnail(self, path: str, size: int = 480) -> bytes:
        full = self.resolve(path)
        stat = full.stat()
        digest = hashlib.sha1(f"{path}|{stat.st_size}|{stat.st_mtime_ns}|{size}".encode()).hexdigest()
        cached = self.data_dir / "thumbs" / f"{digest}.jpg"
        if not cached.is_file():
            render(full, cached, size, "JPEG", 82)
        return cached.read_bytes()

    def crop(self, face_id: str) -> bytes:
        if not re.fullmatch(r"[0-9a-f]{20}", face_id):
            raise ValueError("Ongeldig gezicht.")
        return (self.data_dir / "crops" / f"{face_id}.jpg").read_bytes()

    # -- bouwen
    def build(self, output: Path = OUTPUT, progress=lambda done, total: None) -> dict:
        """Eén bouw tegelijk, ook over processen heen (tool en opdrachtregel):
        twee gelijktijdige bouwen ruimen elkaars bestanden op."""
        output.mkdir(parents=True, exist_ok=True)
        lock = output / ".bouwen.lock"
        if lock.is_file() and time.time() - lock.stat().st_mtime > 3 * 3600:
            lock.unlink()  # achtergebleven na een crash
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise ValueError("Er wordt al gebouwd (in de tool of via de opdrachtregel). "
                             f"Wacht tot die klaar is. Hangt het? Verwijder dan {lock}.") from None
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        try:
            return self._build(output, progress)
        finally:
            lock.unlink(missing_ok=True)

    def _build(self, output: Path, progress) -> dict:
        by_person = self.person_photos()
        parties = [(party, [p for p in self.party_photos(party, by_person) if p["included"]])
                   for party in self.parties()]
        unique = sorted({p["path"] for _, photos in parties for p in photos})
        salt = self.selection.data["salt"].encode()
        pool = output / "_" / "f"
        pool.mkdir(parents=True, exist_ok=True)
        names = {}
        for index, path in enumerate(unique):
            full = self.resolve(path)
            stat = full.stat()
            name = hmac.new(salt, f"{path}|{stat.st_size}|{stat.st_mtime_ns}|{RENDER_VERSION}".encode(),
                            hashlib.sha256).hexdigest()[:32]
            names[path] = name
            for suffix, size, fmt, quality in VARIANTS:
                if not (pool / f"{name}{suffix}").is_file():
                    render(full, pool / f"{name}{suffix}", size, fmt, quality)
            progress(index + 1, len(unique))
        keep = {f"{n}{suffix}" for n in names.values() for suffix, *_ in VARIANTS}
        video = None
        if self.video.is_file():
            stat = self.video.stat()
            video = hmac.new(salt, f"video|{stat.st_size}|{stat.st_mtime_ns}".encode(),
                             hashlib.sha256).hexdigest()[:32] + ".mp4"
            if not (pool / video).is_file():
                shutil.copyfile(self.video, pool / f"{video}.tmp")
                os.replace(pool / f"{video}.tmp", pool / video)
            keep.add(video)
        for stale in pool.iterdir():
            if stale.name not in keep:
                stale.unlink()
        for asset in ("gast.css", "gast.js"):
            shutil.copyfile(SITE / asset, output / "_" / asset)
        template = (SITE / "pagina.html").read_text(encoding="utf-8")
        version = hashlib.sha1(b"".join((SITE / a).read_bytes() for a in ("gast.css", "gast.js"))).hexdigest()[:8]
        base_url = self.selection.data["base_url"]
        tokens, result = set(), []
        for party, photos in parties:
            token = self.selection.token(party)
            tokens.add(token)
            folder = output / token
            folder.mkdir(exist_ok=True)
            (folder / MARKER).write_text("", encoding="utf-8")
            page = render_page(template, party, photos, names, pool, version, video)
            (folder / "index.html").write_text(page, encoding="utf-8")
            result.append({"names": party.names, "count": len(photos), "url": f"{base_url}/g/{token}/"})
        for folder in output.iterdir():
            if (folder.is_dir() and TOKEN_RE.match(folder.name) and folder.name not in tokens
                    and (folder / MARKER).is_file()):
                shutil.rmtree(folder)
        (self.data_dir / "links.txt").write_text(
            "".join(f"{r['names']}\t{r['count']} foto's\t{r['url']}\n" for r in result), encoding="utf-8")
        return {"pages": result, "photos": len(unique)}


def render_page(template: str, party: Party, photos: list[dict], names: dict[str, str],
                pool: Path, version: str, video: str | None = None) -> str:
    plural = len(party.people) > 1
    jullie, waren, zijn = ("jullie", "waren", "zijn") if plural else ("je", "was", "bent")
    count = len(photos)
    if count:
        what = "de foto" if count == 1 else f"de {count} foto's"
        intro = (f"Wat fijn dat {jullie} erbij {waren}! Hier vind je {what} waarop {jullie} "
                 f"te zien {zijn}. Klik op een foto om hem groot te bekijken en op te slaan.")
        size_mb = sum((pool / f"{names[p['path']]}.jpg").stat().st_size for p in photos) / 1e6
        actions = (
            '<p class="actions">'
            f'<button class="button" type="button" id="download-all" data-size="{size_mb:.0f}">'
            f"Download alle foto's ({count}, ca. {max(1, round(size_mb))} MB)</button></p>")
    else:
        intro = (f"Wat fijn dat {jullie} erbij {waren}! We zoeken de mooiste foto's van {jullie} "
                 "nog uit. Ze verschijnen binnenkort op deze pagina.")
        actions = ""
    sections, current, index = [], None, 0
    for photo in photos:
        if photo["section"] != current:
            if current is not None:
                sections.append("      </div>\n    </section>")
            current = photo["section"]
            sections.append(f'    <section class="moment">\n      <h2>{html.escape(current)}</h2>\n'
                            '      <div class="grid">')
        index += 1
        name = names[photo["path"]]
        with Image.open(pool / f"{name}.webp") as thumb:
            width, height = thumb.size
        sections.append(
            f'        <a class="tile" href="../_/f/{name}.jpg" data-view="../_/f/{name}-v.webp" '
            f'data-download="mathijs-chantal-{index:03d}.jpg" '
            f'style="--ratio:{width / height:.4f}">'
            f'<img src="../_/f/{name}.webp" width="{width}" height="{height}" loading="lazy" decoding="async" alt="" /></a>')
    if current is not None:
        sections.append("      </div>\n    </section>")
    return (template.replace("{{NAMES}}", html.escape(party.names))
            .replace("{{JULLIE}}", jullie).replace("{{INTRO}}", html.escape(intro))
            .replace("{{ACTIONS}}", actions).replace("{{SECTIONS}}", "\n".join(sections))
            .replace("{{VIDEO}}", video_block(video, jullie)).replace("{{VERSION}}", version))


def video_block(video: str | None, jullie: str) -> str:
    if not video:
        return ""
    zien = "ziet" if jullie == "je" else "zien"
    return "\n".join([
        '    <section class="spotted">',
        "      <h2>Heb je jezelf al gespot?</h2>",
        "      <p>Iedereen ging die dag met de bril op de foto. "
        f"Kijk of {jullie} jezelf voorbij {zien} komen!</p>",
        f'      <video controls playsinline preload="metadata" src="../_/f/{video}#t=0.1"></video>',
        "    </section>",
    ])


def render(source: Path, target: Path, size: int, fmt: str, quality: int) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as image:
        icc = image.info.get("icc_profile")
        image = ImageOps.exif_transpose(image).convert("RGB")
    image.thumbnail((size, size), Image.Resampling.LANCZOS)
    tmp = target.with_name(target.name + ".tmp")
    options = {"quality": quality}
    if icc:
        options["icc_profile"] = icc
    if fmt == "JPEG":
        options.update(optimize=True, progressive=True)
    image.save(tmp, format=fmt, **options)
    os.replace(tmp, target)
