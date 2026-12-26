"""Per-user service configuration. Importing this module performs no I/O."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock


MAIN = 'https://ai.njdcn.com'
IMAGES = 'https://ima.njdcn.com'
PORT = 17892
GROUPS = {'image': '生图分组', 'video': '视频分组', 'audio': '音频分组'}
PUBLISH_LOCK = Lock()


def directory():
    default = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData' / 'Local'))
    return Path(os.environ.get('BTV_BRIDGE_HOME', default / 'BeefTVModelBridge')) / 'apijd'


@dataclass
class Catalog:
    ids: dict
    models: dict
    tariffs: dict
    ratios: dict

    def files(self, channels):
        prices = {'data': list(self.tariffs.values()), 'group_ratio': self.ratios}
        return {
            'njdcn-public-prices.json': prices,
            'merged-catalog.json': self.models,
            **{f'{kind}-models.json': self.ids[kind] for kind in GROUPS},
            'groups.json': channels,
        }


@lru_cache(maxsize=1)
def _read(folder):
    def read(name):
        return json.loads((folder / name).read_text('utf-8-sig'))

    prices = read('njdcn-public-prices.json')
    return Catalog(
        {kind: read(f'{kind}-models.json') for kind in GROUPS},
        read('merged-catalog.json'),
        {item['model_name']: item for item in prices['data']},
        prices['group_ratio'],
    )


_preview = ContextVar('apijd_preview', default=None)


def current():
    return _preview.get() or _read(directory())


@contextmanager
def preview(catalog):
    """Check profiles and prices before replacing any live files."""
    token = _preview.set(catalog)
    try:
        yield
    finally:
        _preview.reset(token)


def publish(catalog, channels):
    """Stage validated JSON only. Keys and local tokens are kept separately."""
    folder = directory()
    with PUBLISH_LOCK:
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=folder) as tmp:
            stage = Path(tmp)
            files = catalog.files(channels)
            for name, obj in files.items():
                encoded = json.dumps(obj, ensure_ascii=False, allow_nan=False)
                (stage / name).write_text(encoded, encoding='utf8')

            prior = {}
            try:
                for name in files:
                    dest = folder / name
                    backup = stage / (name + '.old')
                    if dest.exists():
                        backup.write_bytes(dest.read_bytes())
                    (stage / name).replace(dest)
                    prior[dest] = backup
            except OSError:
                for dest, backup in reversed(prior.items()):
                    if backup.exists():
                        backup.replace(dest)
                    else:
                        dest.unlink(missing_ok=True)
                raise
            finally:
                _read.cache_clear()
