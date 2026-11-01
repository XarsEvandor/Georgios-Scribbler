"""The installed app: runs the companion in the background with a tray icon instead of a console.

    scribbler-app               start (or, if already running, open the companion's page)
    scribbler-app --background  start quietly; used when Windows starts
"""
from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

from . import __version__, onboarding
from .config import Config, contain_caches

log = logging.getLogger(__name__)
TITLE = "Georgios Scribbler"


def message_box(text: str) -> None:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, TITLE, 0x40)
    else:
        print(text, file=sys.stderr)


def probe(port: int) -> str:
    """'ours' if a companion answers on the port, 'busy' if something else holds it, 'free' otherwise."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as res:
            if b"georgios-scribbler" in res.read():
                return "ours"
    except Exception:
        pass
    with socket.socket() as s:
        s.settimeout(1)
        return "busy" if s.connect_ex(("127.0.0.1", port)) == 0 else "free"


def build_icon(config: Config, url: str, quit_app):
    import pystray
    from PIL import Image

    def toggle_autostart(_icon, _item):
        try:
            onboarding.set_autostart(not onboarding.get_autostart())
        except Exception as exc:
            message_box(str(exc))

    menu = pystray.Menu(
        pystray.MenuItem("Open Georgios Scribbler", lambda: webbrowser.open(url), default=True),
        pystray.MenuItem("Start with Windows", toggle_autostart,
                         checked=lambda _item: bool(onboarding.get_autostart()), visible=sys.platform == "win32"),
        pystray.MenuItem("Open data folder", lambda: onboarding.open_path(config.data_dir)),
        pystray.MenuItem("Open log", lambda: onboarding.open_path(config.data_dir / "companion.log")),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", lambda: quit_app()),
    )
    image = Image.open(Path(__file__).parent / "static" / "icon.png")
    return pystray.Icon("georgios-scribbler", image, f"{TITLE} {__version__}", menu)


def main() -> None:
    # A windowless Python has no console; give stray prints somewhere to go.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

    ap = argparse.ArgumentParser(prog="scribbler-app")
    ap.add_argument("--data-dir", default=None)
    ap.add_argument("--background", action="store_true", help="start without opening the page")
    args = ap.parse_args()

    config = Config(args.data_dir)
    contain_caches(config.data_dir)
    from .__main__ import make_server, setup_logging
    setup_logging(config, console=False)
    port = int(config.get("server", "port"))
    url = f"http://127.0.0.1:{port}/"

    state = probe(port)
    if state == "ours":
        if not args.background:
            webbrowser.open(url)
        return
    if state == "busy":
        message_box(f"Another program is using port {port}, so Georgios Scribbler can't start.\n\n"
                    f"Close that program, or change \"port\" in {config.path}.")
        return

    server = make_server(config)
    icon = build_icon(config, url, lambda: setattr(server, "should_exit", True))
    threading.Thread(target=icon.run, name="tray", daemon=True).start()
    if not args.background:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    log.info("companion %s started from the tray on %s", __version__, url)
    try:
        server.run()
    except SystemExit:
        message_box(f"Georgios Scribbler couldn't start. See the log in {config.data_dir}.")
    finally:
        icon.stop()


if __name__ == "__main__":
    main()
