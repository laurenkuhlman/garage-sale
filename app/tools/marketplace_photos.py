#!/usr/bin/env python3
"""Download every Marketplace-visible photo into one folder per item slug.

Run in Google Cloud Shell (signed in as the app's owner):
    python3 marketplace_photos.py            # skips sold and hidden items
    python3 marketplace_photos.py --all      # includes sold and hidden items

Uses the same rules as the app's Marketplace view: receipts are never
included, photos unchecked as "In Marketplace" are skipped, the cover photo
is first, then your own photos, then store photos, each by file name.
Photos marked "Hide from public" in the app are never included.
Free ($0) items are never exported, even with --all.
The EXTRA_AT_END photos are added to the end of every folder as
<slug>-z1.jpg, <slug>-z2.jpg ... so they sort after the item's own photos.
Output: ./marketplace-photos/<slug>/<slug>-1.jpg ... and marketplace-photos.zip
"""
import json, os, re, shutil, subprocess, sys, urllib.request

PROJECT = "garage-sale-517601"
RAW = "gs://raw-garage-sale-photos"
OUT = "marketplace-photos"
CACHE = ".marketplace-cache"
# Added to the end of every item's folder (e.g. shots of the whole sale).
EXTRA_AT_END = ["20261213_144044.jpg", "20261213_144112.jpg"]
BASE = f"https://firestore.googleapis.com/v1/projects/{PROJECT}/databases/(default)/documents"


def token():
    return subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()


def value(v):
    """Turn a Firestore REST value into plain Python."""
    if v is None:
        return None
    k, x = next(iter(v.items()))
    if k == "nullValue":
        return None
    if k == "integerValue":
        return int(x)
    if k == "arrayValue":
        return [value(i) for i in x.get("values", [])]
    if k == "mapValue":
        return {a: value(b) for a, b in x.get("fields", {}).items()}
    return x  # stringValue, doubleValue, booleanValue, timestampValue


def collection(name, tok):
    docs, page = {}, ""
    while True:
        url = f"{BASE}/{name}?pageSize=300" + (f"&pageToken={page}" if page else "")
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}"})
        data = json.load(urllib.request.urlopen(req))
        for d in data.get("documents", []):
            docs[d["name"].rsplit("/", 1)[1]] = {k: value(v) for k, v in d.get("fields", {}).items()}
        page = data.get("nextPageToken")
        if not page:
            return docs


def kind_of(f, photos):
    k = (photos.get(f) or {}).get("kind")
    if k:
        return k
    if re.match(r"(?i)^screencapture", f):
        return "receipt"
    return "mine" if re.match(r"^\d{8}_\d{6}", f) else "store"


def private(f, photos):
    return bool((photos.get(f) or {}).get("private"))


def is_free(it):
    """Asking price, else suggested price, is 0. Free items are never posted."""
    p = it.get("askingPrice")
    if p in (None, ""):
        p = it.get("suggestedPrice")
    try:
        return p not in (None, "") and float(p) == 0
    except (TypeError, ValueError):
        return False


def plan(items, photos, files, include_all=False, extra=()):
    """slug -> (ordered item photos, extra photos for the end)."""
    extra = [f for f in extra if f in files and not private(f, photos)]
    out = {}
    for slug, it in sorted(items.items()):
        sold = it.get("soldPrice") not in (None, "")
        if is_free(it):
            continue
        if not include_all and (it.get("hidden") or sold):
            continue
        ex, cover = set(it.get("fbExclude") or []), it.get("fbCover")
        ph = [f for f in files if slug in ((photos.get(f) or {}).get("slugs") or [])
              and kind_of(f, photos) != "receipt" and f not in ex and not private(f, photos)]
        ph.sort(key=lambda f: (f != cover, kind_of(f, photos) != "mine", f))
        if ph:
            out[slug] = (ph, [f for f in extra if f not in ph])
    return out


def main():
    include_all = "--all" in sys.argv
    tok = token()
    print("Reading items and photo tags from Firestore…")
    items, photos = collection("items", tok), collection("photos", tok)
    lines = subprocess.check_output(["gcloud", "storage", "ls", RAW + "/"], text=True).splitlines()
    files = sorted(f.strip()[len(RAW) + 1:] for f in lines if f.strip().startswith(RAW + "/") and not f.strip().endswith("/"))
    p = plan(items, photos, files, include_all, EXTRA_AT_END)
    gone = [f for f in EXTRA_AT_END if f not in files]
    if gone:
        print("Not in the bucket, so not added:", ", ".join(gone))
    need = sorted({f for ph, ex in p.values() for f in ph + ex})
    print(f"{len(p)} items, {len(need)} photos to download")
    os.makedirs(CACHE, exist_ok=True)
    missing = [f for f in need if not os.path.exists(os.path.join(CACHE, f))]
    if missing:
        subprocess.run(["gcloud", "storage", "cp", "-I", CACHE + "/"],
                       input="\n".join(f"{RAW}/{f}" for f in missing), text=True, check=True)
    shutil.rmtree(OUT, ignore_errors=True)
    for slug, (ph, ex) in p.items():
        os.makedirs(os.path.join(OUT, slug))
        for tag, fs in (("", ph), ("z", ex)):
            for k, f in enumerate(fs, 1):
                ext = f.rsplit(".", 1)[-1].lower().replace("jpeg", "jpg")
                shutil.copy2(os.path.join(CACHE, f), os.path.join(OUT, slug, f"{slug}-{tag}{k}.{ext}"))
    shutil.make_archive(OUT, "zip", ".", OUT)
    print(f"Done: {OUT}/ ({len(p)} folders) and {OUT}.zip")


if __name__ == "__main__":
    main()
