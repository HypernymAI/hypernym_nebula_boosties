"""Compile the allowlist and its complete prompts ahead of plugin and website release."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT.parents[1] / "plugins/hypernym/skills/hypernym/scripts/dropship_apps.json"


def compile_inventory(src):
    rows = {}

    def add(key, group, title, kind, **fields):
        row = dict(group=group, title=title, kind=kind, **fields)
        payload = json.dumps(
            [src["id"], src["edition"], key, row], ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        row["digest"] = hashlib.sha256(payload).hexdigest()
        rows[key] = row

    for key, cat in src["categories"].items():
        for question in cat["questions"]:
            title = src["questions"][question].format(title=cat["title"])
            prompt = f"{title}\n\n{cat['input']}\n\nSource: {cat['source']}"
            add(f"{key}.{question}", cat["title"], title, "answer", prompt=prompt)
    add("embassy.permissions","Embassy","Read my current permissions","permissions")
    add("embassy.job","Embassy","Send a project job","job")
    add("website.revision", "Website", "Get the current website revision", "revision")
    add("website.patch", "Website", "Edit website text or code", "edit", patch=True)
    for key, edit in src["edits"].items():
        add(f"website.{key}", "Website", edit["title"], "edit", text=edit["text"])
    add("website.publish", "Website", "Publish this exact revision to Vercel", "publish")
    return {
        src["id"]: {k: src[k] for k in ("title", "edition", "website", "siteFiles", "vercel")}
        | {"rows": rows}
    }


if __name__ == "__main__":
    OUTPUT.write_text(
        json.dumps(
            compile_inventory(json.loads((ROOT / "inventory.json").read_text())), indent=2, ensure_ascii=False
        )
        + "\n"
    )
