# geosearch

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
```

## Flags

| Flag | Meaning |
|---|---|
| `--radius N` | search radius in **km** (default 2) |
| `--pick N` | choose the Nth geocode match (list printed on stderr) |
| `--latlon L,L` | skip geocoding, use coordinates |
| `--paths` | show full file paths |
| `--limit N` | cap results |
| `--geojson FILE` | write results as GeoJSON |

## Notes

- Nominatim is rate-limited to 1 request/sec and geocode results are cached in
  `~/.cache/photo-geosearch/geocode.json`.
- The index is a snapshot; re-run `index` to pick up new photos.
- Vague place names geocode to a single centroid — anchor on a landmark for a
  meaningful radius search.
