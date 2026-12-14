"""Storage in S3-compatible buckets: Cloudflare R2, Backblaze B2 or Amazon S3.

Two buckets, because public access is set per bucket: `S3_PRIVATE_BUCKET` (no public
access; files leave it only through signed URLs) and `S3_PUBLIC_BUCKET` (served by
the CDN at `CDN_BASE_URL`). Inside each, a namespace's files share the prefix
`{namespace}/`, so per-municipality storage and bandwidth can be measured by prefix.
Folders do not exist in S3, so `ensure_namespace` only checks the name.

Each operation opens a client from one aioboto3 session and closes it afterwards,
so the storage object can be shared by the web app and the jobs, whatever event
loop they run on.

For R2, set `S3_REGION=auto` and `S3_ENDPOINT_URL=https://<account>.r2.cloudflarestorage.com`.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING

import aioboto3
from aiobotocore.config import AioConfig
from botocore.exceptions import ClientError

from app.storage.base import Data, NotFoundError, ObjectInfo, Storage, chunks_of
from app.storage.keys import Area, Key, check_namespace

if TYPE_CHECKING:
    from types_aiobotocore_s3 import S3Client

PART_SIZE = 8 * 1024 * 1024
"""Streams longer than this are sent as a multipart upload, in parts of exactly this
size (R2 needs every part but the last to be the same size)."""

CHUNK_SIZE = 1024 * 1024
_MISSING = frozenset({"404", "NoSuchKey", "NotFound"})


class S3Storage(Storage):
    def __init__(
        self,
        *,
        private_bucket: str,
        public_bucket: str,
        public_base_url: str,
        endpoint_url: str | None = None,
        region: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
    ) -> None:
        self.buckets = {Area.PRIVATE: private_bucket, Area.PUBLIC: public_bucket}
        self.public_base_url = public_base_url.rstrip("/")
        self._session = aioboto3.Session(
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region,
        )
        self._endpoint_url = endpoint_url
        # SigV4 everywhere (R2 and B2 accept nothing else), and a few retries.
        self._config = AioConfig(signature_version="s3v4", retries={"max_attempts": 4})

    def _client(self) -> AbstractAsyncContextManager["S3Client"]:
        client: Callable[..., AbstractAsyncContextManager[S3Client]] = self._session.client
        return client("s3", endpoint_url=self._endpoint_url, config=self._config)

    def _bucket(self, key: Key) -> str:
        return self.buckets[key.area]

    async def ensure_namespace(self, namespace: str) -> None:
        check_namespace(namespace)

    async def _put(self, key: Key, data: Data, content_type: str, cache_control: str) -> None:
        bucket, name = self._bucket(key), str(key)
        buffer = bytearray()
        chunks = chunks_of(data)
        async for chunk in chunks:
            buffer += chunk
            if len(buffer) > PART_SIZE:
                break
        async with self._client() as s3:
            if len(buffer) <= PART_SIZE:
                await s3.put_object(
                    Bucket=bucket,
                    Key=name,
                    Body=bytes(buffer),
                    ContentType=content_type,
                    CacheControl=cache_control,
                )
                return
            upload = await s3.create_multipart_upload(
                Bucket=bucket, Key=name, ContentType=content_type, CacheControl=cache_control
            )
            upload_id = upload["UploadId"]
            parts: list[dict[str, object]] = []

            async def send(body: bytes) -> None:
                number = len(parts) + 1
                sent = await s3.upload_part(
                    Bucket=bucket, Key=name, UploadId=upload_id, PartNumber=number, Body=body
                )
                parts.append({"PartNumber": number, "ETag": sent["ETag"]})

            try:
                async for chunk in chunks:
                    buffer += chunk
                    while len(buffer) > PART_SIZE:
                        await send(bytes(buffer[:PART_SIZE]))
                        del buffer[:PART_SIZE]
                while buffer:
                    await send(bytes(buffer[:PART_SIZE]))
                    del buffer[:PART_SIZE]
                await s3.complete_multipart_upload(
                    Bucket=bucket,
                    Key=name,
                    UploadId=upload_id,
                    MultipartUpload={"Parts": parts},  # type: ignore[typeddict-item]
                )
            except BaseException:
                await s3.abort_multipart_upload(Bucket=bucket, Key=name, UploadId=upload_id)
                raise

    async def _get(self, key: Key) -> bytes:
        return b"".join([chunk async for chunk in self._stream(key)])

    async def _stream(self, key: Key) -> AsyncIterator[bytes]:
        async with self._client() as s3:
            try:
                response = await s3.get_object(Bucket=self._bucket(key), Key=str(key))
            except ClientError as exc:
                if _is_missing(exc):
                    raise NotFoundError(str(key)) from None
                raise
            body = response["Body"]
            async with body:  # releases the connection, even if the reader stops early
                async for chunk in body.iter_chunks(CHUNK_SIZE):
                    yield chunk

    async def _head(self, key: Key) -> ObjectInfo | None:
        async with self._client() as s3:
            try:
                response = await s3.head_object(Bucket=self._bucket(key), Key=str(key))
            except ClientError as exc:
                if _is_missing(exc):
                    return None
                raise
        return ObjectInfo(
            size=response["ContentLength"],
            content_type=response.get("ContentType", "application/octet-stream"),
            cache_control=response.get("CacheControl", ""),
        )

    async def _delete(self, key: Key) -> None:
        async with self._client() as s3:
            await s3.delete_object(Bucket=self._bucket(key), Key=str(key))

    async def _area_size(self, area: Area, namespace: str) -> int:
        size = 0
        async with self._client() as s3:
            pages = s3.get_paginator("list_objects_v2").paginate(
                Bucket=self.buckets[area], Prefix=f"{namespace}/"
            )
            async for page in pages:
                size += sum(item.get("Size", 0) for item in page.get("Contents", []))
        return size

    def _public_url(self, key: Key) -> str:
        return f"{self.public_base_url}/{key}"

    async def _signed_url(self, key: Key, seconds: int) -> str:
        async with self._client() as s3:
            return await s3.generate_presigned_url(
                "get_object",
                Params={"Bucket": self._bucket(key), "Key": str(key)},
                ExpiresIn=seconds,
            )


def _is_missing(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code", "") in _MISSING
