"""Отделить копии от имён и разметки. Здесь нет кода извлечения."""

from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile


def send(n, data):
    if not 0 < len(data) <= 32 * 1024**2:
        raise ValueError
    path = Path("/blind") / (sha256(data).hexdigest() + "-" + str(n) + ".pdf")
    path.write_bytes(data)


for n, path in enumerate(sorted(Path("/old/pdf").glob("*.pdf"))):
    send(n, path.read_bytes())
with ZipFile("/input/late.zip") as second:
    for n in range(150):
        send(151 + n, second.read(f"{n}.pdf"))
