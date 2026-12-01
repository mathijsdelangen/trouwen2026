# Handleiding gastpagina's

Deze handleiding beschrijft stap voor stap hoe je de foto's per daggastengroep uitzoekt en
de persoonlijke pagina's online zet. Achtergrond en techniek staan in [README.md](README.md).

Typ de opdrachten in **PowerShell**, vanuit de projectmap `C:\repos\trouwen2`.

## In het kort

1. Start de tool: `python tools\gastpaginas\app.py`. Open daarna http://127.0.0.1:8766.
2. Zijn er nieuwe foto's? Klik dan bovenin op **Scan … foto's**.
3. Wijs bij **1. Wie is dit?** en **2. Per persoon** de gezichten aan de juiste mensen toe.
4. Controleer bij **3. Foto's per groep** de foto's per groep. Een klik op een foto wordt meteen opgeslagen.
5. Klik bij **4. Publiceren** op **Pagina's bouwen** en daarna op **Bekijk** om de pagina's te controleren.
6. Kijk wat er nog moet gebeuren: `python tools\gastpaginas\app.py status`.
7. Zet de pagina's online: `python tools\gastpaginas\app.py publish`.
8. Maak eventueel de WhatsApp-berichten opnieuw: `python tools\gastpaginas\app.py berichten`.

Hieronder staat elke stap uitgebreider.

---

## 1. De tool starten en stoppen

```powershell
python tools\gastpaginas\app.py
```

Open daarna **http://127.0.0.1:8766** in je browser. De tool draait alleen op je eigen
computer en is niet via internet bereikbaar.

- **Stoppen:** druk op Ctrl+C in het PowerShell-venster waarin de tool draait.
- **Herstarten:** stop de tool en start hem opnieuw met dezelfde opdracht. Doe dit altijd
  nadat de code is bijgewerkt, bijvoorbeeld na een `git pull` of na een wijziging door Claude.
  Een tool die al openstond, draait nog de oude code.
- **Na herstarten:** vernieuw ook het browsertabblad met F5. Een tabblad van vóór de
  herstart kan niets meer opslaan; je krijgt dan een rode melding bovenaan de pagina.

## 2. Nieuwe foto's of nieuwe gasten

- **Nieuwe foto's** zet je in `assets\fotos_om_te_delen\` in de passende map. Bovenin de tool
  verschijnt dan de knop **Scan N foto's**. Klik erop. Het scannen gaat met ongeveer
  1 à 2 foto's per seconde en hoeft maar één keer per foto.
- **Nieuwe gasten** voeg je toe in `daggasten.txt`, met één groep per regel en de namen
  gescheiden door `&`. Vernieuw daarna de tool in de browser met F5.
  - Een nieuwe regel krijgt bij de volgende bouw een eigen link.
  - Pas je een bestaande regel aan, dan krijgt die groep een **nieuwe link** en vervallen de
    handmatige fotocorrecties van die groep. Doe dat dus niet meer als de links al verstuurd zijn.
  - Verander geen namen van mensen die je al hebt ingedeeld. Hun gezichten hangen aan de
    volledige naam.

## 3. Mensen herkennen

**1. Wie is dit?** toont groepjes gezichten die op elkaar lijken.

- Klik eerst op losse gezichten die er niet bij horen. Die worden grijs en overgeslagen.
- Kies daarna de persoon, of klik op **Ja, <naam>** als de tool al een goede gok doet.
- Kies **Niemand van de lijst** voor avondgasten, de fotograaf enzovoort.
- Met ⤢ zie je de hele foto, met de namen die al herkend zijn.

**2. Per persoon** zoekt de rest van de foto's van één persoon.

- De gezichten staan op volgorde van gelijkenis. Voorstellen vanaf 40% zijn al aangevinkt.
- Vink uit wat niet klopt en klik op **Opslaan en volgende**. Aangevinkt betekent "is deze
  persoon", niet aangevinkt betekent "is niet deze persoon".
- Ga door tot er niets bruikbaars meer verschijnt.
- Heeft iemand nog geen enkel gezicht? Dan zie je **Staat vaak samen op de foto met …**:
  onbekende gezichten die vaak samen met de groepsgenoten op de foto staan.
- Een vergissing herstel je onder **Bevestigd** met het **×**.

Alles wordt meteen opgeslagen. Er is geen aparte opslaan-knop.

## 4. Foto's per groep controleren

Kies bij **3. Foto's per groep** links een groep.

- Groen met ✓ betekent dat de foto op de pagina komt. Grijs met + betekent dat hij er niet op komt.
- **Klik op een foto** om hem aan of uit te zetten. Dat wordt meteen opgeslagen.
- Uitzetten geldt **alleen voor deze groep**. Staat de foto ook bij een andere groep en moet
  hij daar ook weg, zet hem daar dan ook uit.
