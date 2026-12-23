"""The Lite pages of a package, from its ZIP or its folder. GPL-2.0-or-later."""
import contextlib
import re
import tempfile
from pathlib import Path
from zipfile import ZipFile


@contextlib.contextmanager
def lite_pages(package):
    """The folder with the pages; a ZIP is unpacked for as long as it is used."""
    package = Path(package)
    if package.is_dir():
        yield package.resolve()
        return
    with tempfile.TemporaryDirectory(prefix="emu-lite-pages-") as scratch, ZipFile(package) as bundle:
        for member in bundle.namelist():
            if re.fullmatch(r"[\w+-]+\.html", member):
                (Path(scratch) / member).write_bytes(bundle.read(member))
        yield Path(scratch)
