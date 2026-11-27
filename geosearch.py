#!/usr/bin/env python3
"""
geosearch.py - find local photos near a place name, using only free OSM services.

  index   : scan media dirs with exiftool -> cached coordinate index
  near    : geocode a place name (Nominatim/OSM) -> filter + sort photos by distance

No accounts, no uploads. Coordinates of your photos never leave the device;
only the place-name string you ask about is sent to Nominatim.
"""
import argparse
import concurrent.futures
import csv
import functools
import glob
import html
import http.server
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request

CACHE = os.path.expanduser("~/.cache/photo-geosearch")
INDEX = os.path.join(CACHE, "index.jsonl")
GEOCACHE = os.path.join(CACHE, "geocode.json")
THUMB_CACHE = os.path.join(CACHE, "thumbs")
DEFAULT_ROOTS = ["/storage/emulated/0/DCIM", "/storage/emulated/0/Pictures"]
# gallery pages are served from shared storage root so <a href> reaches originals;
# ".geosearch" is dot-prefixed so MediaStore/gallery apps ignore the scratch files
GALLERY_ROOT = "/storage/emulated/0"
GALLERY_DIRNAME = ".geosearch"
VIDEO_EXT = {".mp4", ".mov", ".3gp", ".m4v"}
EXTS = "jpg jpeg heic heif png webp dng tif tiff mp4 mov 3gp".split()
# Nominatim policy: identify yourself, stay under 1 req/sec.
UA = "termux-photo-geosearch/1.0 (personal single-user tool)"
NOMINATIM = "https://nominatim.openstreetmap.org/search"


def die(msg, code=1):
    print("error: " + msg, file=sys.stderr)
    sys.exit(code)


def exiftool_env():
    """Termux ships exiftool under a newer perl site_perl than the active perl."""
    env = dict(os.environ)
    pms = glob.glob("/data/data/com.termux/files/usr/lib/perl5/site_perl/*/Image/ExifTool.pm")
    if pms and "PERL5LIB" not in env:
        # .../site_perl/<perlver>/Image/ExifTool.pm -> .../site_perl/<perlver>
        env["PERL5LIB"] = os.path.dirname(os.path.dirname(pms[0]))
    return env


def cmd_index(args):
    os.makedirs(CACHE, exist_ok=True)
    roots = args.roots or DEFAULT_ROOTS
    roots = [r for r in roots if os.path.isdir(r)]
    if not roots:
        die("no media roots found")

    extargs = []
    for e in EXTS:
        extargs += ["-ext", e]

    cmd = ["exiftool", "-r", "-fast", "-csv", "-n", "-m",
           "-charset", "filename=UTF8"] + extargs + [
        "-GPSLatitude", "-GPSLongitude",
        "-GPSLatitudeRef", "-GPSLongitudeRef",
        "-DateTimeOriginal", "-CreateDate", "-Model", "-SourceFile"] + roots

    print("scanning %d root(s)... (first run on a large library takes a while)" % len(roots),
          file=sys.stderr)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env=exiftool_env(), text=True, errors="replace")

    tmp = INDEX + ".tmp"
    total = kept = 0
    with open(tmp, "w") as out:
        for row in csv.DictReader(proc.stdout):
            total += 1
            if total % 5000 == 0:
                print("  ...%d files, %d geotagged" % (total, kept), file=sys.stderr)
            try:
                lat = float(row.get("GPSLatitude") or "")
                lon = float(row.get("GPSLongitude") or "")
            except ValueError:
                continue
            if (row.get("GPSLatitudeRef") or "").upper().startswith("S"):
                lat = -abs(lat)
            if (row.get("GPSLongitudeRef") or "").upper().startswith("W"):
                lon = -abs(lon)
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                continue
            kept += 1
            out.write(json.dumps({
                "p": row.get("SourceFile"),
                "lat": round(lat, 7), "lon": round(lon, 7),
                "t": row.get("DateTimeOriginal") or row.get("CreateDate") or "",
                "m": row.get("Model") or "",
            }) + "\n")
    proc.wait()
    if proc.returncode not in (0, 1):
        die("exiftool failed (exit %d) - is PERL5LIB correct?" % proc.returncode)
    if total == 0:
        die("exiftool returned no rows - check the exiftool install")
    os.replace(tmp, INDEX)
    print("indexed %d files, %d with GPS -> %s" % (total, kept, INDEX), file=sys.stderr)


