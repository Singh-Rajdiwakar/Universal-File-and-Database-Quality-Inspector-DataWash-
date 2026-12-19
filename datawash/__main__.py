"""Inspect a data file or a database object and enforce an optional score threshold."""

import argparse
import json
import os
import sys
from pathlib import Path

from .engine import METHODS, Settings, infer_schema, inspect
from .export import bundle
from .files import read_schema
from .live import Connection, SourceError, access
from .repair import Plan, repair
from .sources import DIALECTS, archive_members, choices, read_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, nargs="?")
    parser.add_argument(
        "--database", action="store_true", help="Use DG_* environment variables for live access."
    )
    parser.add_argument(
        "--list", action="store_true", help="List sheets, tables or collections without inspecting."
    )
    parser.add_argument(
        "--sheet", "--table", dest="target", help="Worksheet, embedded table or live object name"
    )
    parser.add_argument(
        "--namespace", help="Live table schema or MySQL database. Use the exact name shown by --list."
    )
    parser.add_argument("--member", help="File path inside an uploaded ZIP. Use --list for names.")
    parser.add_argument("--dialect", choices=DIALECTS, default="Auto")
    parser.add_argument("--reference", type=Path, help="Reference data file or JSON column schema")
    parser.add_argument("--reference-sheet")
    parser.add_argument(
        "--reference-data",
        action="store_true",
        help="Treat a JSON reference as documents instead of column rules.",
    )
    parser.add_argument("--out", type=Path, default=Path("inspection.zip"))
    parser.add_argument("--key", action="append", default=[])
    parser.add_argument("--null", action="append", default=[])
    parser.add_argument("--month-first", action="store_true")
    parser.add_argument(
        "--encoding", choices=["auto", "utf-8-sig", "utf-16", "cp1252", "latin-1"], default="auto"
    )
    parser.add_argument("--txt-mode", choices=["auto", "lines", "table"], default="auto")
    parser.add_argument("--delimiter", choices=[",", ";", "|", "\t"])
    parser.add_argument("--outliers", choices=["iqr", "hybrid", "off"], default="iqr")
    parser.add_argument(
        "--basic-clean",
        action="store_true",
        help="Preview whitespace, date and exact duplicate corrections.",
    )
    parser.add_argument("--min-score", type=float, default=0)
    args = parser.parse_args(argv)
    if bool(args.input) == args.database:
        parser.error("Choose a file path or --database.")
    cfg = Settings(
        keys=tuple(args.key),
        nulls=tuple(args.null),
        day_first=not args.month_first,
        method=METHODS[["iqr", "hybrid", "off"].index(args.outliers)],
    )
    opts = {
        "text_mode": {"auto": "Auto", "lines": "Plain text", "table": "Delimited table"}[args.txt_mode],
        "sep": args.delimiter,
        "encoding": args.encoding,
        "dialect": args.dialect,
    }
    try:
        if not 0 <= args.min_score <= 100:
            raise ValueError("Use a threshold between 0 and 100.")
        if not args.list and (args.out.suffix.lower() != ".zip" or args.out.exists()):
            raise ValueError("Choose a new, unused .zip output path.")
        if args.database:
            connection = from_env()
            catalog = access(connection)
            if args.list:
                print(json.dumps(catalog, ensure_ascii=True))
                return 0
            pairs = [
                p
                for p in catalog
                if p[1] == args.target and (args.namespace is None or p[0] == args.namespace)
            ]
            if len(pairs) != 1:
                raise ValueError("Choose one --table and optionally --namespace from --list.")
            name = connection.engine + " / " + " / ".join(v for v in pairs[0] if v)
            frame = access(connection, pairs[0])
        else:
            name = args.input.name
            if args.list:
                raw = args.input.read_bytes()
                if name.lower().endswith(".zip") and not args.member:
                    print(json.dumps(archive_members(raw)))
                else:
                    print(json.dumps(choices(raw, name, args.dialect, args.encoding, args.member)))
                return 0
            frame = read_path(args.input, selection=args.target, member=args.member, **opts)
            if args.member:
                name += " / " + args.member
            if args.target:
                name += " / " + args.target
        rules = None
        ref = args.reference
        if ref:
            if ref.suffix.lower() == ".json" and not args.reference_data:
                rules = read_schema(ref.read_bytes())
            else:
                rules = infer_schema(read_path(ref, selection=args.reference_sheet, **opts), cfg)
        before = inspect(frame, rules, cfg)
        p = (
            repair(frame, before, Plan(trim=True, dates=True, deduplicate=True))
            if args.basic_clean
            else None
        )
        data = bundle(name, before, p)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("xb") as handle:
            handle.write(data)
        print(
            json.dumps(
                {
                    "source": name,
                    "before": before.metrics(),
                    "after": p.report.metrics() if p else None,
                    "output": str(args.out),
                },
                indent=2,
            )
        )
        return 2 if before.score < args.min_score else 0
    except (OSError, ValueError, LookupError) as exc:
        print("DataWash:", str(exc)[:350], file=sys.stderr)
        return 1
    except Exception:  # noqa: BLE001 - keep sensitive driver details out of logs
        print(
            "DataWash could not read the selected data. Check the file, driver and format.",
            file=sys.stderr,
        )
        return 1


def from_env():
    from .live import PORTS

    env = os.environ
    engine = env.get("DG_ENGINE", "")
    if engine not in PORTS:
        raise SourceError("Set DG_ENGINE to one of " + ", ".join(PORTS))
    return Connection(
        engine,
        env.get("DG_HOST", "127.0.0.1"),
        int(env.get("DG_PORT", PORTS[engine])),
        env.get("DG_DATABASE", ""),
        env.get("DG_USER", ""),
        env.get("DG_PASSWORD", ""),
        env.get("DG_TLS", "1") != "0",
        env.get("DG_AUTH_SOURCE", "admin"),
        env.get("DG_INTEGRATED", "0") == "1",
        env.get("DG_SRV", "0") == "1",
    )


if __name__ == "__main__":
    raise SystemExit(main())
