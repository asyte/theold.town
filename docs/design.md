# The Old Town — Project Design Document

Dec 11, 2026 · @Rob L

*Same place. Different century.*

**Website:** https://theold.town · **Pilot:** https://pontiac.theold.town · **Admin:** https://admin.theold.town · **Version:** 0.5 · **Open source (AGPL-3.0-or-later)**

## Overview

The Old Town puts historical photographs on a modern interactive map, so people can see how a place looked and stand where each photo was taken. It shows original, restored and colorized photos; a phone camera overlay (augmented reality) comes late. Pontiac, Michigan is the pilot.

**Principles**

- **Open:** open-source code and docs, built with the community. Each municipality's photo locations and details can be downloaded as GeoJSON; the images are excluded, since their rights vary.
- **Free and private:** free for the public, with no ads, public accounts, trackers or third-party analytics. A visitor's location is used only when they allow it and never leaves their phone; The Old Town never knows where visitors are. Voluntary contributions welcome.
- **Honest:** a photo's content is never altered (uploads are only resized), and sources and uncertainty are always shown (see Historical standards).
- **Accessible:** public pages meet WCAG 2.2 AA and work well on phones.
- **Multilingual:** each municipality picks its languages from those with a complete interface translation, so no screen is half-translated. With a translation key set, photo, album and tour text can also be machine-translated, labeled as such and correctable by a representative.
- **Cheap and portable:** low running costs, optional services switched on by keys in `.env`, and data that moves freely between the shared site and a self-hosted copy.

## Sites

One app serves every municipality, each on its own subdomain. New municipalities are added from the admin panel with no code changes; any municipality can instead download the source and run its own copy for free. Municipalities hosted on theold.town start on a free tier; paid monthly plans fund the shared site. Images and tiles are served through a CDN from storage with no download (egress) fees, so traffic costs stay near zero however popular a site gets; bandwidth is still tracked per municipality. Each plan includes a monthly bandwidth allowance, and going over it triggers a notice and an upgrade conversation, not a shutdown. Hard monthly caps apply only to paid services charged per use (upload checks, machine translation and AI restoration). Each municipality gets a fixed number of free AI restorations per month and can buy more. Exact numbers are still to be set.

| Address | Purpose |
| --- | --- |
| `theold.town` | Homepage: a map of every municipality; type a city to see the closest ones, or, with permission, the phone finds the nearest one |
| `admin.theold.town` | Admin panel |
| `pontiac.theold.town` | Pontiac pilot |
| `*.theold.town` | Other municipalities |

## Public features

Each municipality's site centers on an interactive map of its photos.

- **Map:** markers on each photo's subject (clustered when dense), search by address or photo, date and decade filters, current location and nearby photos (worked out on the phone, also offline), camera-direction arrows, directions to a photo's safe viewing spot, and optional historical map and aerial overlays.
- **Photo page:** a permanent link showing whatever is known about the photo, including title, optional text (from a caption to a longer story), date or date range, historical and current address, photographer, source, rights, location, camera direction and location accuracy. The photo page, map popup and photo list also tell visitors whether the subject still stands, has been substantially altered or is gone. They omit this detail when it is unknown. Shared links preview the photo and its title.
- **Versions:** original, restored, colorized and present-day, with zoom.
- **Timeline:** filter by year, decade or date range, and see one place's photos in date order. A place is a point on the map and a radius around it.
- **Then and now:** compare with present-day images side by side, with a slider, or as an overlay.
- **Albums:** titled groups of photos with their own text (a street, a building, an event), each with a permanent link. A photo can be in several albums.
- **Walking tours:** self-guided tours that also work from home and can be saved to the phone for poor signal. Routes are generated on the server and included in the download. With permission, a "you are here" dot and the next stop are shown from the phone's location, which stays on the phone and works offline. Features that need location are hidden when location is turned off. Albums added to a tour are split into individual photo stops, and each stop has an "In albums:" list linking to its albums' text.
- **Municipality profile:** a public page about the municipality with a contact form (email address and a text message, no attachments) that reaches its representatives. Community contributions, such as offering a photo, continue by email outside The Old Town, and the representative checks a photo's rights before uploading it.
- **Flag this photo:** after a CAPTCHA, anyone can flag a photo as inappropriate, unrelated or wrongly described, a copyright problem, or a privacy concern about a living person, with a short note. Flags go to the municipality's representative and the admin. Copyright claims are handled automatically and never judged: a claim needs the claimant's name and contact details, the work, where the original is published, and good-faith and accuracy statements signed under penalty of perjury. Once the claimant confirms by email, the photo is removed and its municipality is told. The claimant can withdraw the claim to restore the photo; anyone who disagrees with a claim takes it up with the claimant directly. Unconfirmed claims are handled as ordinary flags. The project registers a DMCA designated agent.
- **AR overlay (late stage):** at a photo's spot, lay the original or colorized photo over the live camera view, adjusting transparency, position, size and rotation. Automatic alignment may follow.

