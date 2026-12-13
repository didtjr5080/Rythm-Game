"""공식 PINCH ZIP 다운로드와 무결성 확인."""
import argparse
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile
import time
from urllib.request import urlopen
from zipfile import ZipFile

from .core import digest

URL = "https://zenodo.org/records/3194792/files/Pinch.zip?download=1"
MD5 = "57b8002da1bfffabc60cfda47f67fe29"
SHA256 = "e586490e5e1b4e6b49e4699431d989311384ebd9fd3e09a8094380741729c9a1"


def verify(path):
    if digest(path, "md5") != MD5 or digest(path) != SHA256:
        raise ValueError("공식 PINCH ZIP 체크섬 불일치")
    with ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError("PINCH ZIP CRC 오류")


def download(path):
    path = Path(path)
    if path.exists():
        verify(path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(3):
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
        try:
            with urlopen(URL, timeout=30) as response, temporary.open("wb") as stream:
                shutil.copyfileobj(response, stream)
            verify(temporary)
            temporary.replace(path)
            return
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
        finally:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    download(args.path)
    print(f"검증 완료 {args.path} SHA-256 {digest(args.path)}")
