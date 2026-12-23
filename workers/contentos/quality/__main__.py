"""`python -m contentos.quality import|reference|candidates|calibrate`."""
import argparse
import json
import shutil
import sys
from decimal import Decimal
from pathlib import Path

from contentos import db
from contentos.quality import candidates, gold
from contentos.quality.calibrate import calibrate, lab_inputs, render
from contentos.quality.judge import RouterJudge
from contentos.router.factory import apply_caps, providers_from_env
from contentos.router.router import ModelRouter, SpendCapExceeded, load_profile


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
    cal.add_argument("--use-models", action="store_true", help="ask the paid judges (needs a key)")
    cal.add_argument("--cap-usd", type=Decimal, default=Decimal("1.00"), help="most this run may spend")
    cand = sub.add_parser("candidates", help="write examples for you to label (needs a key; costs money)")
    cand.add_argument("--per-kind", type=int, default=60)
    cand.add_argument("--cap-usd", type=Decimal, default=Decimal("2.00"), help="most this run may spend")
    cand.add_argument("--dry-run", action="store_true", help="print the estimate and stop; no key needed")
    cand.add_argument("--yes", action="store_true", help="do not ask before spending")
    args = parser.parse_args(argv)
    if args.command == "candidates":
        return run_candidates(args)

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
        lab = lab_inputs()
        if args.use_models:
            lab.judge = paid_judge(conn, args.cap_usd)
        try:
            reports = [calibrate(conn, kind, lab) for kind in args.kinds or gold.KINDS]
        except SpendCapExceeded as e:
            print(f"Stopped: {e}. Finished judgements are stored; rerun to continue.", file=sys.stderr)
            return 2
    output = render(reports)
    target = gold.gold_dir() / "reports" / "calibration.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(output)
    print(output)
    return 1 if args.require_pass and not all(r.eligible for r in reports) else 0


def paid_judge(conn, cap_usd: Decimal) -> RouterJudge:
    profile, providers = load_profile(), providers_from_env()
    if not providers:
        raise SystemExit("--use-models needs ANTHROPIC_API_KEY or OPENAI_API_KEY in the environment")
    apply_caps(conn, profile)
    router = ModelRouter(conn, providers, tier_models=profile["tiers"], run_budget_usd=cap_usd)
    # One judge model for the whole calibration: a failover halfway would mix two judges' opinions.
    pinned = router.models_for("judge_naturalness")[:1]
    router.tier_models = {**router.tier_models, "tier1": pinned}
    return RouterJudge(router)


def run_candidates(args) -> int:
    profile, providers = load_profile(), providers_from_env()
    calls = candidates.plan(args.per_kind)
    router = ModelRouter(None, providers, tier_models=profile["tiers"], run_budget_usd=args.cap_usd)
    expected, worst = candidates.estimate(router, calls)
    model = profile["tiers"]["tier2"][0]
    print(f"{len(calls)} calls to {model}. Estimated cost ${expected:.2f}, worst case ${worst:.2f}. "
          f"This run stops at ${args.cap_usd:.2f}.")
    print("Voice clips and human narration references are not generated: you supply those.")
    if args.dry_run:
        return 0
    if not router.models_for("candidate_openings"):
        print(f"No key for {model}. Set ANTHROPIC_API_KEY.", file=sys.stderr)
        return 2
    if not args.yes and input("Spend this? [y/N] ").strip().lower() != "y":
        return 1
    with db.connect() as conn:
        router.conn = conn
        apply_caps(conn, profile)
        try:
            written = candidates.generate(router, calls)
        except SpendCapExceeded as e:
            print(f"Stopped at the cap: {e}. Finished calls are stored; rerun to continue.", file=sys.stderr)
            return 2
    print("Added: " + ", ".join(f"{kind} {n}" for kind, n in written.items() if n))
    print(f"Spent ${router.run_spent_usd:.4f}.")
    return 0


def json_sidecar(path: Path) -> dict:
    sidecar = path.with_suffix(".json")
    return json.loads(sidecar.read_text()) if sidecar.exists() else {}


if __name__ == "__main__":
    sys.exit(main())
