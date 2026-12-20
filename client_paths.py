"""Persistent state belongs to the user, never to a frozen extraction folder."""
from pathlib import Path
import os
import sys

VERSION = '5.1.0'
build_revision = Path(__file__).resolve().parent / 'intake' / 'build-revision.json'
if build_revision.is_file():
    import json

    VERSION += ' · ' + json.loads(build_revision.read_text(encoding='utf-8'))['revision'][:12]

def data_dir():
    override = os.environ.get('R2V_CLIENT_DATA')
    if override:
        base = Path(override)
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support' / 'R2VPearCyClient'
    else:
        base = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'R2VPearCyClient'
    base.mkdir(parents=True, exist_ok=True)
    return base
