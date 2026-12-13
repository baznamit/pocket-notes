"""Install the reviewed age release after verifying its upstream checksum."""

import argparse
import hashlib
import io
import os
import tarfile
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath

AGE_VERSION = "1.4.0"
AGE_ARCHIVE_SHA256 = "63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd"
AGE_ARCHIVE_URL = (
    "https://github.com/FiloSottile/age/releases/download/v1.4.0/"
    "age-v1.4.0-linux-amd64.tar.gz"
)
AGE_BINARIES = {"age", "age-keygen"}


def install_age(destination):
    destination = Path(destination).expanduser()
    destination.mkdir(parents=True, exist_ok=True)

    with urllib.request.urlopen(AGE_ARCHIVE_URL, timeout=60) as response:
        archive_bytes = response.read()
    if hashlib.sha256(archive_bytes).hexdigest() != AGE_ARCHIVE_SHA256:
        raise RuntimeError(f"age v{AGE_VERSION} archive checksum verification failed.")

    binaries = {}
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as archive:
        for member in archive.getmembers():
            name = PurePosixPath(member.name).name
            if name in AGE_BINARIES and member.isfile():
                source = archive.extractfile(member)
                if source is None or name in binaries:
                    raise RuntimeError("age archive has an invalid binary layout.")
                binaries[name] = source.read()
    if set(binaries) != AGE_BINARIES:
        raise RuntimeError("age archive is missing required binaries.")

    staged = []
    try:
        for name, contents in binaries.items():
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=f".{name}-", dir=destination, delete=False
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                temporary_file.write(contents)
            staged.append((temporary_path, destination / name))
            temporary_path.chmod(0o755)
        for temporary_path, target_path in staged:
            os.replace(temporary_path, target_path)
    finally:
        for temporary_path, _target_path in staged:
            temporary_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", required=True, type=Path)
    args = parser.parse_args()
    install_age(args.destination)


if __name__ == "__main__":
    main()