- Via **Foto's handmatig toevoegen** kies je foto's waarop niemand herkend is, bijvoorbeeld
  van de rug of van een detail.
- Mis je een foto van iemand? Zoek hem op via *Foto's handmatig toevoegen* en zet hem aan.
  Of kijk bij *Per persoon* of het gezicht nog als voorstel tussen de anderen staat.

## 5. Pagina's bouwen en bekijken

Klik bij **4. Publiceren** op **Pagina's bouwen**. Dit kan ook vanuit PowerShell:

```powershell
python tools\gastpaginas\app.py build
```

- Alleen nieuwe foto's worden verkleind. Meestal duurt het een paar seconden, bij veel nieuwe
  foto's een paar minuten.
- Er kan maar één bouw tegelijk lopen. Krijg je "Er wordt al gebouwd", wacht dan even.
- Daarna klik je per groep op **Bekijk**. Je ziet de pagina dan precies zoals de gast hem straks ziet.
- De pagina's staan nu alleen nog op je eigen computer, in de map `g\`. Gasten zien nog niets.

## 6. Controleren wat er nog moet gebeuren

```powershell
python tools\gastpaginas\app.py status
```

Dit controleert drie dingen, in volgorde:

1. **Scannen**: zijn er foto's die nog niet gescand zijn?
2. **Pagina's bouwen**: kloppen de gebouwde pagina's met wat je in de tool hebt aangevinkt?
   Zo niet, dan zie je per groep het verschil, bijvoorbeeld
   `Piet & Marie: gebouwd 80, in de tool 79 (+0 / -1)`. Klik dan op **Pagina's bouwen**.
3. **Server**: staat precies deze versie online? Dit vergelijkt alle bestanden met de server en
   haalt elke pagina live op.

Staat er onderaan **Alles is bijgewerkt en gepubliceerd.**, dan is er niets meer te doen.
Anders staat er wat je nog moet doen.

## 7. Publiceren

```powershell
python tools\gastpaginas\app.py publish
```

- Publiceren weigert als de pagina's achterlopen op de tool. Bouw dan eerst.
- De nieuwe versie wordt eerst in een aparte map op de server gezet en daarna in één keer
  omgewisseld. Gasten zien dus nooit een half-geüploade pagina.
- Daarna controleert de opdracht zelf dat de server gelijk is aan `g\` en dat alle pagina's
  live zijn bijgewerkt. Het uploaden duurt ongeveer een halve minuut.
- De vorige versie blijft op de server staan als `/var/www/trouwen-gasten.vorige`.

**Terug naar de vorige versie**, als er iets mis is met de nieuwe:

```powershell
ssh root@95.216.174.120 "cd /var/www && mv trouwen-gasten trouwen-gasten.fout && mv trouwen-gasten.vorige trouwen-gasten"
```

Hiervoor heb je SSH-toegang tot de server nodig, met je eigen sleutel.

## 8. WhatsApp-berichten

```powershell
python tools\gastpaginas\app.py berichten
```

Dit maakt `tools\gastpaginas\.local\whatsapp-berichten.txt`, met per groep een kort bericht
met de link en het actuele aantal foto's. Eigen aanpassingen in dat bestand worden dan
**overschreven**. Kopieer een bericht dus pas als het definitief is.

Stuur een link alleen naar de groep zelf. Wie de link heeft, kan de pagina zien.

---

## Problemen

| Wat je ziet | Oplossing |
| --- | --- |
| Je klikt, maar er verandert niets | Kijk bovenaan de pagina of er een rode melding staat. Vernieuw met F5. Helpt dat niet, herstart dan de tool. |
| Nieuwe gezichten of knoppen ontbreken | De tool draait nog de oude code. Herstart hem. |
| "Er wordt al gebouwd" | Wacht tot de andere bouw klaar is. Weet je zeker dat er niets loopt, verwijder dan `g\.bouwen.lock`. |
| Een gast mist een foto | De foto staat bij geen enkele groep, of het gezicht is niet gevonden. Voeg hem toe via *Foto's handmatig toevoegen*. |
| `status` zegt dat de server anders is | Publiceer met `publish`. |
| `publish` of `status` kan de server niet bereiken | Controleer je internetverbinding en of `ssh root@95.216.174.120` werkt. |

## Wat je goed moet bewaren

`tools\gastpaginas\.local\selectie.json` bevat wie-is-wie, je correcties en de **geheime
codes van alle links**. Zonder dat bestand krijgen alle groepen nieuwe links. Maak er af en
toe een kopie van. Zet het nooit op GitHub. De map `.local` staat daarom in `.gitignore`.
