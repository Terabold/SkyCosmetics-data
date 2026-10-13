"""Builds v1/supplement.json: skins, styles and animation timings SkyCosmetics players get without a mod update.

Sources, all public:
  * the NEU repo (the primary catalog the mod already reads; anything it has is left out here),
  * Hypixel's items resource (no key): skin items with their name, rarity and texture, often before NEU has them,
  * every page of Hypixel's auction house (no key): skin items, skinned pets and styles of swappable helmet skins,
    with the real texture Hypixel gave the item,
  * curated/: skins and timings measured in game and reviewed by hand.

Only Mojang skin textures are written, and an auction texture is published only where it cannot be a single frame
of an animation (those come from NEU or curated recordings). The output is deterministic: it changes only when the
data does, so the workflow commits only real changes.

Usage: python build_supplement.py --neu <NEU repo folder or zip> [--root <data repo folder>] [--offline <dir>]
"""
import argparse
import base64
import gzip
import io
import json
import os
import re
import struct
import sys
import time
import urllib.request
import zipfile

API = "https://api.hypixel.net/v2"
UA = {"User-Agent": "SkyCosmetics-data (github.com/Terabold/SkyCosmetics-data)"}
TEXTURE_URL = re.compile(r"^https?://textures\.minecraft\.net/texture/[0-9a-fA-F]{32,128}$")
VALID_ID = re.compile(r"^[A-Za-z0-9_;:.-]{1,128}$")
FORMAT = re.compile(r"§.")
TIER_COLOR = {"COMMON": "#FFFFFF", "UNCOMMON": "#55FF55", "RARE": "#5555FF", "EPIC": "#AA00AA", "LEGENDARY": "#FFAA00",
              "MYTHIC": "#FF55FF", "DIVINE": "#55FFFF", "SUPREME": "#55FFFF", "SPECIAL": "#FF5555", "VERY_SPECIAL": "#FF5555",
              "ULTIMATE": "#AA0000"}
SWAPPABLE = re.compile(r"swaps this helmet's skin through (\d+)", re.I)


# ------------------------------------------------------------------------------------------------ helpers ---

