# Published photo map feed

Request `GET /photos.geojson` on a municipality host, for example
[Pontiac in development](http://pontiac.localhost/photos.geojson). No sign-in is
required for a published municipality. A browser may download the response.
See [Commands](../commands.md#maps) for a PowerShell example.

The response is an [RFC 7946](https://www.rfc-editor.org/rfc/rfc7946)
`FeatureCollection` with media type `application/geo+json`. Each published
photo with a subject location contributes one feature. Draft, unpublished,
archived and claim-hidden photos are excluded, as are photos from other towns.
An empty result is a successful response with `"features": []`.

## Filters

All parameters are optional. A photo must satisfy every supplied filter.

| Parameter | Meaning |
| --- | --- |
| `bbox` | `west,south,east,north` in decimal degrees. Includes subjects on the edges. West must be less than east, and south less than north. Longitude ranges from −180 to 180 and latitude from −90 to 90. Split a search across the antimeridian into two requests. |
| `from` | Earliest year, inclusive. A photo's date range must end on or after January 1 of this year. |
| `to` | Latest year, inclusive. A photo's date range must start on or before December 31 of this year. |
| `undated` | Set to `1` to include undated photos even with year bounds, or `0` to exclude them even without bounds. |

Years are integers from 1 to 9999. By default either year filter excludes undated photos.
Omit both to include them. For example, `?from=1912&to=1912` matches an exact
date in 1912 and any range overlapping 1912, including the 1910s. Invalid
bounds, years or a reversed year range return HTTP 422.

The public map (`/`) and photo list (`/photos`) accept the same year bounds
and include undated photos by default. For example, `/?from=1920&to=1929`
shows the 1920s and undated photos. The corresponding feed request is
`/photos.geojson?from=1920&to=1929&undated=1`. Use `undated=0` on any of
these pages to see dated photos only.

## Example response

This example shows a fictional photo returned for
`/photos.geojson?bbox=-83.33,42.63,-83.31,42.66&from=1912&to=1912`.

```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "geometry": {"type": "Point", "coordinates": [-83.32, 42.65]},
      "properties": {
        "id": "219904db-ea07-40c0-bb79-5b566433a37b",
        "title": "Station platform",
        "subject_status": "altered",
        "date_start": "1912-01-01",
        "date_end": "1912-12-31",
        "date_precision": "year",
        "date_is_estimate": true,
        "thumbnail_url": null,
        "photo_url": "/photos/219904db-ea07-40c0-bb79-5b566433a37b-station-platform",
        "has_colorized": false,
        "bearing": 0,
        "fov": 65,
        "ar_ready": true
      }
    }
  ]
}
```

The point locates the **subject** in WGS 84 degrees, in **longitude, latitude**
order. Camera and viewing spot coordinates, private files, permission records
and image bytes are excluded.

| Property | Type and meaning |
| --- | --- |
| `id` | Permanent photo UUID as a string. Use this to match photos across requests. |
| `title` | Text or `null`. Treat it as plain text. |
| `subject_status` | Stable string describing the subject today. Allowed values are `standing` (largely unchanged), `altered` (much changed, moved or rebuilt), `gone` (demolished or destroyed) and `unknown` (default). |
| `date_start`, `date_end` | Inclusive `YYYY-MM-DD` bounds covering the entire recorded period. Both are `null` for an undated photo. |
| `date_precision` | `day`, `month`, `year`, `decade` or `unknown`. Use this to avoid displaying invented precision. |
| `date_is_estimate` | Boolean. When true, label the date as approximate. |
| `thumbnail_url` | Public WebP thumbnail of the original. A root-relative path or absolute CDN URL, or `null` while no public copy exists. |
| `photo_url` | Root-relative `/photos/{id}-{slug}` on the municipality host. The fallback slug is `photo`. The page itself is planned for M3.001. |
| `has_colorized` | Boolean. A reviewed colorization has a public web copy. |
| `bearing` | Optional number in degrees clockwise from north, from 0 up to but excluding 360. |
| `fov` | Optional horizontal field of view in degrees, from 10 to 120. |
| `ar_ready` | Boolean. Both camera position and bearing are recorded. |

`subject_status` is an additive field on every feature. Clients reading an older
feed can treat a missing field as `unknown`. The map and photo lists omit the
status text in that case and whenever the value is `unknown`.

## Caching

Keep the response and its quoted `ETag` per host, path and query string.
`Cache-Control: public, no-cache` allows browsers and shared caches to store
the feed and requires revalidation before reuse. Send the tag in
`If-None-Match` on the next GET. A match returns HTTP 304 with no body.
Otherwise HTTP 200 supplies the current collection and tag.

The tag accounts for the latest edit among matching photos and the response
content, including changes to membership, placement, subject status and public thumbnails.
Draft municipality previews require a valid preview token and use `no-store`
and `X-Robots-Tag: noindex`.
