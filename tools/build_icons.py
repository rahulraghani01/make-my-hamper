"""Builds a small Font Awesome bundle for the storefront with only the icons the site uses.

    python tools/build_icons.py

Scans the storefront templates and JS for "fa-..." names, then writes:
  myapp/static/assets/css/icons.min.css      (instead of the 511 KB all-fontawesome.min.css)
  myapp/static/assets/fonts/mmh-icons-*.woff (fonts cut down to the used glyphs, ~1.2 MB -> a few KB)

Run it again whenever you use a new icon in a template. The admin keeps the full icon set.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "myapp" / "static" / "assets"
SRC_CSS = STATIC / "css" / "all-fontawesome.min.css"
OUT_CSS = STATIC / "css" / "icons.min.css"
FONTS = STATIC / "fonts"

SCAN = [p for p in (ROOT / "myapp" / "templates").rglob("*.html") if "admin" not in p.parts] + [
    STATIC / "js" / name for name in ("hampers.js", "hami.js", "builder.js")]
STYLES = {  # font file -> (family, weight) used by the storefront
    "fa-regular-400": ("Font Awesome 6 Pro", 400),
    "fa-solid-900": ("Font Awesome 6 Pro", 900),
    "fa-brands-400": ("Font Awesome 6 Brands", 400),
}


def used_names():
    names = set()
    for path in SCAN:
        names |= set(re.findall(r"\bfa-([a-z0-9]+(?:-[a-z0-9]+)*)", path.read_text(encoding="utf-8", errors="ignore")))
    return names


def split_rules(css):
    """Top-level rules, keeping @-blocks (keyframes, media) whole."""
    rules, depth, start = [], 0, 0
    for i, ch in enumerate(css):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                rules.append(css[start:i + 1].strip())
                start = i + 1
    return rules


def main():
    css = SRC_CSS.read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    names = used_names()
    icon_rule = re.compile(r'^((?:\.fa-[a-z0-9-]+:{1,2}before,?)+)\{content:"\\([0-9a-f]+)"\}$')
    keep, codepoints = [], set()
    for rule in split_rules(css):
        m = icon_rule.match(rule)
        if m:
            sels = [s for s in m.group(1).split(",") if s]
            wanted = [s for s in sels if re.match(r"\.fa-([a-z0-9-]+):", s).group(1) in names]
            if wanted:
                keep.append(",".join(wanted) + '{content:"\\' + m.group(2) + '"}')
                codepoints.add(int(m.group(2), 16))
            continue
        if rule.startswith("@font-face"):
            continue  # replaced below
        if re.match(r"^(\.fa-duotone|\.fad|\.fa-sharp|\.fass|\.fasr|\.fasl|\.fast|\.fa-light|\.fal|\.fa-thin|\.fat)", rule):
            continue
        keep.append(rule)

    from fontTools import subset
    from fontTools.ttLib import TTFont
    faces = []
    for stem, (family, weight) in STYLES.items():
        font = TTFont(FONTS / f"{stem}.ttf")
        cmap = font.getBestCmap()
        glyphs = sorted(cp for cp in codepoints if cp in cmap)
        out = FONTS / f"mmh-icons-{stem.split('-')[1]}.woff"
        options = subset.Options()
        options.flavor = "woff"
        options.layout_features = ["*"]
        options.notdef_outline = True
        subsetter = subset.Subsetter(options)
        subsetter.populate(unicodes=glyphs)
        subsetter.subset(font)
        font.flavor = "woff"
        font.save(out)
        faces.append(f'@font-face{{font-family:"{family}";font-style:normal;font-weight:{weight};font-display:block;'
                     f'src:url(../fonts/{out.name}) format("woff")}}')
        print(f"  {out.name}: {len(glyphs)} glyphs, {out.stat().st_size // 1024} KB")

    header = "/* Font Awesome Pro 6.5.2 (commercial licence) - storefront subset built by tools/build_icons.py */\n"
    OUT_CSS.write_text(header + "\n".join(faces + keep), encoding="utf-8")
    missing = sorted(n for n in names if not re.search(r"\.fa-" + re.escape(n) + r"[:{,]", OUT_CSS.read_text()))
    print(f"icons.min.css: {OUT_CSS.stat().st_size // 1024} KB, {len(codepoints)} icons")
    # utility names (fa-spin, fa-2x ...) live in the kept base rules; anything else is a real miss
    real_missing = [n for n in missing if n not in {"solid", "regular", "brands", "light", "thin", "duotone"}
                    and not re.search(r"\.fa-" + re.escape(n) + r"\b", OUT_CSS.read_text())]
    if real_missing:
        print("WARNING - not found in Font Awesome:", ", ".join(real_missing))


if __name__ == "__main__":
    sys.exit(main())
