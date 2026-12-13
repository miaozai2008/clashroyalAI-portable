"""Refresh the immutable transfer inventory after an intentional source change."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def payload_files(root):
    excluded = {'.venv', '__pycache__', '.pytest_cache', 'runs', 'build', 'private', '.git'}
    for path in root.iterdir():
        if path.name in excluded or path.is_symlink() or path.is_junction():
            continue
        if path.is_dir():
            yield from payload_files(path)
        elif path.is_file():
            yield path


files = {}
for path in sorted(payload_files(ROOT)):
    relative = path.relative_to(ROOT)
    if (path.name in ('config.json', 'bundle-manifest.json')
            or path.suffix in ('.p12', '.jks', '.password', '.pyc')):
        continue
    with path.open('rb') as stream:
        files[relative.as_posix()] = hashlib.file_digest(stream, 'sha256').hexdigest()
(ROOT / 'bundle-manifest.json').write_text(json.dumps({'schema': 'clashroyal-ai-bundle/1', 'files': files}, indent=2) + '\n', encoding='utf-8')
print(f'Indexed {len(files)} files')
