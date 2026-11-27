# termux-geosearch

Find local photos by place name, using only free OpenStreetMap services.

Type a place ("Fort Santiago, Manila"), get your photos within N km, sorted by
distance. Forward geocoding via Nominatim; your photo coordinates never leave
the device — only the place-name string you type is sent.

## Requirements

- Termux with `python3` and `exiftool` (`pkg install exiftool`)
- Note: the Termux `exiftool` package installs Perl modules under a newer
  `site_perl` than the active `Perl`. `geosearch.py` works around this by
  setting `PERL5LIB` itself. To fix plain `exiftool` in your shell too, run
  `pkg upgrade perl`.

## Usage

```bash
# 1. build the coordinate index (first run on a large library: ~10 min)
python3 geosearch.py index

# 2. search
python3 geosearch.py near "Fort Santiago, Manila" --radius 3
python3 geosearch.py near "harbour square" --pick 3 --radius 2 --paths
python3 geosearch.py near --latlon 14.5894,120.9751 --radius 1

# export pins to a map (Organic Maps, OSMAnd, geojson.io)
python3 geosearch.py near "Fort Santiago" --radius 3 --geojson ~/fs.geojson

# browse results as an image contact sheet in the browser
python3 geosearch.py near "harbour square" --pick 3 --radius 0.2 --web
```

## Viewing results (`--web`)

Builds an HTML contact sheet and serves it on loopback:

- Thumbnails are the **embedded EXIF thumbnails** (~9 KB each), not re-encoded
  copies, so a 100-photo result is about 1.5 MB instead of 230 MB.
- Tapping a tile opens the **full-resolution original** straight from
  `/storage/emulated/0`, so there are no duplicate files on disk.
- Videos get a placeholder tile linking to the MP4 (no frame extraction yet).
- The server binds **127.0.0.1 only** and is rooted at `/storage/emulated/0`,
  because the gallery app can only follow links within that root. It is not
  reachable from your LAN, but it does mean any localhost client could read
  the tree while running.
- Pages live in `/storage/emulated/0/.geosearch/<query>-r<radius>/`. The dot
  prefix keeps MediaStore and your gallery apps from indexing the scratch files.

Keep Termux alive while browsing:

```bash
termux-wake-lock        # in another session
python3 geosearch.py near "..." --web
```

Press Ctrl-C to stop. Use `--no-serve` to only generate the page, `--port N`
to change the port (default 8765).

## Flags

| Flag | Meaning |
|---|---|
| `--radius N` | search radius in **km** (default 2) |
| `--pick N` | choose the Nth geocode match (list printed on stderr) |
| `--latlon L,L` | skip geocoding, use coordinates |
| `--paths` | show full file paths |
| `--limit N` | cap results |
| `--geojson FILE` | write results as GeoJSON |
| `--web` | build HTML contact sheet + serve on 127.0.0.1 |
| `--no-serve` | with `--web`: generate the page, skip the server |
| `--port N` | with `--web`: port (default 8765) |

## Notes

- Nominatim is rate-limited to 1 request/sec and geocode results are cached in
  `~/.cache/photo-geosearch/geocode.json`.
- The index is a snapshot; re-run `index` to pick up new photos.
- Vague place names geocode to a single centroid — anchor on a landmark for a
  meaningful radius search.
