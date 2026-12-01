# Persoonlijke gastpagina's

Lokale tool om per daggastengroep (`daggasten.txt`, één groep per regel, namen
gescheiden door `&`) de foto's te vinden waar ze op staan, en daarvan een
persoonlijke pagina met een geheime link te bouwen: `https://<site>/g/<code>/`.

Alles draait op je eigen computer. Er gaat niets naar een clouddienst.

**Stap voor stap:** zie [HANDLEIDING.md](HANDLEIDING.md), van de tool starten tot publiceren en controleren.

## Starten

Nodig: Python 3.10+ met `numpy`, `onnxruntime` en `Pillow`
(`python -m pip install numpy onnxruntime pillow`).

De modellen staan in `tools\gastpaginas\.local\models\`: `det_10g.onnx` (SCRFD,
detectie) en `w600k_r50.onnx` (ArcFace, herkenning) uit
[buffalo_l.zip](https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip)
van InsightFace. Die modellen zijn alleen vrij te gebruiken voor niet-commercieel gebruik.

```powershell
python tools\gastpaginas\app.py
```

Open daarna http://127.0.0.1:8766. De tool luistert alleen op localhost; deel hem
niet via een proxy of tunnel. Stoppen gaat met Ctrl+C.

## Werkwijze

0. **Scannen.** De knop bovenin scant nieuwe of gewijzigde foto's uit
   `assets\fotos_om_te_delen` (ongeveer 1,3 foto per seconde op de CPU). Je kunt
   ook `python tools\gastpaginas\app.py scan` gebruiken. Een nieuwe scan doet
   alleen wat nog niet gedaan is.
1. **Wie is dit?** Gezichten die op elkaar lijken staan in groepjes. Klik eerst
   op losse gezichten die er niet bij horen, zodat ze worden overgeslagen. Kies
   daarna de persoon. Kent de tool al gezichten van iemand, dan verschijnt
   *Ja, Piet Jansen (63%)* als snelle keuze. Mathijs en Chantal staan ook in
   de lijst, zodat hun vele gezichten snel uit de weg zijn. Kies *Niemand van de
   lijst* voor avondgasten, de fotograaf enzovoort.
2. **Per persoon.** Hier staan alle nog niet ingedeelde gezichten, gesorteerd op
   gelijkenis met wat al bevestigd is (de beste per foto). Voorstellen vanaf 40%
   staan al aangevinkt. Met *Opslaan en volgende* wordt aangevinkt "wel deze
   persoon" en niet aangevinkt "niet deze persoon". Dan komt de volgende reeks.
   Ga door tot er niets bruikbaars meer verschijnt. Met ⤢ zie je de hele foto,
   met de herkende namen erin.
   Heeft iemand nog geen enkel gezicht? Dan toont *Per persoon* de onbekende
   gezichten die het vaakst samen met de groepsgenoten op de foto staan.
   Ook gezichten die op *Niemand van de lijst* staan, worden daarbij getoond.
   Kies *Dit is …* of *Niet …*.
3. **Foto's per groep.** Controleer per groep wat er op hun pagina komt. Klik op
   een foto om hem eraf te halen of er weer op te zetten. Via *Foto's handmatig
   toevoegen* kun je per map ook foto's toevoegen zonder herkend gezicht, zoals
   foto's van de rug of van een detail.
4. **Publiceren.** *Pagina's bouwen* maakt `g/` in de hoofdmap van de repository:
   - `g/<code>/index.html` per groep;
   - per foto, met een onraadbare bestandsnaam en zonder EXIF (`VARIANTS` in `gasten.py`):
     - `g/_/f/<hash>.jpg`: 4000 px, JPEG-kwaliteit 92, om op te slaan en af te drukken;
     - `<hash>-v.webp`: 2000 px, voor de fotoviewer;
     - `<hash>.webp`: 720 px, voor de galerij.
   - `g/_/gast.css` en `g/_/gast.js`.

   Met **Bekijk** open je een gebouwde pagina lokaal, op
   `http://127.0.0.1:8766/g/<code>/`. Je ziet dan precies wat de gast straks ziet.
   Wijzigingen zijn pas zichtbaar na opnieuw bouwen.
   Alle links staan in de tabel en in `tools\gastpaginas\.local\links.txt`.
   Ook `python tools\gastpaginas\app.py build` bouwt de pagina's.
   Er kan maar één bouw tegelijk lopen (`g/.bouwen.lock`). Een volledige bouw van
   ongeveer 450 foto's duurt zo'n 20 minuten. Daarna worden alleen nieuwe foto's verwerkt.