def load_index():
    if not os.path.exists(INDEX):
        die("no index yet - run:  python3 geosearch.py index")
    rows = []
    with open(INDEX) as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_geocache():
    try:
        with open(GEOCACHE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_geocache(c):
    os.makedirs(CACHE, exist_ok=True)
    with open(GEOCACHE, "w") as f:
        json.dump(c, f, indent=1)


def geocode(q):
    """Place name -> list of candidate places. Cached, rate-limited to 1 req/sec."""
    cache = load_geocache()
    key = " ".join(q.lower().split())
    if key in cache:
        return cache[key]
    params = urllib.parse.urlencode({
        "q": q, "format": "jsonv2", "limit": 5, "addressdetails": 1,
    })
    req = urllib.request.Request(NOMINATIM + "?" + params, headers={"User-Agent": UA})
    time.sleep(1)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            data = json.load(r)
    except Exception as e:
        die("Nominatim request failed: %s" % e)
    places = []
    for d in data:
        bb = d.get("boundingbox") or []
        places.append({
            "name": d.get("display_name", ""),
            "lat": float(d["lat"]), "lon": float(d["lon"]),
            "type": "%s/%s" % (d.get("class", ""), d.get("type", "")),
            "bbox": [float(x) for x in bb] if len(bb) == 4 else None,
        })
    cache[key] = places
    save_geocache(cache)
    return places


def haversine(lat1, lon1, lat2, lon2):
    R = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def fmt_dist(km):
    return "%.0f m" % (km * 1000) if km < 1 else "%.2f km" % km


def thumb_for(path):
    """Extract the embedded EXIF thumbnail (fast, ~9KB) with a global cache."""
    base = os.path.basename(path)
    cached = os.path.join(THUMB_CACHE, base)
    if os.path.exists(cached) and os.path.getsize(cached) > 0:
        return cached
    try:
        r = subprocess.run(["exiftool", "-q", "-b", "-ThumbnailImage", path],
                           capture_output=True, env=exiftool_env(), timeout=30)
        if r.returncode == 0 and r.stdout[:2] == b"\xff\xd8":
            os.makedirs(THUMB_CACHE, exist_ok=True)
            with open(cached, "wb") as f:
                f.write(r.stdout)
            return cached
    except Exception:
        pass
    return None


def pick_port(preferred):
    for p in range(preferred, preferred + 50):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return 0


PAGE_CSS = """
*{box-sizing:border-box}
body{margin:0;background:#0f0f10;color:#e8e8e8;
     font:14px/1.4 system-ui,-apple-system,sans-serif}
header{position:sticky;top:0;z-index:5;padding:12px 14px;background:#1a1a1cf2;
       border-bottom:1px solid #2c2c2e;backdrop-filter:blur(8px)}
h1{margin:0 0 3px;font-size:15px;font-weight:600}
.meta{color:#8e8e93;font-size:12px}
.grid{display:grid;gap:6px;padding:6px;
      grid-template-columns:repeat(auto-fill,minmax(150px,1fr))}
.t{position:relative;aspect-ratio:16/9;background:#1c1c1e;border-radius:7px;
   overflow:hidden;display:block}
.t img{width:100%;height:100%;object-fit:cover;display:block}
.t .cap{position:absolute;left:0;right:0;bottom:0;padding:3px 6px;
        font-size:10px;color:#fff;background:linear-gradient(transparent,#000c)}
.vid{width:100%;height:100%;display:flex;align-items:center;justify-content:center;
     font-size:22px;background:#242426;color:#8e8e93}
"""


def build_gallery(hits, label, args):
    """Write an HTML contact sheet. Returns (index_path, url_subdir)."""
    slug = re.sub(r"[^a-z0-9]+", "-", (args.place or "coords").lower()).strip("-")[:40]
    slug = "%s-r%g" % (slug or "search", args.radius)
    outdir = os.path.join(GALLERY_ROOT, GALLERY_DIRNAME, slug)
    thumbdir = os.path.join(outdir, "thumbs")
    os.makedirs(thumbdir, exist_ok=True)
    for old in glob.glob(os.path.join(thumbdir, "*")):
        os.remove(old)

    # extract thumbnails in parallel - per-file exiftool, ~0.2s each
    jobs = [(d, r) for d, r in hits if os.path.splitext(r["p"])[1].lower() not in VIDEO_EXT]
    print("extracting %d thumbnail(s)..." % len(jobs), file=sys.stderr)
    extracted = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(thumb_for, r["p"]): r["p"] for _, r in jobs}
        for fut in concurrent.futures.as_completed(futs):
            src = fut.result()
            if src:
                dst = os.path.join(thumbdir, os.path.basename(src))
                if not os.path.exists(dst):
                    shutil.copyfile(src, dst)
                extracted[futs[fut]] = dst

    tiles = []
    for d, r in hits:
        href = urllib.parse.quote(os.path.relpath(r["p"], GALLERY_ROOT))
        when = r["t"].replace(":", "-", 2)[:16] if r["t"] else ""
        cap = "%s &middot; %s" % (fmt_dist(d), when)
        if os.path.splitext(r["p"])[1].lower() in VIDEO_EXT:
            inner = '<div class="vid">&#9654;</div>'
        elif r["p"] in extracted:
            inner = '<img loading="lazy" src="thumbs/%s" alt="">' % urllib.parse.quote(
                os.path.basename(extracted[r["p"]]))
        else:
            inner = '<img loading="lazy" src="/%s" alt="">' % href
        tiles.append('<a class="t" href="/%s" target="_blank" rel="noopener">%s'
                     '<span class="cap">%s</span></a>' % (href, inner, cap))

    page = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>%(title)s</title><style>%(css)s</style></head><body>
