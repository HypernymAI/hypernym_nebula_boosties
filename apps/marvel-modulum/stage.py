"""Stage the handoff assets for the app card returned by the dedicated host."""

import argparse
import json
import shutil
import sys
from pathlib import Path
from urllib.parse import parse_qs

ROOT = Path(__file__).resolve().parent
SCRIPTS = ROOT.parents[1] / "plugins/hypernym/skills/hypernym/scripts"
sys.path.insert(0, str(SCRIPTS))
import dropship_app as apps


def stage(dest, link):
    key = "marvel-modulum"
    base, _, fragment = link.partition("#")
    query = parse_qs(fragment, strict_parsing=True)
    if (
        base != apps.app(key)["website"]
        or set(query) != {"host"}
        or len(query["host"]) != 1
        or not apps.ROUTE.fullmatch(query["host"][0])
    ):
        raise ValueError("Use the complete website URL from the dedicated app host.")
    dest.mkdir(parents=True, exist_ok=False)
    for name in ("index.html", "app.js", "app.css"):
        shutil.copyfile(ROOT / "web" / name, dest / name)
    public = json.loads(Path(apps.CATALOG).read_text())
    for card in public.values():
        card.pop("vercel", None)                         # the deployment account stays on the host
    (dest / "catalog.json").write_text(json.dumps(public, indent=2) + "\n")
    (dest / "card.json").write_text(json.dumps({"host": query["host"][0]}) + "\n")
    (dest / "card.svg").write_text(apps.qr_svg(link))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="new dropship output directory")
    parser.add_argument("url", help="website URL printed by app share")
    args = parser.parse_args()
    stage(args.destination, args.url)