## Admin panel

One panel at `admin.theold.town`. The admin manages everything. Each municipality may also have representatives, created and removed by the admin, who see only their own municipality and can publish directly without approval. A removed representative's photos stay published and belong to the municipality.

- **Dashboard and alerts:** counts of municipalities, photos (draft, published, unlocated), original and colorized images, open flags and storage used. Flags and alerts are also emailed.
- **Municipalities:** create, edit, publish and archive. Settings are name, state or region, country, subdomain, description, cover photo, languages, plan (free or paid, which the admin can override to grant any paid features free), map tile areas, and a default map view set by panning and zooming a live map. A new municipality is found by typing its name, with suggestions from a local copy of the US Census list of places; its official outline is fetched and becomes its first tile area and default view. The admin or the municipality's representative draws one or more tile areas on the map (a downtown, an outlying village). The map shows detail within those areas and the surrounding region when zoomed out. Tiles are regenerated when the areas change.
- **Photos:** upload originals plus restored and colorized versions, edit metadata and text, assign a municipality, record source and rights, preview, save as draft, publish, unpublish or archive. Editors can record the subject’s current status as Standing (largely unchanged), Altered (much changed, moved or rebuilt), Gone (demolished or destroyed) or Unknown (the default).
- **AI restoration (optional):** when a restoration engine is set up, one click creates a restored version (fading, yellowing, color casts and contrast corrected) or a colorized version of a photo. Only color is taken from the AI, working on a small copy, and laid over the stored photo, so every detail stays as photographed. Results are new labelled versions, never replacements, and must be checked against the original before publishing. If the engine is missing or not working, the feature is not offered. This is the only feature that edits images with AI.
- **Upload check (optional):** with a Google Cloud Vision key, each upload is checked for matches elsewhere on the web and for inappropriate content. Matches warn but never block.
- **Placing photos:** three points are kept: the subject (where the map marker sits), where the photographer stood, and a safe public viewing spot. Drag the camera to the photographer's spot. Drag the round center handle to aim the cone or pull it farther out for finer control. This extra reach lasts until the placement is reloaded or the camera is cleared. The square handle adjusts the field of view. Advanced contains optional bearing, field of view and tilt fields. Tilt defaults to level. With position and direction set, a photo is AR-ready. Without them it is a tap-to-open point of interest. Photos with unknown locations can stay unpublished until researched.
- **Historical maps:** add georeferenced maps and aerial imagery for each municipality.
- **Albums:** create an album, write its text, and add, order or remove photos.
- **Tours:** add photos and albums; the routing engine orders the stops into the shortest walk between safe viewing spots. Moving a stop recalculates the route, and each stop can have a description.
- **Activity log:** every upload, edit, publish, unpublish and flag decision is recorded with who did it and when. The admin can review and undo representatives' changes.
- **Printable signs:** a QR-code sign for any photo, album or tour, to post at the real location.
- **Policy pages:** privacy policy, terms of use, cookie notice, copyright and takedown policy, and accessibility statement, written in Markdown, stored in the database and linked from every site's footer. The admin edits, previews and publishes new versions; past versions stay viewable with their dates. Representatives accept changed terms at their next sign-in, and the acceptance is recorded. Only essential cookies are set (sign-in and language), so a short notice replaces a consent pop-up.
- **Bulk tools (later):** multi-upload, bulk editing, CSV and GeoJSON import, duplicate detection and collection export.

## Security

Only the admin and representatives sign in; the public sites have no accounts or registration. Public accounts may come later only if a feature needs them.

- **Sign-in:** email and password, designed to work well with password managers. There is no public sign-up.
- **Accounts:** one admin to start. The admin invites representatives by email; the single-use invite link lets them set their own password. Passwords must be at least 12 characters and are hashed with Argon2id, and repeated failed sign-ins are slowed down.
- **Recovery:** the admin is set up and recovered only with command-line tools run with authorized server access. They create the admin, reset the password and end sessions. There is no web-based bypass. Representatives reset their password with a short-lived, single-use emailed link, or the admin resets it.

## Technical design

One modular Python application, sized for a small project (no microservices), serves the admin panel and every public site from one database and one image store.

- **Subdomains:** wildcard DNS and TLS cover every municipality; its subdomain goes live when it is published.
- **Images:** The Old Town is a website, not an archive. Every upload larger than a set size (2,400 px on the long edge by default) is scaled down on upload, and only that copy is kept; municipalities keep their own full-resolution scans. A photo's content is never otherwise altered, and each version is a separate file linked to the photo. Images are stored and served as WebP (link previews use one JPEG copy). Web copies in several smaller sizes are generated with embedded location and device data (EXIF) removed. Images live on local disk or off-site storage, chosen per site. Each municipality gets its own folder in storage, so storage and bandwidth can be tracked per municipality: one private bucket for stored images, and one public bucket behind the CDN for web copies and map tiles (or folders on local disk). Its map tiles, cut to the tile areas it chose, go in its folder.
- **Performance:** responsive, lazy-loaded images, marker clustering, spatial queries and caching; it must run well on phones and ordinary connections.
- **Search engines:** photo and album pages are listed in a sitemap.
- **Backups:** database and image backups, data export and documented restore steps.

