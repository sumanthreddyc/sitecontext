"""Turn orbit_####.png frames (from render_blender.py --orbit) into a looping GIF.

python examples/make_gif.py out_dir [--width 800] [--fps 15] [--colors 64]
"""

import sys
from pathlib import Path

from PIL import Image

args = sys.argv[1:]
folder = Path(args[0])
width = int(args[args.index("--width") + 1]) if "--width" in args else 800
fps = float(args[args.index("--fps") + 1]) if "--fps" in args else 15.0
colors = int(args[args.index("--colors") + 1]) if "--colors" in args else 64
frames = sorted(folder.glob("orbit_*.png"))
if not frames:
    raise SystemExit(f"no orbit_*.png in {folder}")
imgs = []
for p in frames:
    im = Image.open(p).convert("RGB")
    im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    imgs.append(im)
# one shared palette keeps the file small and stops colour flicker between frames
pal = imgs[0].quantize(colors=colors, method=Image.Quantize.MEDIANCUT)
q = [im.quantize(palette=pal, dither=Image.Dither.NONE) for im in imgs]
out = folder / "orbit.gif"
q[0].save(out, save_all=True, append_images=q[1:], duration=round(1000 / fps), loop=0, optimize=True)
print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB, {len(q)} frames)")
