"""Storage on local disk: for development, and for self-hosters who keep files on
their own server.

`LOCAL_STORAGE_DIR` holds one folder per area, laid out like the two buckets:

    storage/
      private/{namespace}/originals/...    (and thumbs/, exports/, permissions/)
      public/{namespace}/web/...           (and tiles/, historical-maps/)

Each area also has two folders of its own, which no key can name (a namespace never
starts with a dot): `.meta/`, a small JSON file per stored file with its content
type and cache header, and `.tmp/`, where files are written before being moved into
place, so a reader never sees half a file.

Paths are built with `pathlib` from checked keys (`app/storage/keys.py`), so the
same keys work on Windows and Linux, and every path is checked again, after
resolving links, to be inside its area.

The app serves the files itself (`app/storage/web.py`): public files at
`/media/{key}`, private ones only through a signed URL on the admin host. With
`CDN_BASE_URL` set, public URLs point there instead; the CDN fetches from the app's
`/media/`, so `CDN_BASE_URL` should end in `/media`.
"""

import asyncio
import hashlib
import hmac
import json
import mimetypes
import os
import re
import shutil
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import BinaryIO
from urllib.parse import urlencode

from app.storage.base import Data, NotFoundError, ObjectInfo, Storage, chunks_of
from app.storage.keys import FOLDERS, Area, InvalidKeyError, Key, check_namespace

PUBLIC_PREFIX = "/media"
PRIVATE_PREFIX = "/media-private"
CHUNK_SIZE = 1024 * 1024
_META = ".meta"
_TMP = ".tmp"
_SIGNING_CONTEXT = b"theoldtown:storage:signed-url:v1"


