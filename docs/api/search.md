# Municipality photo search

Send `GET /search?q=Saginaw` to a municipality host. The server looks up the
address locally and searches published photos in that municipality. See
[Maps](../commands.md#maps) for a PowerShell example.

The default response is JSON. Browsers that prefer `text/html` over
`application/json` receive the same groups alongside the map. The header
search covers all dates. Its URL can be opened directly or shared.

## Response

This example uses fictional data for `/search?q=100%20N%20Saginaw%20St`.

```json
{
  "point": [-83.279, 42.62],
  "groups": [
    {
      "kind": "nearby",
      "photos": [
        {
          "id": "219904db-ea07-40c0-bb79-5b566433a37b",
          "title": "Station platform",
          "photo_url": "/photos/219904db-ea07-40c0-bb79-5b566433a37b-station-platform",
          "point": [-83.279, 42.621],
          "distance_metres": 111
        }
      ]
    },
    {"kind": "text", "photos": []}
  ]
}
```

The top-level `point` is the map's hidden search centre, or `null` when the
local geocoder finds no match. A photo's `point` locates its subject. All
points use WGS 84 degrees in longitude, latitude order. Photo IDs, titles
and links follow the [map feed](geojson.md). Titles can be `null`.

Both groups are always present in this order. A photo can qualify for both.

1. **Nearby** contains every subject in the chosen radius, closest first.
   Distances are rounded to whole metres after sorting. Without a search
   centre this group is empty.
2. **Text** searches the title, description, photographer and both historical
   and current addresses. Exact titles come first, followed by matches on
   all query words and then spelling approximations. A photo without a
   subject location can still match here with a `null` point.

Missing or blank `q` returns HTTP 200 with a `null` centre and two empty groups.
Queries over 256 characters or containing a null character return HTTP 422.
Search responses use `Cache-Control: no-store`.

## Settings

The radius starts at `SEARCH_RADIUS_METRES` (400). While fewer than
`SEARCH_MIN_PHOTOS` (5) qualify, it doubles up to `SEARCH_MAX_RADIUS_METRES`
(1,600). The starting radius must be at most the maximum.

Each app process allows `SEARCH_REQUESTS_PER_MINUTE` (60) requests per IP
across municipality hosts. The minute starts with the first request. HTTP
429 includes `Retry-After` in seconds. Browsers that prefer HTML see the
same wait time on a localized page with the search form and site navigation.
JSON clients receive `{"detail":"Too Many Requests"}`. The counters live
only in memory and reset on restart. Set these positive integers in `.env`
and restart the app to change the defaults.
