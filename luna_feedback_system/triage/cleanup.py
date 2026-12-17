"""
Delete all triage data for an image once it is posted, so the next image starts fresh.

  python -m triage.cleanup --image 56          # dry run: shows what would be deleted
  python -m triage.cleanup --image 56 --yes    # deletes

Deletes, for that image only:
  - events, groups, fingerprints (problem memory), bug_index (cached code change docs)
  - uploaded Excel files in triage_data/uploads/ for those events
  - report folders in outputs/triage/<event>/

Does NOT touch: Jira issues (they live in Jira), the shared bug folder, files outside
the triage upload/output folders, or data for any other image.
"""

import argparse
import shutil
import sys
from pathlib import Path

from . import config, store


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False


def cleanup_image(image: int, dry_run: bool = True) -> dict:
    with store.connect() as conn:
        events = conn.execute("SELECT event_name, source_file FROM events WHERE image=?", (image,)).fetchall()
        names = [e["event_name"] for e in events]
        marks = ",".join("?" * len(names)) or "''"

        counts = {
            "events": len(names),
            "groups": conn.execute(f"SELECT COUNT(*) FROM groups WHERE event_name IN ({marks})", names).fetchone()[0],
            "fingerprints": conn.execute("SELECT COUNT(*) FROM fingerprints WHERE image=?", (image,)).fetchone()[0],
            "bug_index": conn.execute("SELECT COUNT(*) FROM bug_index WHERE image=?", (image,)).fetchone()[0],
            "heal_proposals": conn.execute("SELECT COUNT(*) FROM heal_proposals WHERE image=?", (image,)).fetchone()[0],
        }
        uploads = [Path(e["source_file"]) for e in events
                   if e["source_file"] and _inside(Path(e["source_file"]), config.UPLOAD_DIR)
                   and Path(e["source_file"]).exists()]
        outputs = [config.OUTPUT_DIR / n for n in names if (config.OUTPUT_DIR / n).is_dir()]

        if not dry_run:
            conn.execute(f"DELETE FROM groups WHERE event_name IN ({marks})", names)
            conn.execute("DELETE FROM events WHERE image=?", (image,))
            conn.execute("DELETE FROM fingerprints WHERE image=?", (image,))
            conn.execute("DELETE FROM bug_index WHERE image=?", (image,))
            conn.execute("DELETE FROM heal_proposals WHERE image=?", (image,))
            for f in uploads:
                f.unlink()
            for d in outputs:
                if _inside(d, config.OUTPUT_DIR):
                    shutil.rmtree(d)

    return {"image": image, "dry_run": dry_run, "event_names": names, "rows": counts,
            "upload_files": [str(f) for f in uploads], "output_folders": [str(d) for d in outputs]}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Delete all triage data for a posted image.")
    p.add_argument("--image", type=int, required=True, help="image number, e.g. 56 for PI56")
    p.add_argument("--yes", action="store_true", help="actually delete (default is a dry run)")
    args = p.parse_args(argv)

    r = cleanup_image(args.image, dry_run=not args.yes)
    verb = "Would delete" if r["dry_run"] else "Deleted"
    print(f"{verb} for image PI{r['image']}:")
    print(f"  events ({r['rows']['events']}): {', '.join(r['event_names']) or '-'}")
    for table in ("groups", "fingerprints", "bug_index", "heal_proposals"):
        print(f"  {table}: {r['rows'][table]} rows")
    print(f"  uploaded files: {len(r['upload_files'])}")
    print(f"  report folders: {len(r['output_folders'])}")
    print("  Jira issues are not touched.")
    if r["dry_run"]:
        print(f"\nDry run only. To delete:  python -m triage.cleanup --image {r['image']} --yes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
