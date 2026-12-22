from pathlib import Path
from tempfile import NamedTemporaryFile


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as handle:
        handle.write(data)
        handle.close()
        temporary = Path(handle.name)
        temporary.replace(path)