def get_json(url, offline=None, name=None, tries=4):
    if offline:
        with open(os.path.join(offline, name), encoding="utf-8") as f:
            return json.load(f)
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={**UA, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                return json.loads(data)
        except Exception as e:  # network hiccup or a page that changed under us: try again
            if attempt == tries - 1:
                raise
            time.sleep(2 + attempt * 3)


def texture_url(value):
    try:
        j = json.loads(base64.b64decode(value + "=" * (-len(value) % 4)).decode("utf-8", "ignore"))
        url = j["textures"]["SKIN"]["url"]
        return url if TEXTURE_URL.match(url) else None
    except Exception:
        return None


def texture_hash(value):
    url = texture_url(value)
    return url.rsplit("/", 1)[-1].lower() if url else None


def strip(text):
    return FORMAT.sub("", text or "").strip()


def nbt(data):
    """A minimal NBT reader for auction item_bytes (gzip, big-endian)."""
    s = io.BytesIO(data)

    def rd(n):
        return s.read(n)

    def payload(t):
        if t == 1: return struct.unpack(">b", rd(1))[0]
        if t == 2: return struct.unpack(">h", rd(2))[0]
        if t == 3: return struct.unpack(">i", rd(4))[0]
        if t == 4: return struct.unpack(">q", rd(8))[0]
        if t == 5: return struct.unpack(">f", rd(4))[0]
        if t == 6: return struct.unpack(">d", rd(8))[0]
        if t == 7: return rd(struct.unpack(">i", rd(4))[0])
        if t == 8: return rd(struct.unpack(">H", rd(2))[0]).decode("utf-8", "replace")
        if t == 9:
            et = rd(1)[0]
            return [payload(et) for _ in range(struct.unpack(">i", rd(4))[0])]
        if t == 10:
            d = {}
            while True:
                tt = rd(1)[0]
                if tt == 0: return d
                name = rd(struct.unpack(">H", rd(2))[0]).decode("utf-8", "replace")
                d[name] = payload(tt)
        if t == 11: n = struct.unpack(">i", rd(4))[0]; return list(struct.unpack(">%di" % n, rd(4 * n)))
        if t == 12: n = struct.unpack(">i", rd(4))[0]; return list(struct.unpack(">%dq" % n, rd(8 * n)))
        raise ValueError("NBT tag %d" % t)

    t = rd(1)[0]
    rd(struct.unpack(">H", rd(2))[0])
    return payload(t)


def title(skin_id):
    return " ".join(w.capitalize() for w in skin_id.split("_"))


# ------------------------------------------------------------------------------------------------- inputs ---

class Neu:
    """What the NEU repo already has: item ids, every texture it shows, animated and swappable skins."""

    def __init__(self, path):
        self.ids, self.textures, self.animated, self.swappable, self.names = set(), set(), set(), set(), {}
        files = self._files(path)
        tex = re.compile(r'Value:\\"([A-Za-z0-9+/=]+)\\"')
        for name, read in files:
            if name.startswith("items/") and name.endswith(".json"):
                item_id = name[6:-5]
                self.ids.add(item_id)
                raw = read()
                for m in tex.finditer(raw):
                    h = texture_hash(m.group(1))
                    if h: self.textures.add(h)
                try:
                    o = json.loads(raw)
                except ValueError:
                    continue
                lore = " ".join(strip(l) for l in o.get("lore", []) if isinstance(l, str))
                self.names[item_id] = strip(o.get("displayname", ""))
                if "animated" in lore.lower(): self.animated.add(item_id)
                if SWAPPABLE.search(lore): self.swappable.add(item_id)
            elif name == "constants/animatedskulls.json":
                skins = json.loads(read()).get("skins", {})
                for skin_id, entry in skins.items():
                    self.animated.add(skin_id)
                    for frame in entry.get("textures", []):
                        h = texture_hash(frame.split(":", 1)[-1])
                        if h: self.textures.add(h)
        if len(self.ids) < 1000:
            raise SystemExit("the NEU repo at %s looks incomplete (%d items)" % (path, len(self.ids)))

    @staticmethod
    def _files(path):
        if os.path.isdir(path):
            for root, _, names in os.walk(path):
                for n in names:
                    full = os.path.join(root, n)
                    rel = os.path.relpath(full, path).replace(os.sep, "/")
                    yield rel, (lambda f=full: open(f, encoding="utf-8", errors="replace").read())
        else:
            z = zipfile.ZipFile(path)
            for info in z.infolist():
                rel = info.filename.split("/", 1)[1] if "/" in info.filename else info.filename
                yield rel, (lambda i=info: z.read(i).decode("utf-8", "replace"))

    def is_animated(self, skin_id):
        return skin_id in self.animated or any(a.startswith(skin_id + "_") for a in self.animated)


# ------------------------------------------------------------------------------------------------- build ---

def still(name, color, kind, texture, use="HELMET", swappable=0):
    return {"name": name[:64], "color": color, "kind": kind, "texture": texture, "use": use, "swappable": swappable}


def use_of(lore):
    m = re.search(r"can be applied to ([^.]*)", lore)
    if not m: return "OTHER"
    target = m.group(1)
    return "ORB" if "Power Orb" in target else "OTHER" if "Backpack" in target else "HELMET"


def build(neu, items, auctions, curated_skins, curated_timings):
    skins, seen = {}, {}

    def add(skin_id, entry, source):
        h = texture_hash(entry["texture"])
        if not h or not VALID_ID.match(skin_id) or skin_id in neu.ids or h in neu.textures: return
        if skin_id in skins or h in seen: return
        skins[skin_id] = entry
        seen[h] = source

    # Reviewed in-game observations first: their names and styles are Hypixel's own.
    for skin_id, e in sorted(curated_skins.items()):
        if isinstance(e, dict) and texture_url(e.get("texture", "")):
            add(skin_id, still(e.get("name", title(skin_id)), e.get("color", "#FF55FF"), e.get("kind", "SKIN"),
                               e["texture"], e.get("use", "HELMET"), int(e.get("swappable", 0))), "curated")

    # Hypixel's item list: skin items, sometimes before they are released.
    for it in items:
        item_id = it.get("id", "")
        if "SKIN" not in item_id or "skin" not in it: continue
        value = it["skin"]["value"] if isinstance(it["skin"], dict) else it["skin"]
        name = strip(it.get("name", "")) or title(item_id)
        kind = "PET_SKIN" if item_id.startswith("PET_SKIN_") else "SKIN"
        if kind == "PET_SKIN":
            # The API joins a pet skin's style and pet ("PinkElephant"); NEU calls it "Pink Elephant Skin".
            name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
            if not name.endswith(" Skin"): name += " Skin"
        use = "ORB" if "Power Orb" in name else "HELMET"
        add(item_id, still(name, TIER_COLOR.get(it.get("tier", ""), "#FF55FF"), kind, value, use), "items")

    # The auction house: what players list right now, with the texture Hypixel gave each item.
    pet_skins = {}
    for a in auctions:
        try:
            root = nbt(gzip.decompress(base64.b64decode(a["item_bytes"])))
            tag = root["i"][0].get("tag", {})
            ea = tag.get("ExtraAttributes", {})
            value = tag["SkullOwner"]["Properties"]["textures"][0]["Value"]
        except Exception:
            continue
        item_id = ea.get("id", "")
        lore = strip(a.get("item_lore", "")).replace("\n", " ")
        color = TIER_COLOR.get(a.get("tier", ""), "#FF55FF")
        if "SKIN" in item_id and item_id != "PET":
            kind = "PET_SKIN" if item_id.startswith("PET_SKIN_") else "SKIN"
            sw = SWAPPABLE.search(lore)
            add(item_id, still(strip(a.get("item_name", "")) or title(item_id), color, kind, value,
                               use_of(lore) if kind == "SKIN" else "HELMET", int(sw.group(1)) if sw else 0), "auctions")
        elif item_id == "PET":
            try:
                pet = json.loads(ea.get("petInfo", "{}"))
            except ValueError:
                continue
            if pet.get("skin"): pet_skins.setdefault("PET_SKIN_" + pet["skin"], value)
        elif isinstance(ea.get("skin"), str):
            family = ea["skin"]
            # A swappable, still skin's other styles; an animated skin's texture here is just one of its frames.
            if family in neu.swappable and not neu.is_animated(family) and texture_hash(value):
                h = texture_hash(value)
                add(family + "_STYLE_" + h[:10].upper(), still(neu.names.get(family, title(family)) + " (New style)",
                    color, "VARIANT", value), "auctions")
    for skin_id, value in sorted(pet_skins.items()):
        if not neu.is_animated(skin_id):
            add(skin_id, still(title(skin_id[len("PET_SKIN_"):]) + " Skin", "#FF55FF", "PET_SKIN", value), "pets")

    timings = {}
    for skin_id, t in sorted(curated_timings.items()):
        ticks = t.get("ticksPerTexture") if isinstance(t, dict) else None
        if VALID_ID.match(skin_id) and isinstance(ticks, list) and 2 <= len(ticks) <= 100 \
                and all(isinstance(x, int) and 1 <= x <= 1200 for x in ticks):
            timings[skin_id] = {"frames": len(ticks), "ticksPerTexture": ticks}
    return skins, timings, seen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--neu", required=True)
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--offline", help="read items.json and ah<N>.json from this folder instead of the API")
    args = ap.parse_args()

    neu = Neu(args.neu)
    items = get_json(API + "/resources/skyblock/items", args.offline, "items.json")["items"]
    first = get_json(API + "/skyblock/auctions?page=0", args.offline, "ah0.json")
    auctions = list(first["auctions"])
    for page in range(1, min(int(first.get("totalPages", 1)), 200)):
        try:
            auctions += get_json(API + "/skyblock/auctions?page=%d" % page, args.offline, "ah%d.json" % page)["auctions"]
        except Exception as e:  # auctions end while we read, so the last pages can vanish: use what was read
            print("auction page %d skipped: %s" % (page, e))
        if not args.offline: time.sleep(0.25)

    def curated(name):
        p = os.path.join(args.root, "curated", name)
        return json.load(open(p, encoding="utf-8")).get("skins", {}) if os.path.exists(p) else {}

    skins, timings, seen = build(neu, items, auctions, curated("skins.json"), curated("timings.json"))
    body = {"format": "skycosmetics-supplement", "version": 1,
            "about": "Skins and animation timings published for SkyCosmetics between releases. 'skins' uses the "
                     "mod's captured.json format, 'timings' its timings.json format. NEU repo entries always win.",
            "skins": dict(sorted(skins.items())), "animated": {}, "timings": timings}
    out = os.path.join(args.root, "v1", "supplement.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    old = None
    if os.path.exists(out):
        try:
            old = json.load(open(out, encoding="utf-8"))
        except ValueError:
            old = None
    if old is not None and {k: v for k, v in old.items() if k != "generatedAt"} == body:
        print("unchanged: %d skins, %d timings" % (len(skins), len(timings)))
        return
    body["generatedAt"] = int(time.time() * 1000)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(body, f, indent=1, ensure_ascii=False, sort_keys=False)
        f.write("\n")
    by = {}
    for src in seen.values(): by[src] = by.get(src, 0) + 1
    print("wrote %d skins (%s), %d timings" % (len(skins), ", ".join("%s %d" % kv for kv in sorted(by.items())), len(timings)))


if __name__ == "__main__":
    sys.exit(main())