### Stack (preliminary)

Optional services are switched on by setting their keys in `.env`; storage and email settings live there too.

| Part | Choice |
| --- | --- |
| App | Python with FastAPI; server-rendered Jinja templates, with JavaScript used wherever it helps (self-hosted, loaded only on pages that need it) |
| Maps | MapLibre GL JS (open source) with self-hosted OpenStreetMap vector tiles (such as Protomaps PMTiles), cut to each municipality's area straight from Protomaps' published builds and stored in its folder |
| Walking routes | Valhalla (open source, self-hosted, OpenStreetMap data): optimized stop order and pedestrian routes |
| Database | PostgreSQL with PostGIS |
| Background jobs | Celery with Redis |
| Image storage | Local disk, or off-site S3-compatible storage (such as Backblaze B2, Cloudflare R2 or Amazon S3), a private and a public bucket, with a folder per municipality |
| Sign-in | Email and password; Argon2id-hashed passwords; server-side sessions |
| Email | Hosted sending service (such as Amazon SES or Postmark) over SMTP; no mail server to run |
| Translation | gettext (Babel) for interface text; optional Google Cloud Translation for content |
| Upload check | Optional Google Cloud Vision (Web Detection, SafeSearch) |
| AI restoration | Optional; a built-in script, a self-hosted open-source model or a hosted AI service, chosen by comparing accuracy, cost and data handling. Only color is taken from the AI and laid over the stored photo's detail |
| CAPTCHA | Self-hosted, open-source proof-of-work (such as ALTCHA): no tracking, no puzzles |
| AR | Browser camera first; three.js with LocAR.js for automatic placement later |
| Historical map prep | QGIS |
| Code and hosting | Git and GitHub; native install on a Linux server (no Docker): a Python 3.12 virtual environment, systemd and nginx as the HTTPS proxy |

### Data model

| Entity | Holds |
| --- | --- |
| Municipality | Town or city settings, including languages and plan |
| Photograph | The photo record, its text and the subject’s current status (`standing`, `altered`, `gone` or `unknown`) |
| Image asset | One file: original, restored, colorized or present-day |
| Geographic location | Subject, camera (position, direction, view width, tilt) and safe viewing spot |
| Archival source | Provenance and attribution |
| Historical map | A georeferenced map or aerial image |
| Album | A titled, ordered group of photos with its own text |
| Walking tour | Ordered stops, one per photo |
| Flag | Reason, note and status; claimant details for copyright claims |
| Policy document | One dated version of a policy page in Markdown, plus records of who accepted which terms |
| User | The admin or a representative: email, password hash and, for a representative, their municipality |

## Historical standards

Every published photo is honest about what is original, what is interpreted and what is unknown.

- Never overwrite an original with a restored or colorized version.
- No photo is published without its source, its rights (tracked per photo, separately from the software license) and a short visual description for screen readers.
- Colorize with natural, lifelike color, not sepia or vintage effects, keeping the composition, buildings, signs and people intact.
- Label AI restoration and colorization, check them against the original before publishing, and present colorized photos as interpretation, not true color.
- Mark estimated dates, locations and directions as estimates; leave unknowns unknown rather than guessing.

## Roadmap

Four phases: the interactive map first, augmented reality last. Every feature in this document appears in one phase.

1. **Core platform:** shared app and subdomains; sign-in and command-line recovery; dashboard and activity log; municipality setup; photo upload, publishing and placement; public map with self-hosted tiles, search, filters and clustering; photo pages with original and colorized versions, link previews and a sitemap; public flags; web image copies with hidden data removed; backups; license chosen and policy pages published before public release.
2. **Historical exploration:** albums, timeline, camera-direction arrows and then-and-now views; restored and present-day versions with zoom; historical map and aerial overlays; nearby photos and directions to safe viewing spots; optional upload check; optional AI restoration and colorization; bulk tools.
3. **Tours, representatives and expansion:** walking tours with offline saving; representatives invited by email, with emailed password reset; more municipalities, the homepage map, translations and printable signs; self-hosting guide, a scripted native install package and data export; municipality profiles with a contact form.
4. **Augmented reality and 3D (late stage):** camera overlays with manual alignment; automatic alignment and advanced camera positioning; 3D historical reconstruction.

## MVP acceptance criteria

The first release is done when the admin, without touching code or the database, can:

1. Sign in with an email and password.
2. Create a municipality and assign its subdomain.
3. Set its default map center and zoom.
4. Upload a photo, add its metadata and coordinates, and optionally add a colorized version.
5. Publish the photo.
6. Open the municipality's public site without signing in and see the photo at its map location.

The same steps must work for every later municipality, and a lost admin password must be recoverable with the server-side tools.
