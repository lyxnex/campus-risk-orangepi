"""Import only the verified model files from the existing board package."""

import argparse
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    manifest = Path(__file__).with_name('models.sha256')
    files = dict(line.strip().split(maxsplit=1) for line in manifest.read_text().splitlines())
    args.destination.mkdir(parents=True, exist_ok=True)
    with ZipFile(args.archive) as package, TemporaryDirectory(dir=args.destination) as scratch:
        staging = Path(scratch)
        for digest, name in files.items():
            items = [entry for entry in package.infolist() if entry.filename == name]
            if len(items) != 1 or items[0].file_size > 16 * 1024 * 1024:
                parser.error(f'Missing, repeated or oversized model: {name}')
            content = package.read(items[0])
            if hashlib.sha256(content).hexdigest() != digest:
                parser.error(f'Unexpected SHA-256 for {name}')
            (staging/name).write_bytes(content)
        for name in files.values():
            (staging/name).replace(args.destination/name)
    print(f'RADAR_MODELS_OK {len(files)} files')


if __name__ == '__main__':
    main()
