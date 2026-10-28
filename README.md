# Desk Control: LINAK asztal és UREVO sétapad vezérlő Windowsra

Bluetooth-os vezérlő LINAK DPG panelhez (pl. DPG1I002), a LINAK telefonos appja helyett,
és UREVO sétapadhoz (SpaceWalk E4W / `URTM026`, szabványos FTMS protokoll).

## Indítás

A legegyszerűbb a kész exe: `dist\DeskControl.exe` (nem kell hozzá Python).

Fejlesztéshez forrásból:

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\pythonw run_desk.pyw
```

## Exe újraépítése

```
.venv\Scripts\pip install pyinstaller
powershell -File tools\build_exe.ps1
```

## Első csatlakozás

1. Zárd be a telefonos appot, mert az lefoglalja az asztalt.
2. Tartsd nyomva a panel Bluetooth-gombját, amíg villogni nem kezd.
3. Az appban: **Asztal keresése**, majd válaszd ki a „Desk ….” eszközt. Az app ekkor párosítja a Windowszal.

## Használat

- **Fel / Le**: lenyomva tartva mozog (billentyűzeten: ↑ / ↓), elengedésre megáll.
- **1 / 2**: ülő / álló magasság. A mentés ikonnal az aktuális magasságot mented el a presetbe.
- **Space**: megállítás.
- A bezárás gomb a tálcára rakja az appot. Onnan is kiválaszthatod az ülő vagy az álló magasságot, és ott van a Kilépés is.
- **Statisztika**: 95 cm felett állásnak, alatta ülésnek számít. Csak az az idő számít bele, amikor használod a gépet (5 perc tétlenség után megáll a számlálás). Séta közben a tétlenség nem számít.

## Sétapad (Sétapad fül)

Első csatlakozás: kapcsold ki a telefon Bluetooth-ját, kapcsold ki-be a sétapadot (bekapcsolás után csak pár pillanatig látható), majd **Sétapad keresése**.

- **Indítás** (Enter): a sétapad saját 3-2-1 visszaszámlálása után indul, majd felgyorsít a célsebességre.
- **Célsebesség**: −/+ (↑ / ↓, 0,1 km/h lépés) vagy a gyorsgombok. Menet közben azonnal érvényes; az app a gép által jelentett sebességgel ellenőrzi, és szükség esetén újraküldi.
- **STOP** (Space vagy Esc): mindig működik. A tálcamenüből is indítható / leállítható.
- **Élő adatok**: sebesség, idő, táv, lépés, kalória, közvetlenül a sétapadtól. A távirányítós indítást / leállítást és sebességváltást is látja.
- **Protokoll:** a sétapad gyártói csatornáját használja (`FFF0`, lásd `desk/pad_protocol.py`). A szabványos FTMS-en ez a modell menet közben nem küld adatot.

Beállítások és statisztika helye: `%APPDATA%\LinakDesk\` (`settings.json`, `stats.json`, `desk.log`).
Ha a kiírt magasság eltér a valóságostól, írd be a `settings.json`-ba a `base_height_mm` értékét (az asztal legalsó magassága mm-ben).
