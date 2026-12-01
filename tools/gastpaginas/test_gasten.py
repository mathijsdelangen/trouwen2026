"""Tests met synthetische foto's en vectoren; gebruikt geen modellen of echte foto's."""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

from faces import DETECTOR_VERSION, cluster, iou, similarity_transform  # noqa: E402
from gasten import IGNORED, Curator, read_guests  # noqa: E402
import publish  # noqa: E402


def unit(seed, noise=0.0, base=None):
    rng = np.random.default_rng(seed)
    base = base if base is not None else rng.normal(size=512) / np.sqrt(512)
    v = base / np.linalg.norm(base) + noise * rng.normal(size=512) / np.sqrt(512)
    return (v / np.linalg.norm(v)).astype(np.float32)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.source, self.data, self.out = root / "fotos", root / "data", root / "g"
        (self.source / "Photobooth").mkdir(parents=True)
        (self.source / "Moments to focus on" / "CEREMONIE").mkdir(parents=True)
        self.paths = ["Moments to focus on/CEREMONIE/a.jpg", "Moments to focus on/CEREMONIE/b.jpg",
                      "Photobooth/c.jpg", "Photobooth/d.jpg"]
        for i, path in enumerate(self.paths):
            Image.new("RGB", (300 + i * 10, 200), (i * 50, 80, 120)).save(self.source / path)
        guests = root / "daggasten.txt"
        guests.write_text("Piet Jansen & Marie Jansen\nKees Bakker\n", encoding="utf-8")
        self.curator = Curator(self.data, self.source, guests)
        self.curator.video = root / "video.mp4"  # bestaat niet, tenzij een test hem maakt
        # Nep-index: Piet op a, b, c; Kees op c en d; onbekende op d.
        peter, arno, other = unit(1), unit(2), unit(3)
        faces = [("p1", 0, peter, 1), ("p2", 1, peter, 11), ("p3", 2, peter, 12),
                 ("a1", 2, arno, 13), ("a2", 3, arno, 14), ("x1", 3, other, 15)]
        index = self.curator.index
        for face_id, photo, base, seed in faces:
            fid = (face_id * 10)[:20].ljust(20, "0")
            index.faces.append({"id": fid, "photo": self.paths[photo], "score": 0.9, "box": [.1, .1, .3, .4]})
            index.photos.setdefault(self.paths[photo], {"sig": "", "size": [300, 200], "faces": []})["faces"].append(fid)
        index.embeddings = np.stack([unit(seed, 0.3, base) for _, _, base, seed in faces])
        index.ids = {f["id"]: i for i, f in enumerate(index.faces)}
        self.ids = {name: index.faces[i]["id"] for i, (name, *_ ) in enumerate(faces)}

    def tearDown(self):
        self.tmp.cleanup()


class GuestTests(unittest.TestCase):
    def test_parse_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "g.txt"
            path.write_text("﻿Anna V & Bram V & Lot V & Sem V\n\nEva de Boer & Joost\n", encoding="utf-8")
            parties = read_guests(path)
        self.assertEqual([p.names for p in parties], ["Anna, Bram, Lot & Sem", "Eva & Joost"])


