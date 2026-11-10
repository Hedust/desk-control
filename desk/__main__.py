import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler

from .settings import DATA_DIR


def main() -> None:
    parser = argparse.ArgumentParser(prog="desk", description="LINAK asztal vezérlő")
    parser.add_argument("--minimized", action="store_true", help="indítás a tálcán, ablak nélkül")
    args = parser.parse_args()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handlers = [RotatingFileHandler(DATA_DIR / "desk.log", maxBytes=1_000_000, backupCount=1, encoding="utf-8")]
    if sys.stderr:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s", handlers=handlers)

    from .app import DeskApp, already_running

    logging.info("Desk Control starting")

    if already_running():
        logging.info("already running, exiting")
        return

    from . import autostart

    if autostart.is_enabled():
        autostart.set_enabled(True)  # point the Run entry at whichever build (exe / script) is running now
    DeskApp(start_hidden=args.minimized).run()


if __name__ == "__main__":
    main()
