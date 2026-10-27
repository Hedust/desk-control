# Project profile (used by the triage router — edit freely)

- **Type:** script/automation (Windows desktop utility)
- **Stack:** Python 3.12 + bleak (BLE) + pywebview UI + pystray tray icon
- **Phase:** prototype
- **Existing conventions:** none
- **Testing:** minimal — personal tool; only protocol encoding/decoding and stats logic are worth a test
- **Run / UI:** `python -m desk` (desktop window, no web URL)
- **Preferred frameworks:** none
- **Notes:** Controls a LINAK desk (panel DPG1I002-00, "Desk Control" BLE protocol) over Bluetooth.
