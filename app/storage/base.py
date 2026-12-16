"""The `Storage` interface that every backend implements, and its errors."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterable, AsyncIterator, Iterable
from dataclasses import dataclass
from datetime import timedelta
from itertools import batched

import httpx
from pydantic import SecretStr

from app.storage.keys import Area, Key, check_namespace, make_key, parse_key

IMMUTABLE = "public, max-age=31536000, immutable"
"""Cache header for public files whose key changes with their content (web copies,
tiles): browsers and the CDN may keep them for a year."""

PUBLIC_DEFAULT = "public, max-age=3600"
"""Cache header for a public file uploaded without one."""

PRIVATE_DEFAULT = "private, no-store"
"""Cache header for every private file: never kept by a CDN or a shared cache."""

MIN_SIGNED_TTL = timedelta(seconds=1)
MAX_SIGNED_TTL = timedelta(days=7)  # the longest S3 (SigV4) allows

Data = bytes | AsyncIterable[bytes]
"""What `put` takes: the whole file, or its chunks (an upload being streamed)."""


class StorageError(Exception):
    """A storage operation failed."""


class NotFoundError(StorageError, KeyError):
    """No file has this key."""

    def __str__(self) -> str:
        return f"no stored file {self.args[0]!r}"


class PrivateKeyError(StorageError):
    """A public URL was asked for a private file, or a signed URL for a public one."""


@dataclass(frozen=True)
class ObjectInfo:
    """What `head` says about a stored file."""

    size: int
    content_type: str
    cache_control: str


@dataclass(frozen=True)
class NamespaceSize:
    """Bytes stored for one namespace, in each area."""

    private: int
    public: int

    @property
    def total(self) -> int:
        return self.private + self.public


def cache_control_for(key: Key, requested: str | None) -> str:
    """The cache header a file is stored with: private files always get
    `PRIVATE_DEFAULT`, so no CDN keeps them; public files get the one asked for, or
    `PUBLIC_DEFAULT`."""
    if key.area is Area.PRIVATE:
        return PRIVATE_DEFAULT
    return requested or PUBLIC_DEFAULT


def check_ttl(ttl: timedelta) -> int:
    """`ttl` in whole seconds, if signed URLs may last that long."""
    if not MIN_SIGNED_TTL <= ttl <= MAX_SIGNED_TTL:
        raise ValueError("a signed URL lasts between 1 second and 7 days")
    return int(ttl.total_seconds())


async def chunks_of(data: Data) -> AsyncIterator[bytes]:
    """`data` as chunks, whichever form it came in."""
    if isinstance(data, bytes | bytearray | memoryview):
        yield bytes(data)
        return
    async for chunk in data:
        if chunk:
            yield bytes(chunk)


class Storage(ABC):
    """Files kept for each municipality, in a private and a public area.

    Every method takes a whole key (`pontiac/originals/ab12.webp`, see
    `app/storage/keys.py`) and raises `InvalidKeyError` for a bad one before
    touching anything. Code that works for one municipality should use
    `namespace(...)`, whose methods take keys relative to that namespace and cannot
    reach another's.

    Writes are whole-file and atomic: a reader sees the old file or the new one,
    never part of one, so a job that crashes and runs again is safe.
    """

    # --- Implemented by each backend -----------------------------------------

    @abstractmethod
    async def ensure_namespace(self, namespace: str) -> None:
        """Make whatever a namespace needs before files go in. Safe to call again."""

    @abstractmethod
    async def _put(self, key: Key, data: Data, content_type: str, cache_control: str) -> None: ...

    @abstractmethod
    async def _get(self, key: Key) -> bytes: ...

    @abstractmethod
    def _stream(self, key: Key) -> AsyncIterator[bytes]: ...

    @abstractmethod
    async def _head(self, key: Key) -> ObjectInfo | None: ...

    @abstractmethod
    async def _delete(self, key: Key) -> None: ...

    @abstractmethod
    async def _area_size(self, area: Area, namespace: str) -> int: ...

    @abstractmethod
    def _public_url(self, key: Key) -> str: ...

    @abstractmethod
    async def _signed_url(self, key: Key, seconds: int) -> str: ...

    cloudflare: tuple[str, SecretStr] | None = None

    async def purge(self, urls: Iterable[str]) -> None:
        """Purge by URL after origin deletion. Propagate failures for job retry."""
        if self.cloudflare is None:
            return
        zone, token = self.cloudflare
        endpoint = f"https://api.cloudflare.com/client/v4/zones/{zone}/purge_cache"
        headers = {"Authorization": f"Bearer {token.get_secret_value()}"}
        async with httpx.AsyncClient(timeout=10) as client:
            for batch in batched(urls, 100):
                response = await client.post(endpoint, headers=headers, json={"files": batch})
                response.raise_for_status()
                if response.json().get("success") is not True:
                    raise StorageError("Cloudflare did not accept the purge")

    async def close(self) -> None:  # noqa: B027 (optional hook)
        """Release connections. Called when the app or worker stops."""

    # --- The public interface ------------------------------------------------

    async def put(
        self,
        key: str,
        data: Data,
        *,
        content_type: str,
        cache_control: str | None = None,
    ) -> None:
        """Store `data` at `key`, replacing any file already there.

        `cache_control` applies to public files (use `IMMUTABLE` for content-hashed
        keys); private files are always stored with `PRIVATE_DEFAULT`.
        """
        checked = parse_key(key)
        await self._put(checked, data, content_type, cache_control_for(checked, cache_control))

    async def get(self, key: str) -> bytes:
        """The whole file. Raises `NotFoundError`. Use `stream` for large files."""
        return await self._get(parse_key(key))

    def stream(self, key: str) -> AsyncIterator[bytes]:
        """The file in chunks. Raises `NotFoundError` when iteration starts."""
        return self._stream(parse_key(key))

    async def head(self, key: str) -> ObjectInfo:
        """Size, content type and cache header of a file. Raises `NotFoundError`."""
        info = await self._head(parse_key(key))
        if info is None:
            raise NotFoundError(key)
        return info

    async def exists(self, key: str) -> bool:
        return await self._head(parse_key(key)) is not None

    async def delete(self, key: str) -> None:
        """Remove a file. Removing a file that is not there is not an error."""
        await self._delete(parse_key(key))

    async def size_of_namespace(self, namespace: str) -> NamespaceSize:
        """Bytes stored under a namespace, in each area. Lists every file, so call
        it from a periodic job (M3.011), not on a page load."""
        check_namespace(namespace)
        return NamespaceSize(
            private=await self._area_size(Area.PRIVATE, namespace),
            public=await self._area_size(Area.PUBLIC, namespace),
        )

    def public_url(self, key: str) -> str:
        """Where anyone can fetch a public file (range requests work there). A
        private key raises `PrivateKeyError`: it never gets a public URL."""
        checked = parse_key(key)
        if checked.area is not Area.PUBLIC:
            raise PrivateKeyError(f"{key!r} is private and has no public URL")
        return self._public_url(checked)

    async def signed_url(self, key: str, ttl: timedelta) -> str:
        """A URL that fetches a private file until `ttl` has passed (at most 7
        days). Public files have a public URL instead (`PrivateKeyError`)."""
        checked = parse_key(key)
        if checked.area is not Area.PRIVATE:
            raise PrivateKeyError(f"{key!r} is public: use public_url")
        return await self._signed_url(checked, check_ttl(ttl))

    def namespace(self, namespace: str) -> "NamespaceStorage":
        """This storage seen from one namespace (a municipality)."""
        return NamespaceStorage(self, check_namespace(namespace))


class NamespaceStorage:
    """One namespace of a `Storage`. Keys are relative (`web/ab12.webp`) and cannot
    leave the namespace: `../other/web/x` raises `InvalidKeyError`."""

    def __init__(self, storage: Storage, namespace: str) -> None:
        self.storage = storage
        self.name = namespace

    def key(self, path: str) -> str:
        """The whole key for `path` in this namespace."""
        return str(make_key(self.name, path))

    async def ensure(self) -> None:
        await self.storage.ensure_namespace(self.name)

    async def put(
        self, path: str, data: Data, *, content_type: str, cache_control: str | None = None
    ) -> None:
        await self.storage.put(
            self.key(path), data, content_type=content_type, cache_control=cache_control
        )

    async def get(self, path: str) -> bytes:
        return await self.storage.get(self.key(path))

    def stream(self, path: str) -> AsyncIterator[bytes]:
        return self.storage.stream(self.key(path))

    async def head(self, path: str) -> ObjectInfo:
        return await self.storage.head(self.key(path))

    async def exists(self, path: str) -> bool:
        return await self.storage.exists(self.key(path))

    async def delete(self, path: str) -> None:
        await self.storage.delete(self.key(path))

    async def size(self) -> NamespaceSize:
        return await self.storage.size_of_namespace(self.name)

    def public_url(self, path: str) -> str:
        return self.storage.public_url(self.key(path))

    async def signed_url(self, path: str, ttl: timedelta) -> str:
        return await self.storage.signed_url(self.key(path), ttl)