class CuratorTests(Fixture):
    def test_candidates_rank_same_person_first(self):
        self.curator.set_faces("Piet Jansen", [self.ids["p1"]])
        result = self.curator.candidates("Piet Jansen")
        self.assertEqual(len(result["confirmed"]), 1)
        ranked = [c["id"] for c in result["candidates"]]
        self.assertEqual(set(ranked[:2]), {self.ids["p2"], self.ids["p3"]})
        self.assertGreater(result["candidates"][0]["score"], 0.4)

    def test_rejected_faces_disappear_and_one_face_per_photo(self):
        c = self.curator
        c.set_faces("Piet Jansen", [self.ids["p1"]])
        c.set_faces("Piet Jansen", [self.ids["p2"]], [self.ids["p3"]])
        ranked = [x["id"] for x in c.candidates("Piet Jansen")["candidates"]]
        self.assertNotIn(self.ids["p3"], ranked)
        # Een tweede gezicht op dezelfde foto vervangt het eerste.
        c.set_faces("Kees Bakker", [self.ids["a1"]])
        c.set_faces("Kees Bakker", [self.ids["p3"]])
        self.assertNotIn(self.ids["a1"], c.assign())

    def test_party_photos_and_manual_corrections(self):
        c = self.curator
        c.set_faces("Piet Jansen", [self.ids["p1"], self.ids["p3"]])
        c.set_faces(IGNORED, [self.ids["x1"]])
        party = c.find_party("Piet Jansen & Marie Jansen")
        self.assertEqual([p["path"] for p in c.party_photos(party)], [self.paths[0], self.paths[2]])
        c.set_photo(party.key, self.paths[2], False)
        c.set_photo(party.key, self.paths[3], True)
        photos = {p["path"]: p for p in c.party_photos(party)}
        self.assertFalse(photos[self.paths[2]]["included"])
        self.assertTrue(photos[self.paths[3]]["manual"])
        c.set_photo(party.key, self.paths[2], True)
        self.assertTrue({p["path"]: p for p in c.party_photos(party)}[self.paths[2]]["included"])

    def test_unknown_person_and_path_rejected(self):
        with self.assertRaises(ValueError):
            self.curator.set_faces("Iemand Anders", [self.ids["p1"]])
        with self.assertRaises(ValueError):
            self.curator.resolve("../daggasten.txt")

    def test_clusters_group_open_faces_and_guess(self):
        c = self.curator
        c.set_faces("Kees Bakker", [self.ids["a1"]])
        groups = c.clusters()["clusters"]
        peter = next(g for g in groups if self.ids["p1"] in {f["id"] for f in g["faces"]})
        self.assertEqual({f["id"] for f in peter["faces"]}, {self.ids[k] for k in ("p1", "p2", "p3")})
        arno = next(g for g in groups if self.ids["a2"] in {f["id"] for f in g["faces"]})
        self.assertEqual(arno["guess"]["person"], "Kees Bakker")

    def test_companions_for_person_without_faces(self):
        c = self.curator
        c.set_faces("Kees Bakker", [self.ids["a1"], self.ids["a2"]])
        c.set_faces(IGNORED, [self.ids["x1"]])
        # Kees zit alleen in een eigen groep; Marie heeft Piet als groepsgenoot.
        c.set_faces("Piet Jansen", [self.ids["p1"]])
        result = c.candidates("Marie Jansen")
        self.assertEqual(result["companions"]["mates"], ["Piet"])
        self.assertEqual(result["candidates"], [])
        # Piet staat op foto a; daar is verder niemand, dus geen voorstellen.
        self.assertEqual(result["companions"]["groups"], [])
        # Op foto d staat een 'niemand'-gezicht naast Kees: dat doet mee.
        c.set_faces("Kees Bakker", [], [])
        groups = Curator.companions(c, "Kees Bakker")
        self.assertEqual(groups["mates"], [])

    def test_video_block_on_every_page(self):
        c = self.curator
        c.build(self.out)
        token = c.selection.data["tokens"]["Kees Bakker"]
        self.assertNotIn("gespot", (self.out / token / "index.html").read_text(encoding="utf-8"))
        c.video.write_bytes(b"nep-video")
        c.set_faces("Piet Jansen", [self.ids["p1"]])
        c.build(self.out)
        videos = list((self.out / "_" / "f").glob("*.mp4"))
        self.assertEqual(len(videos), 1)
        self.assertNotIn("video", videos[0].name)  # onraadbare naam
        for name, text in (("Kees Bakker", "Kijk of je jezelf voorbij ziet komen"),
                           ("Piet Jansen & Marie Jansen", "Kijk of jullie jezelf voorbij zien komen")):
            page = (self.out / c.selection.data["tokens"][name] / "index.html").read_text(encoding="utf-8")
            self.assertIn("Heb je jezelf al gespot?", page)
            self.assertIn(text, page)
            self.assertIn(f"../_/f/{videos[0].name}#t=0.1", page)
        c.video.unlink()
        c.build(self.out)
        self.assertEqual(list((self.out / "_" / "f").glob("*.mp4")), [])

    def test_second_build_refused_while_locked(self):
        self.out.mkdir()
        (self.out / ".bouwen.lock").write_text("123")
        with self.assertRaises(ValueError):
            self.curator.build(self.out)
        self.assertTrue((self.out / ".bouwen.lock").is_file())  # lock van de ander blijft staan
        (self.out / ".bouwen.lock").unlink()
        self.curator.build(self.out)
        self.assertFalse((self.out / ".bouwen.lock").exists())

    def test_closeup_pass_adds_faces_without_touching_assignments(self):
        c, index = self.curator, self.curator.index
        c.set_faces("Piet Jansen", [self.ids["p1"]])
        photo = self.paths[3]  # Piet staat hier nog niet op
        for path in self.paths:
            index.photos[path]["sig"] = index.signature(self.source / path)
        self.assertEqual(set(index.outdated(self.paths)), set(self.paths))  # oude detector
        before = list(index.ids)
        new_face = ({"id": "c" * 20, "photo": photo, "score": 0.8, "box": [0.1, 0.1, 0.9, 0.9]}, unit(1, 0.3, unit(1)))
        dup = ({"id": self.ids["a2"], "photo": photo, "score": 0.8, "box": [0.1, 0.1, 0.3, 0.4]}, unit(99))
        index._add(photo, [new_face, dup])
        self.assertEqual(list(index.ids)[:len(before)], before)            # bestaande gezichten blijven
        self.assertEqual(len(index.ids), len(before) + 1)                    # alleen het nieuwe erbij
        self.assertEqual(index.embeddings.shape[0], len(index.faces))
        self.assertEqual(c.assign()[self.ids["p1"]], "Piet Jansen")         # toewijzing blijft
        self.assertIn("c" * 20, index.photos[photo]["faces"])
        self.assertEqual(index.photos[photo]["det"], DETECTOR_VERSION)
        self.assertNotIn(photo, index.outdated(self.paths))
        # het nieuwe gezicht lijkt op Piet en komt dus als voorstel bij 'Per persoon'
        scores = {f["id"]: f["score"] for f in c.candidates("Piet Jansen")["candidates"]}
        self.assertGreater(scores["c" * 20], 0.4)

    def test_status_detects_outdated_pages(self):
        c = self.curator
        c.set_faces("Piet Jansen", [self.ids["p1"], self.ids["p3"]])
        self.assertEqual(len(publish.local_status(c, self.out)["outdated"]), 2)  # nog niet gebouwd
        c.build(self.out)
        status = publish.local_status(c, self.out)
        self.assertEqual((status["outdated"], status["missing"], status["building"]), ([], [], False))
        c.set_photo("Piet Jansen & Marie Jansen", self.paths[2], False)
        status = publish.local_status(c, self.out)
        self.assertEqual(len(status["outdated"]), 1)
        self.assertIn("gebouwd 2, in de tool 1", status["outdated"][0])
        self.assertNotIn(".gastpagina", " ".join(publish.local_files(self.out)))
        # publiceren weigert zolang de pagina's achterlopen, zonder de server te raken
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(publish.publish(c, "/niet/gebruikt", verify=False, output=self.out), 1)

    def test_messages(self):
        c = self.curator
        c.set_faces("Piet Jansen", [self.ids["p1"], self.ids["p3"]])
        text = publish.messages(c).read_text(encoding="utf-8")
        self.assertEqual(text.count("===== "), 2)
        self.assertIn("Lieve Piet en Marie,", text)
        self.assertIn("alle 2 foto's waar jullie op staan", text)
        self.assertIn("Lieve Kees,", text)
        self.assertIn("alleen voor jou,", text)
        self.assertIn(f"/g/{c.selection.data['tokens']['Kees Bakker']}/", text)

    def test_build_pages(self):
        c = self.curator
        c.set_faces("Piet Jansen", [self.ids["p1"], self.ids["p3"]])
        result = c.build(self.out)
        self.assertEqual([p["count"] for p in result["pages"]], [2, 0])
        token = c.selection.data["tokens"]["Piet Jansen & Marie Jansen"]
        page = (self.out / token / "index.html").read_text(encoding="utf-8")
        self.assertIn("Lieve Piet &amp; Marie", page)
        self.assertIn("waarop jullie te zien zijn", page)
        self.assertEqual(page.count('class="tile"'), 2)
        self.assertLess(page.index("Ceremonie"), page.index("Photobooth"))
        self.assertNotIn("/a.jpg", page.replace("_/f/", ""))  # geen originele bestandsnamen
        self.assertNotIn("CEREMONIE", page)
        single = (self.out / c.selection.data["tokens"]["Kees Bakker"] / "index.html").read_text(encoding="utf-8")
        self.assertIn("dat je erbij was", single)
        self.assertIn("binnenkort", single)
        self.assertNotIn("<a class=\"button", page + single)
        self.assertEqual(len(list((self.out / "_" / "f").iterdir())), 6)
        # Opnieuw bouwen: zelfde codes, verwijderde foto's verdwijnen uit de pool.
        c.set_photo("Piet Jansen & Marie Jansen", self.paths[2], False)
        c.build(self.out)
        self.assertEqual(c.selection.data["tokens"]["Piet Jansen & Marie Jansen"], token)
        self.assertEqual(len(list((self.out / "_" / "f").iterdir())), 3)


class MathTests(unittest.TestCase):
    def test_similarity_transform_recovers_known_transform(self):
        src = np.array([[10, 10], [50, 12], [30, 30], [15, 50], [45, 52]], dtype=np.float64)
        angle, scale, shift = 0.3, 1.7, np.array([5.0, -3.0])
        rot = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
        dst = scale * src @ rot.T + shift
        matrix = similarity_transform(src, dst)
        np.testing.assert_allclose(src @ matrix[:, :2].T + matrix[:, 2], dst, atol=1e-6)

    def test_iou(self):
        box = np.array([0, 0, 10, 10.0])
        others = np.array([[0, 0, 10, 10.0], [5, 0, 15, 10], [20, 20, 30, 30]])
        np.testing.assert_allclose(iou(box, others), [1, 1 / 3, 0])

    def test_cluster_separates_people(self):
        a, b = unit(1), unit(2)
        vectors = np.stack([unit(10 + i, 0.3, a) for i in range(4)] + [unit(20 + i, 0.3, b) for i in range(3)])
        groups = cluster(vectors)
        self.assertEqual(sorted(map(sorted, groups)), [[0, 1, 2, 3], [4, 5, 6]])


if __name__ == "__main__":
    unittest.main()