class LocalStorage(Storage):
    def __init__(self, root: Path, secret_key: str, cdn_base_url: str | None = None) -> None:
        self.root = Path(os.path.realpath(root))
        self.cdn_base_url = cdn_base_url.rstrip("/") if cdn_base_url else None
        # A key derived for this use only, so a signature made here is never valid
        # for anything else the secret key signs.
        self._signing_key = hmac.new(secret_key.encode(), _SIGNING_CONTEXT, hashlib.sha256).digest()

    # --- Paths ---------------------------------------------------------------

    def area_root(self, area: Area) -> Path:
        root = self.root / area.value
        # Use extended paths throughout the area, including link checks and
        # directory walks. Even an ordinary original's JSON path can reach MAX_PATH.
        if os.name == "nt":
            path = str(root)
            if path.startswith(("\\\\?\\", "\\\\.\\")):
                return root
            if path.startswith("\\\\"):
                return Path("\\\\?\\UNC\\" + path[2:])
            return Path("\\\\?\\" + path)
        return root

    def _inside(self, root: Path, *parts: str) -> Path:
        path = root.joinpath(*parts)
        real = os.path.realpath(path)
        if os.path.commonpath([real, os.path.realpath(root)]) != os.path.realpath(root):
            raise InvalidKeyError(f"{'/'.join(parts)!r} resolves outside the storage folder")
        return path

    def path_of(self, key: Key) -> Path:
        """The file that holds `key`."""
        return self._inside(self.area_root(key.area), *key.parts)

    def _meta_path(self, key: Key) -> Path:
        root = self.area_root(key.area) / _META
        parts = key.parts
        filename = parts[-1] + ".json"
        if len(filename) > 255:
            # Keep the full key without a suffix. No namespace can be named
            # .long, so these records cannot collide with existing JSON files.
            return self._inside(root, ".long", *parts)
        return self._inside(root, *parts[:-1], filename)

    # --- Storage -------------------------------------------------------------

    async def ensure_namespace(self, namespace: str) -> None:
        check_namespace(namespace)

        def make() -> None:
            for folder, area in FOLDERS.items():
                self._inside(self.area_root(area), namespace, folder).mkdir(
                    parents=True, exist_ok=True
                )

        await asyncio.to_thread(make)

    async def _put(self, key: Key, data: Data, content_type: str, cache_control: str) -> None:
        target = self.path_of(key)
        meta_target = self._meta_path(key)
        tmp_dir = self.area_root(key.area) / _TMP
        await asyncio.to_thread(tmp_dir.mkdir, parents=True, exist_ok=True)
        tmp = tmp_dir / uuid.uuid4().hex
        meta_tmp = tmp_dir / (uuid.uuid4().hex + ".json")
        backup = meta_tmp.with_suffix(".bak")
        meta = json.dumps({"content_type": content_type, "cache_control": cache_control})
        file: BinaryIO = await asyncio.to_thread(open, tmp, "xb")
        try:
            try:
                async for chunk in chunks_of(data):
                    await asyncio.to_thread(file.write, chunk)
                await asyncio.to_thread(_flush_to_disk, file)
            finally:
                await asyncio.to_thread(file.close)
            await asyncio.to_thread(meta_tmp.write_text, meta, "utf-8")

            def move_into_place() -> None:
                target.parent.mkdir(parents=True, exist_ok=True)
                meta_target.parent.mkdir(parents=True, exist_ok=True)
                # Publish the small metadata file first so rollback never needs
                # to copy the object or take the old object out of service.
                had_meta = meta_target.exists()
                if had_meta:
                    shutil.copyfile(meta_target, backup)
                os.replace(meta_tmp, meta_target)
                try:
                    os.replace(tmp, target)
                except OSError:
                    if had_meta:
                        os.replace(backup, meta_target)
                    else:
                        meta_target.unlink(missing_ok=True)
                    raise

            await asyncio.to_thread(move_into_place)
        finally:
            for leftover in (tmp, meta_tmp, backup):
                await asyncio.to_thread(leftover.unlink, missing_ok=True)

    async def _get(self, key: Key) -> bytes:
        try:
            return await asyncio.to_thread(self.path_of(key).read_bytes)
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            raise NotFoundError(str(key)) from None

    async def _stream(self, key: Key) -> AsyncIterator[bytes]:
        try:
            file: BinaryIO = await asyncio.to_thread(open, self.path_of(key), "rb")
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            raise NotFoundError(str(key)) from None
        try:
            while chunk := await asyncio.to_thread(file.read, CHUNK_SIZE):
                yield chunk
        finally:
            await asyncio.to_thread(file.close)

    async def _head(self, key: Key) -> ObjectInfo | None:
        return await asyncio.to_thread(self.info, key)

    def info(self, key: Key) -> ObjectInfo | None:
        """`head` without the thread: for the route that serves files."""
        try:
            stat = self.path_of(key).stat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        if not self.path_of(key).is_file():
            return None
        try:
            meta = json.loads(self._meta_path(key).read_text("utf-8"))
            content_type, cache_control = meta["content_type"], meta["cache_control"]
        except (OSError, ValueError, KeyError, TypeError):
            # The record is missing (a file copied in by hand): guess.
            content_type = mimetypes.guess_type(key.name)[0] or "application/octet-stream"
            cache_control = "private, no-store" if key.area is Area.PRIVATE else "no-cache"
        return ObjectInfo(stat.st_size, content_type, cache_control)

    async def _delete(self, key: Key) -> None:
        def remove() -> None:
            for path in (self.path_of(key), self._meta_path(key)):
                path.unlink(missing_ok=True)

        await asyncio.to_thread(remove)

    async def _area_size(self, area: Area, namespace: str) -> int:
        top = self._inside(self.area_root(area), namespace)

        def total() -> int:
            size = 0
            for folder, _dirs, files in os.walk(top):
                for name in files:
                    size += os.stat(os.path.join(folder, name)).st_size
            return size

        return await asyncio.to_thread(total)

    def _public_url(self, key: Key) -> str:
        if self.cdn_base_url:
            return f"{self.cdn_base_url}/{key}"
        return f"{PUBLIC_PREFIX}/{key}"

    async def _signed_url(self, key: Key, seconds: int) -> str:
        expires = int(time.time()) + seconds
        query = urlencode({"expires": expires, "signature": self.sign(str(key), expires)})
        return f"{PRIVATE_PREFIX}/{key}?{query}"

    # --- Signed URLs -----------------------------------------------------------

    def sign(self, key: str, expires: int) -> str:
        message = f"{key}\n{expires}".encode()
        return hmac.new(self._signing_key, message, hashlib.sha256).hexdigest()

    def check_signature(self, key: str, expires: str, signature: str) -> bool:
        """Whether a signed URL's query is genuine and not yet expired."""
        # Bound the conversion to the decimal width of a signed 64-bit timestamp.
        if not re.fullmatch(r"[0-9]{1,19}", expires):
            return False
        if not re.fullmatch(r"[0-9a-f]{64}", signature):
            return False
        timestamp = int(expires)
        if timestamp < time.time():
            return False
        return hmac.compare_digest(self.sign(key, timestamp), signature)


def _flush_to_disk(file: BinaryIO) -> None:
    file.flush()
    os.fsync(file.fileno())
