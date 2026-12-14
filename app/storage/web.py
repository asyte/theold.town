"""Serving stored files from the app, for local storage only.

- `/media/{key}`: public files (web copies, tiles), on every site of the app. With
  range requests, so MapLibre can read PMTiles straight from here.
- `/media-private/{key}?expires=...&signature=...`: private files, on the admin host
  only, for the signed URLs `LocalStorage.signed_url` makes. Without a valid,
  unexpired signature the answer is 404, as for a file that does not exist.

With S3 storage both answer 404: files come from the CDN and from the bucket's own
signed URLs, and the app is never in the way.

Stored files are not pages of the app, so they get a policy that lets nothing in
them run (`sandbox`), and only plain image types are shown in the browser; anything
else is sent as a download. A stored file can then never act as a page on the
admin host.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException

from app.auth.public import PUBLIC
from app.hosts import SiteKind, site_route
from app.storage import StorageDep
from app.storage.keys import Area, InvalidKeyError, parse_key
from app.storage.local import PRIVATE_PREFIX, PUBLIC_PREFIX, LocalStorage

INLINE_TYPES = frozenset({"image/webp", "image/jpeg", "image/png", "image/avif", "image/gif"})
FILE_POLICY = "default-src 'none'; sandbox"

# Both are open without signing in on the admin host: public files are public
# everywhere, and a private file's signed URL is its own permission, as with S3.
public_router = APIRouter(
    route_class=site_route(SiteKind.APEX, SiteKind.ADMIN, SiteKind.MUNICIPALITY),
    dependencies=[PUBLIC],
)
private_router = APIRouter(route_class=site_route(SiteKind.ADMIN), dependencies=[PUBLIC])


def _not_found() -> HTTPException:
    return HTTPException(status_code=404)


def _local(storage: StorageDep) -> LocalStorage:
    if not isinstance(storage, LocalStorage):
        raise _not_found()
    return storage


LocalDep = Annotated[LocalStorage, Depends(_local)]


def _serve(storage: LocalStorage, key: str, area: Area) -> FileResponse:
    try:
        checked = parse_key(key)
        if checked.area is not area:
            raise _not_found()
        info = storage.info(checked)
        path = storage.path_of(checked)
    except InvalidKeyError:
        raise _not_found() from None
    if info is None:
        raise _not_found()
    headers = {
        "Cache-Control": info.cache_control,
        "Content-Security-Policy": FILE_POLICY,
    }
    if info.content_type not in INLINE_TYPES:
        headers["Content-Disposition"] = "attachment"
    if area is Area.PRIVATE:
        headers["X-Robots-Tag"] = "noindex"
    # FileResponse answers Range requests (206, or 416 for a range past the end).
    return FileResponse(path, media_type=info.content_type, headers=headers)


@public_router.api_route(PUBLIC_PREFIX + "/{key:path}", methods=["GET", "HEAD"])
async def public_file(key: str, storage: LocalDep) -> FileResponse:
    return _serve(storage, key, Area.PUBLIC)


@private_router.api_route(PRIVATE_PREFIX + "/{key:path}", methods=["GET", "HEAD"])
async def private_file(
    key: str,
    storage: LocalDep,
    expires: Annotated[str, Query()] = "",
    signature: Annotated[str, Query()] = "",
) -> FileResponse:
    if not storage.check_signature(key, expires, signature):
        raise _not_found()
    return _serve(storage, key, Area.PRIVATE)
