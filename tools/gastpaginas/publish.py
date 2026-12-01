"""Controleren en publiceren van de gebouwde gastpagina's (map g/).

Alles wat de server raakt, gaat via ssh naar SERVER. Publiceren zet de nieuwe
versie eerst in een aparte map en wisselt dan in één keer om; de vorige versie
blijft als <REMOTE>.vorige staan.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import subprocess
import tarfile
import urllib.error
import urllib.request
from pathlib import Path

from gasten import MARKER, OUTPUT, RENDER_VERSION, Curator

SERVER = "root@95.216.174.120"
REMOTE = "/var/www/trouwen-gasten"
SKIP = {MARKER, ".bouwen.lock"}
MEDIA_RE = re.compile(r"_/f/([0-9a-f]{32}(?:-v)?\.(?:jpg|webp|mp4))")


def ssh(command: str, data: bytes | None = None) -> str:
    result = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", SERVER, command],
                            input=data, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"ssh mislukt: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout.decode(errors="replace")


def photo_name(curator: Curator, path: str) -> str:
    stat = (curator.source / path).stat()
    key = f"{path}|{stat.st_size}|{stat.st_mtime_ns}|{RENDER_VERSION}".encode()
    return hmac.new(curator.selection.data["salt"].encode(), key, hashlib.sha256).hexdigest()[:32]


def local_status(curator: Curator, output: Path = OUTPUT) -> dict:
    """Klopt de map g/ met de selectie in de tool, en is hij compleet?"""
    by_person = curator.person_photos()
    outdated, pages, referenced = [], [], set()
    for party in curator.parties():
        page = output / curator.selection.token(party) / "index.html"
        wanted = {photo_name(curator, p["path"]) for p in curator.party_photos(party, by_person) if p["included"]}
        html = page.read_text(encoding="utf-8") if page.is_file() else ""
        built = set(re.findall(r"_/f/([0-9a-f]{32})\.jpg", html))
        referenced |= set(MEDIA_RE.findall(html))
        pages.append({"names": party.names, "count": len(built), "token": curator.selection.token(party)})
        if not html or wanted != built:
            outdated.append(f"{party.names}: gebouwd {len(built)}, in de tool {len(wanted)} "
                            f"(+{len(wanted - built)} / -{len(built - wanted)})")
    pool = output / "_" / "f"
    files = {f.name for f in pool.iterdir()} if pool.is_dir() else set()
    return {"pages": pages, "outdated": outdated, "missing": sorted(referenced - files),
            "building": (output / ".bouwen.lock").exists(),
            "scan": len(curator.index.pending(curator.photos())) + len(curator.index.outdated(curator.photos()))}


def local_files(output: Path = OUTPUT) -> dict[str, int]:
    return {f.relative_to(output).as_posix(): f.stat().st_size
            for f in output.rglob("*") if f.is_file() and f.name not in SKIP}


def server_files(remote: str = REMOTE) -> dict[str, int]:
    listing = ssh(f"cd {remote} && find . -type f -printf '%P %s\\n'")
    return {name: int(size) for name, size in (line.rsplit(" ", 1) for line in listing.splitlines() if line)}


def live_differences(curator: Curator, output: Path = OUTPUT) -> list[str]:
    """Pagina's, css en js die live anders zijn dan lokaal (byte voor byte)."""
    base = curator.selection.data["base_url"]
    checks = [(p.names, f"{base}/g/{curator.selection.token(p)}/", output / curator.selection.token(p) / "index.html")
              for p in curator.parties()]
    checks += [(name, f"{base}/g/_/{name}", output / "_" / name) for name in ("gast.css", "gast.js")]
    different = []
    for label, url, path in checks:
        try:
            live = urllib.request.urlopen(url, timeout=30).read()
        except (urllib.error.URLError, OSError) as error:
            different.append(f"{label}: niet bereikbaar ({error})")
            continue
        if live != path.read_bytes():
            different.append(f"{label}: live anders dan lokaal")
    return different


def status(curator: Curator) -> int:
    """Print een overzicht; geeft 0 terug als alles bijgewerkt en gepubliceerd is."""
    local = local_status(curator)
    todo = 0
    print("1. Scannen")
    if local["scan"]:
        todo += 1
        print(f"   {local['scan']} foto's nog niet (helemaal) gescand. Klik in de tool op 'Scan ...'.")
    else:
        print("   Alle foto's zijn gescand.")
    print("2. Pagina's bouwen")
    if local["building"]:
        todo += 1
        print("   Er wordt nu gebouwd (g/.bouwen.lock). Wacht tot dat klaar is.")
    if local["outdated"]:
        todo += 1
        print("   Deze pagina's lopen achter op de tool. Klik op 'Pagina's bouwen':")
        for line in local["outdated"]:
            print(f"     - {line}")
    if local["missing"]:
        todo += 1
        print(f"   {len(local['missing'])} bestanden ontbreken in g/_/f. Bouw opnieuw.")
    if not (local["building"] or local["outdated"] or local["missing"]):
        print(f"   Alle {len(local['pages'])} pagina's kloppen met de tool.")
    print("3. Server")
    try:
        mine, theirs = local_files(), server_files()
        changed = sorted(n for n in mine if theirs.get(n) != mine[n])
        extra = sorted(n for n in theirs if n not in mine)
        live = live_differences(curator)
    except RuntimeError as error:
        print(f"   Kon de server niet controleren: {error}")
        return 1
    if changed or extra or live:
        todo += 1
        print(f"   Niet gelijk aan de server: {len(changed)} nieuw/gewijzigd, {len(extra)} te veel op de server, "
              f"{len(live)} pagina's live anders. Publiceer met: python tools\\gastpaginas\\app.py publish")
    else:
        print(f"   De server is gelijk aan g/ ({len(mine)} bestanden) en alle pagina's zijn live bijgewerkt.")
    print("\nAlles is bijgewerkt en gepubliceerd." if not todo else f"\n{todo} punt(en) hierboven nog te doen.")
    return 1 if todo else 0


