"""`python -m contentos.quality import|reference|calibrate`."""
import argparse
import json
import shutil
import sys
from pathlib import Path

from contentos import db
from contentos.quality import gold
from contentos.quality.calibrate import calibrate, lab_inputs, render


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="contentos.quality")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("import", help="add example files to be labelled")
    add.add_argument("kind", choices=gold.KINDS)
    add.add_argument("files", nargs="+", type=Path)
    add.add_argument("--title", help="packaging: the video title")
    add.add_argument("--thumbnail-text", help="packaging: the words on the thumbnail")
    add.add_argument("--transcript", help="voice: the exact script that was read")
    add.add_argument("--synthetic", action="store_true", help="a test fixture; never counts")
    ref = sub.add_parser("reference", help="add strong human narration to compare against")
    ref.add_argument("type", choices=["narration", "voice"])
    ref.add_argument("files", nargs="+", type=Path)
    cal = sub.add_parser("calibrate", help="test each check against your labels")
    cal.add_argument("kinds", nargs="*", metavar="kind", help=f"default: all of {', '.join(gold.KINDS)}")
    cal.add_argument("--require-pass", action="store_true", help="exit 1 unless every listed check passes")
    args = parser.parse_args(argv)

    if args.command == "import":
        meta = {k: v for k, v in (("title", args.title), ("thumbnail_text", args.thumbnail_text),
                                  ("transcript", args.transcript), ("synthetic", args.synthetic)) if v}
        for path in args.files:
            extra = json_sidecar(path)
            print(gold.add(args.kind, path, {**extra, **meta}))
        return 0
    if args.command == "reference":
        folder = gold.gold_dir() / "reference" / args.type
        folder.mkdir(parents=True, exist_ok=True)
        for path in args.files:
            print(shutil.copy(path, folder / path.name))
        return 0

    if unknown := set(args.kinds) - set(gold.KINDS):
        parser.error(f"unknown check: {', '.join(unknown)}")
    with db.connect() as conn:
        # No paid provider ships yet, so judged checks report that no judge is configured.
        lab = lab_inputs()
        reports = [calibrate(conn, kind, lab) for kind in args.kinds or gold.KINDS]
    output = render(reports)
    target = gold.gold_dir() / "reports" / "calibration.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(output)
    print(output)
    return 1 if args.require_pass and not all(r.eligible for r in reports) else 0


def json_sidecar(path: Path) -> dict:
    sidecar = path.with_suffix(".json")
    return json.loads(sidecar.read_text()) if sidecar.exists() else {}


if __name__ == "__main__":
    sys.exit(main())