De code per groep wordt één keer gemaakt en blijft daarna gelijk, ook als je
opnieuw bouwt. Staat een groep nog zonder foto's, dan meldt de pagina dat de
foto's binnenkort volgen.

## De gastpagina

- Begroeting met voornamen ("Lieve Piet & Marie"), met *jullie* of *je* afhankelijk van de groep.
- Foto's per onderdeel van de dag. De onderdelen en hun volgorde staan in `SECTIONS` in `gasten.py`.
- Klik op een foto voor de fotoviewer, met pijltjestoetsen, vegen, *Opslaan* en *Sluiten*.
- *Download alle foto's* haalt de foto's op en maakt in de browser een zip-bestand. Op de server staat dus geen zip.
- Onderaan *Heb je jezelf al gespot?* met de brillenvideo (`VIDEO` in `gasten.py`, nu `assets/feest_video.mp4`). De video wordt met een onraadbare naam in `g/_/f/` gezet. Op de hoofdsite staat hij achter het wachtwoord; hier is de geheime link genoeg. Ontbreekt het bestand, dan valt het blok weg.
- `noindex` en `no-referrer`, zodat de geheime link niet via zoekmachines of andere sites uitlekt.

De opmaak staat in `site/` (`pagina.html`, `gast.css`, `gast.js`).

## Opslag en privacy

Alles wat de tool maakt, staat in `tools\gastpaginas\.local\` (in `.gitignore`):

| Bestand | Inhoud |
| --- | --- |
| `faces.json`, `embeddings.npy` | gevonden gezichten en hun vectoren (biometrische gegevens) |
| `crops\` | uitsneden van gezichten |
| `thumbs\` | miniaturen voor de interface |
| `selectie.json` | wie-is-wie, handmatige correcties, de codes per groep en het geheime zout voor bestandsnamen |
| `links.txt` | alle persoonlijke links |

Bewaar `selectie.json` goed. Zonder dat bestand krijgen alle groepen nieuwe links.
`g/`, `daggasten.txt` en `assets/fotos_om_te_delen/` staan ook in `.gitignore`.
Zet ze niet op GitHub. Verwijder `.local\` als je de gezichtsgegevens niet meer nodig hebt.

## Publiceren op de server

De gastpagina's staan bewust buiten de Docker-image, in `/var/www/trouwen-gasten/`
op de host. De host-nginx serveert ze via `deploy/nginx-gasten.conf`.

Eenmalig:

```powershell
ssh root@95.216.174.120 'mkdir -p /var/www/trouwen-gasten && chmod 755 /var/www/trouwen-gasten'
scp deploy/nginx-gasten.conf root@95.216.174.120:/home/dokku/trouwen/nginx.conf.d/gasten.conf
ssh root@95.216.174.120 'nginx -t && systemctl reload nginx'
```

Deze eenmalige stappen zijn al uitgevoerd. Na elke bouw:

```powershell
python tools\gastpaginas\app.py status
python tools\gastpaginas\app.py publish
```

`publish` weigert als de pagina's achterlopen op de tool. Het stuurt `g/` (zonder
`.gastpagina` en `.bouwen.lock`) als tar-stroom via ssh naar `/var/www/trouwen-gasten.nieuw`,
wisselt die in één keer om met de live map en bewaart de vorige versie als
`/var/www/trouwen-gasten.vorige`. Daarna vergelijkt het alle bestanden met de server en
haalt het elke pagina live op. Verwijderde foto's verdwijnen zo ook van de server.
`https://<site>/g/` en `https://<site>/g/_/f/` moeten een 403 geven, geen bestandslijst.
Server en map staan bovenin `publish.py`.

## Tests

```powershell
python -m unittest discover -s tools\gastpaginas -p "test_*.py" -v
```