def upload(remote: str, output: Path = OUTPUT) -> None:
    """Stuur g/ als tar-stroom naar <remote>.nieuw en wissel om met <remote>."""
    ssh(f"rm -rf {remote}.nieuw && mkdir -p {remote}.nieuw")
    proc = subprocess.Popen(["ssh", "-o", "BatchMode=yes", SERVER,
                             f"set -e; tar -xf - -C {remote}.nieuw --no-same-owner; "
                             f"chown -R root:root {remote}.nieuw; chmod -R u=rwX,go=rX {remote}.nieuw"],
                            stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    files = sorted(f for f in output.rglob("*") if f.is_file() and f.name not in SKIP)
    with tarfile.open(fileobj=proc.stdin, mode="w|") as tar:
        for count, file in enumerate(files, 1):
            info = tar.gettarinfo(str(file), arcname=file.relative_to(output).as_posix())
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mode = 0o644
            with file.open("rb") as handle:
                tar.addfile(info, handle)
            print(f"\r   {count}/{len(files)} bestanden verstuurd", end="", flush=True)
    print()
    proc.stdin.close()
    if proc.wait():
        raise RuntimeError(f"uploaden mislukt: {proc.stderr.read().decode(errors='replace').strip()}")
    ssh(f"set -e; cd $(dirname {remote}); name=$(basename {remote}); rm -rf $name.vorige; "
        f"if [ -d $name ]; then mv $name $name.vorige; fi; mv $name.nieuw $name")


def publish(curator: Curator, remote: str = REMOTE, verify: bool = True, output: Path = OUTPUT) -> int:
    local = local_status(curator, output)
    if local["building"]:
        print("Er wordt nog gebouwd. Wacht tot dat klaar is.")
        return 1
    if local["outdated"] or local["missing"]:
        print("De pagina's lopen achter op de tool. Klik eerst op 'Pagina's bouwen'.")
        for line in local["outdated"]:
            print(f"  - {line}")
        return 1
    print(f"Uploaden naar {SERVER}:{remote} ...")
    upload(remote, output)
    mine, theirs = local_files(output), server_files(remote)
    if mine != theirs:
        print(f"Let op: server wijkt af na uploaden ({len(set(mine) ^ set(theirs))} bestanden).")
        return 1
    print(f"Omgewisseld: {len(mine)} bestanden. De vorige versie staat in {remote}.vorige.")
    if verify:
        live = live_differences(curator, output)
        if live:
            print("Live wijkt af:")
            for line in live:
                print(f"  - {line}")
            return 1
        print(f"Live gecontroleerd: alle {len(local['pages'])} pagina's zijn bijgewerkt.")
    return 0


def messages(curator: Curator) -> Path:
    """WhatsApp-berichten per groep, met de actuele links en aantallen."""
    by_person = curator.person_photos()
    base = curator.selection.data["base_url"]
    blocks = []
    for party in curator.parties():
        firsts = [p.first for p in party.people]
        names = firsts[0] if len(firsts) == 1 else ", ".join(firsts[:-1]) + " en " + firsts[-1]
        count = sum(1 for p in curator.party_photos(party, by_person) if p["included"])
        photos = "de foto" if count == 1 else f"alle {count} foto's"
        url = f"{base}/g/{curator.selection.token(party)}/"
        if len(firsts) > 1:
            body = (f"Wat fijn dat jullie erbij waren op onze bruiloft! 💛 We hebben een persoonlijke pagina "
                    f"gemaakt met {photos} waar jullie op staan. Jullie kunnen ze daar allemaal downloaden. "
                    "Kijken jullie ook even of jullie jezelf spotten in de brillenvideo? 😎")
            end = "Deze link is alleen voor jullie, dus deel hem liever niet verder."
        else:
            body = (f"Wat fijn dat je erbij was op onze bruiloft! 💛 We hebben een persoonlijke pagina "
                    f"gemaakt met {photos} waar je op staat. Je kunt ze daar allemaal downloaden. "
                    "Kijk ook even of je jezelf spot in de brillenvideo 😎")
            end = "Deze link is alleen voor jou, dus deel hem liever niet verder."
        blocks.append(f"===== {party.names} =====\nLieve {names},\n\n{body}\n\n{url}\n\n{end}\n\n"
                      "Liefs, Mathijs & Chantal\n")
    out = curator.data_dir / "whatsapp-berichten.txt"
    out.write_text("\n".join(blocks), encoding="utf-8")
    return out
