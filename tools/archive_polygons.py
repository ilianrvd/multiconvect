"""
Append the drawn block polygons of a run (data/sigwx_polygons.json from make_sigwx.py) to
<dir>/YYYY-MM.jsonl, one line per run; a run already in the file is skipped.
Kept on the `stats` branch by the workflow, for testing the confirmation of yellow (OCNL)
areas by satellite and lightning (docs/polygons_archive.md).
"""
import json, sys
from pathlib import Path


def main(src, out_dir):
    src, out_dir = Path(src), Path(out_dir)
    if not src.exists():
        print(f"polygons: {src} missing, nothing archived")
        return 0
    rec = json.loads(src.read_text(encoding="utf-8"))
    run = rec.get("run")
    blocks = rec.get("blocks") or []
    if not run or not blocks:
        print("polygons: no run or no blocks, nothing archived")
        return 0
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{blocks[0]['start'][:7]}.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip() and json.loads(line).get("run") == run:
                print(f"polygons: run {run} already in {path}")
                return 0
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"polygons: run {run}, {sum(1 for b in blocks if b.get('OCNL'))} blocks with OCNL -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "data/sigwx_polygons.json",
                  sys.argv[2] if len(sys.argv) > 2 else "polygons"))