<header><h1>%(title)s</h1><div class="meta">%(count)d photo(s) &middot; within %(radius)g km &middot;
%(nthumb)d thumbnails &middot; tap a tile for full size</div></header>
<div class="grid">%(tiles)s</div></body></html>""" % {
        "title": html.escape(label)[:110],
        "css": PAGE_CSS,
        "count": len(hits),
        "radius": args.radius,
        "nthumb": len(extracted),
        "tiles": "\n".join(tiles),
    }
    index_path = os.path.join(outdir, "index.html")
    with open(index_path, "w") as f:
        f.write(page)
    return index_path, "%s/%s/" % (GALLERY_DIRNAME, slug)


def serve_gallery(subdir, port, open_browser=True):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                                directory=GALLERY_ROOT)
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = "http://127.0.0.1:%d/%s" % (port, subdir)
    print("\n" + "=" * 60, file=sys.stderr)
    print("serving %s\n  -> %s" % (GALLERY_ROOT, url), file=sys.stderr)
    print("  (loopback only; Ctrl-C to stop)", file=sys.stderr)
    print("  tip: run 'termux-wake-lock' in another session so Android", file=sys.stderr)
    print("       doesn't kill the server when you switch to the browser", file=sys.stderr)
    print("=" * 60, file=sys.stderr)

    # the socket is already listening, so it is safe to launch the browser now
    if open_browser:
        for tool, arg in (("termux-clipboard-set", url), ("termux-open-url", url)):
            if shutil.which(tool):
                try:
                    subprocess.Popen([tool, arg], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                except Exception:
                    pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped", file=sys.stderr)
    finally:
        httpd.server_close()


def cmd_near(args):
    if args.latlon:
        lat, lon = [float(x) for x in args.latlon.split(",")]
        label = "%.5f,%.5f" % (lat, lon)
        bbox = None
    else:
        if not args.place:
            die("give a place name, or --latlon LAT,LON")
        places = geocode(args.place)
        if not places:
            die("no match for %r" % args.place)
        if args.pick:
            if not 1 <= args.pick <= len(places):
                die("--pick must be 1..%d" % len(places))
            p = places[args.pick - 1]
        else:
            p = places[0]
        lat, lon, label, bbox = p["lat"], p["lon"], p["name"], p["bbox"]
        if len(places) > 1:
            print("matches for %r (using %d):" % (args.place, args.pick or 1), file=sys.stderr)
            for i, c in enumerate(places, 1):
                print("  %s %d) %s  [%s]" % ("*" if i == (args.pick or 1) else " ",
                                             i, c["name"], c["type"]), file=sys.stderr)
        print("using: %s  (%s)\n       %.5f, %.5f" % (label, p["type"], lat, lon),
              file=sys.stderr)

    rows = load_index()
    hits = []
    for r in rows:
        d = haversine(lat, lon, r["lat"], r["lon"])
        if d <= args.radius:
            hits.append((d, r))
    hits.sort(key=lambda x: x[0])

    if args.limit:
        hits = hits[:args.limit]

    print("=" * 78)
    if not hits:
        print("no photos within %.1f km of %s" % (args.radius, label))
        # the top geocode hit is often in the wrong country - check the others
        if not args.latlon and not args.pick and len(places) > 1:
            print("\nthe other matches do have photos nearby:")
            chosen = args.pick or 1
            for i, c in enumerate(places, 1):
                if i == chosen:
                    continue
                n = sum(1 for r in rows
                        if haversine(c["lat"], c["lon"], r["lat"], r["lon"]) <= args.radius)
                if n:
                    print("  %d photo(s) near #%d %s" % (n, i, c["name"]))
            print("\nre-run with:  --pick N")
    else:
        print("%d photo(s) within %.1f km of %s" % (len(hits), args.radius, label))
        print("=" * 78)
        for d, r in hits:
            t = r["t"].replace(":", "-", 2) if r["t"] else "?"
            print("%9s  %-19s  %s" % (fmt_dist(d), t, os.path.basename(r["p"])))
            if args.paths:
                print("           %s" % r["p"])

    if args.geojson:
        feats = [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
            "properties": {"file": r["p"], "time": r["t"], "model": r["m"],
                           "km": round(d, 4)},
        } for d, r in hits]
        fc = {"type": "FeatureCollection", "features": feats}
        with open(args.geojson, "w") as f:
            json.dump(fc, f, indent=1)
        print("\n-> %s (%d points)  open in Organic Maps / geojson.io" %
              (args.geojson, len(feats)), file=sys.stderr)

    if args.web:
        index_path, subdir = build_gallery(hits, label, args)
        print("gallery: %s" % index_path, file=sys.stderr)
        if not args.no_serve:
            serve_gallery(subdir, pick_port(args.port), open_browser=not args.no_open)


def main():
    ap = argparse.ArgumentParser(description="search local photos by place name")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("index", help="scan media dirs for GPS coordinates")
    a.add_argument("--roots", nargs="+", help="dirs to scan (default: DCIM + Pictures)")
    a.set_defaults(func=cmd_index)

    b = sub.add_parser("near", help="find photos near a place")
    b.add_argument("place", nargs="?", help="place name, e.g. 'Fort Santiago, Manila'")
    b.add_argument("--latlon", help="use coordinates instead: LAT,LON")
    b.add_argument("--pick", type=int, help="choose the Nth geocode match (see stderr list)")
    b.add_argument("--radius", type=float, default=2.0, help="km (default 2)")
    b.add_argument("--limit", type=int, default=0, help="max results")
    b.add_argument("--paths", action="store_true", help="show full file paths")
    b.add_argument("--geojson", help="write results to a GeoJSON file")
    b.add_argument("--web", action="store_true",
                   help="build an HTML contact sheet and serve it on 127.0.0.1")
    b.add_argument("--no-serve", action="store_true",
                   help="with --web: generate the page but don't start the server")
    b.add_argument("--port", type=int, default=8765, help="with --web: port (default 8765)")
    b.add_argument("--no-open", action="store_true",
                   help="with --web: don't auto-open the browser/clipboard")
    b.set_defaults(func=cmd_near)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
