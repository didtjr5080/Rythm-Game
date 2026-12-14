import argparse
import os
from pathlib import Path

from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QFont, QFontDatabase

from .gui import LOCAL, Window


def main():
    parser = argparse.ArgumentParser(description="MyoSync Data Collector")
    parser.add_argument("--mode", choices=("oymotion", "hardware", "synthetic", "replay"), default="oymotion")
    parser.add_argument("--port", default="")
    parser.add_argument("--replay-zip", type=Path)
    args = parser.parse_args()
    archive = args.replay_zip.resolve() if args.replay_zip else None
    # The proprietary SDK writes diagnostic files relative to the process.
    LOCAL.mkdir(parents=True, exist_ok=True)
    os.chdir(LOCAL)
    app = QApplication([])
    system_font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/malgun.ttf"
    font_id = QFontDatabase.addApplicationFont(str(system_font)) if system_font.is_file() else -1
    if font_id >= 0:
        app.setFont(QFont(QFontDatabase.applicationFontFamilies(font_id)[0], 10))
    window = Window(archive, args.mode, args.port)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
