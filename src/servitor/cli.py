"""Command line entry point.

    servitor fetch                  download a fresh Wahapedia snapshot
    servitor import [FOLDER]        import a snapshot (default: newest one)
    servitor status                 show snapshots and table sizes
    servitor columns TABLE          show a raw table's columns (to check format changes)
    servitor factions [QUERY]       list factions
    servitor unit NAME [-f FACTION] show a datasheet
    servitor fetch-rules            download the Wahapedia rules pages (+ illustrations)
    servitor import-rules [FOLDER]  import a rules snapshot (default: newest one)
    servitor fetch-factions         download each faction's front page (army rules, detachments, FAQ)
    servitor import-factions [FOLDER]
    servitor build                  rebuild the normalized tables (runs after every import)
    servitor detachment NAME [-f FACTION]
                                    a detachment: rule, enhancements, stratagems, errata
    servitor points NAME            current points and their history
    servitor changes [--since DATE] points and rules text changed since DATE
    servitor validate LIST [--date DATE]
                                    check an army list: TOML roster, or a GW app / NewRecruit
                                    text export (points as of DATE, default current)
    servitor import-list LIST.txt [-o ROSTER.toml]
                                    convert a text list into an editable TOML roster
    servitor rule QUERY [-k KIND] [-p PAGE]
                                    show a rule by number ("03.03") or search the rules text;
                                    -k primary_mission / secondary_mission / layout ... filters
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from . import build, config, db, query
from .army import importer as army_importer
from .army import roster as army_roster
from .army import validate as army_validate
from .sources import wahapedia, wahapedia_rules


def _latest_snapshot(name: str = wahapedia.SOURCE) -> Path:
    root = config.SNAPSHOT_DIR / name
    folders = sorted(p for p in root.glob("*") if p.is_dir()) if root.exists() else []
    if not folders:
        sys.exit(f"No snapshots in {root}. Run `servitor fetch` first.")
    return folders[-1]


def cmd_fetch(args: argparse.Namespace) -> None:
    folder = wahapedia.fetch_snapshot()
    print(f"Snapshot saved to {folder}")
    if args.do_import:
        cmd_import(argparse.Namespace(folder=str(folder)))


def cmd_import(args: argparse.Namespace) -> None:
    folder = Path(args.folder) if args.folder else _latest_snapshot()
    with db.connect() as conn:
        counts = wahapedia.import_snapshot(conn, folder)
    for table, n in counts.items():
        print(f"  {table:40s} {n:>7,} rows")
    print(f"Imported {len(counts)} tables from {folder} into {config.DB_PATH}")
    cmd_build(args)


def cmd_status(_: argparse.Namespace) -> None:
    conn = db.connect()
    for s in conn.execute("SELECT * FROM snapshots ORDER BY id DESC LIMIT 5"):
        print(f"snapshot {s['id']}: {s['source']} v={s['source_version']} at {s['imported_at']}")
    for t in conn.execute("SELECT * FROM raw_tables ORDER BY table_name"):
        print(f"  {t['table_name']:40s} {t['row_count']:>7,} rows (snapshot {t['snapshot_id']})")
    for r in conn.execute(
        "SELECT page, COUNT(*) AS n, MAX(snapshot_id) AS snap FROM rules GROUP BY page ORDER BY page"
    ):
        print(f"  rules: {r['page']:33s} {r['n']:>7,} rules (snapshot {r['snap']})")


def cmd_columns(args: argparse.Namespace) -> None:
    conn = db.connect()
    print(", ".join(db.table_columns(conn, args.table)) or f"No table {args.table}")


def cmd_factions(args: argparse.Namespace) -> None:
    conn = db.connect()
    rows = query.find_faction(conn, args.query) if args.query else query.list_factions(conn)
    for f in rows:
        print(f"{f['id']:>6}  {f['name']}")


def cmd_unit(args: argparse.Namespace) -> None:
    conn = db.connect()
    try:
        matches = query.find_datasheets(conn, args.name, args.faction)
    except LookupError as e:
        sys.exit(str(e))
    if not matches:
        where = f" for '{args.faction}'" if args.faction else ""
        sys.exit(f"No datasheet name contains '{args.name}'{where}. Try a shorter name or drop -f.")
    if len(matches) > 1 and matches[0]["name"].lower() != args.name.lower():
        print("Several matches:")
        for m in matches[:20]:
            print(f"  {m['id']:>10}  {m['name']}  ({m['faction']})")
        print("Showing the first one.\n")
    print(query.format_datasheet(query.datasheet(conn, matches[0]["id"])))


def cmd_fetch_rules(args: argparse.Namespace) -> None:
    folder = wahapedia_rules.fetch_rules(images=args.images)
    print(f"Rules snapshot saved to {folder}")
    if args.do_import:
        cmd_import_rules(argparse.Namespace(folder=str(folder)))


def cmd_import_rules(args: argparse.Namespace) -> None:
    folder = Path(args.folder) if args.folder else _latest_snapshot(wahapedia_rules.SNAPSHOT_NAME)
    with db.connect() as conn:
        counts = wahapedia_rules.import_rules(conn, folder)
    for page, n in counts.items():
        print(f"  {page:40s} {n:>7,} rules")
    print(f"Imported rules from {folder} into {config.DB_PATH}")
    _build_if_ready()


def cmd_fetch_factions(args: argparse.Namespace) -> None:
    with db.connect() as conn:
        folder = wahapedia_rules.fetch_factions(conn)
    print(f"Faction pages saved to {folder}")
    if args.do_import:
        cmd_import_factions(argparse.Namespace(folder=str(folder)))


def cmd_import_factions(args: argparse.Namespace) -> None:
    folder = Path(args.folder) if args.folder else _latest_snapshot(
        wahapedia_rules.FACTIONS_SNAPSHOT_NAME)
    with db.connect() as conn:
        counts = wahapedia_rules.import_factions(conn, folder)
    for page, n in counts.items():
        print(f"  {page:40s} {n:>7,} entries")
    print(f"Imported {len(counts)} faction pages from {folder} into {config.DB_PATH}")
    _build_if_ready()


def cmd_build(_: argparse.Namespace) -> None:
    with db.connect() as conn:
        try:
            counts = build.build(conn)
        except LookupError as e:
            sys.exit(str(e))
        for name, n in counts.items():
            print(f"  {name:40s} {n:>7,}")
        issues = conn.execute(
            "SELECT area, item, message FROM build_issues ORDER BY area, item").fetchall()
    print(f"Built the normalized tables in {config.DB_PATH}")
    for area, item, message in issues[:30]:
        print(f"  ! {area}: {item}: {message}")
    if len(issues) > 30:
        print(f"  ... {len(issues) - 30} more (table build_issues)")


def _build_if_ready() -> None:
    """Rules imports change the rules entries the normalized tables link to."""
    with db.connect() as conn:
        ready = db.has_table(conn, "wh_datasheets")
    if ready:
        cmd_build(argparse.Namespace())


def cmd_detachment(args: argparse.Namespace) -> None:
    conn = db.connect()
    try:
        matches = query.find_detachments(conn, args.name, args.faction)
    except LookupError as e:
        sys.exit(f"{e} Run `servitor build` first.")
    if not matches:
        sys.exit(f"No detachment name contains '{args.name}'.")
    if len(matches) > 1 and matches[0]["name"].lower() != args.name.lower():
        print("Several matches:")
        for m in matches[:20]:
            print(f"  {m['name']}  ({m['faction']})")
        print("Showing the first one.\n")
    print(query.format_detachment(query.detachment(conn, matches[0]["id"])))


def cmd_points(args: argparse.Namespace) -> None:
    conn = db.connect()
    try:
        matches = query.find_priced_items(conn, args.name)
    except LookupError as e:
        sys.exit(f"{e} Run `servitor build` first.")
    if not matches:
        sys.exit(f"Nothing priced matches '{args.name}'.")
    if len(matches) > 1 and matches[0]["item_name"].lower() != args.name.lower():
        print("Several matches:")
        for m in matches[:20]:
            print(f"  {m['item_name']}  ({m['kind']}, {m['faction_id']})")
        print("Showing the first one.\n")
    m = matches[0]
    print(query.format_price_history(query.price_history(conn, m["kind"], m["item_id"])))


def cmd_changes(args: argparse.Namespace) -> None:
    conn = db.connect()
    since = args.since or "0000-00-00"
    print(query.format_changes(query.changes(conn, since), args.since or "the first import"))


def _read_list(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except OSError as e:
        sys.exit(f"Cannot read {path}: {e}")


def cmd_validate(args: argparse.Namespace) -> None:
    conn = db.connect()
    if not db.has_table(conn, "points"):
        sys.exit("Normalized tables not found. Run `servitor build` first.")
    if Path(args.roster).suffix.lower() == ".toml":
        try:
            roster = army_roster.load_roster(args.roster)
        except (OSError, army_roster.RosterError) as e:
            sys.exit(f"Cannot read roster: {e}")
        result = army_validate.validate(conn, roster, args.date)
    else:  # a pasted / exported text list
        _, result = army_importer.validate_text(conn, _read_list(args.roster), args.date)
    print(army_validate.format_result(result))
    if not result.ok:
        sys.exit(1)


def cmd_import_list(args: argparse.Namespace) -> None:
    conn = db.connect()
    imported = army_importer.parse_list(_read_list(args.list), conn)
    text = army_roster.roster_to_toml(imported.roster)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Read a {imported.source_format} list with {len(imported.roster.units)} units; "
              f"saved to {args.output}")
    else:
        print(text)
    for line in imported.unread:
        print(f"  ! not understood: {line}", file=sys.stderr)


def cmd_rule(args: argparse.Namespace) -> None:
    conn = db.connect()
    text = " ".join(args.query)
    try:
        matches = query.find_rules(conn, text, kind=args.kind, page=args.page)
    except LookupError as e:
        sys.exit(str(e))
    if not matches:
        sys.exit(f"No rule matches '{text}'.")
    if len(matches) > 1:
        print("Matches:")
        for m in matches:
            pages = ", ".join([m["page"], *m["also_on"]])
            where = f"{m['section']}, " if m["section"] and m["section"] != m["title"] else ""
            print(f"  {m['number'] or '-':>10}  {m['title']}  ({m['kind']}; {where}{pages})")
        if not text:
            return  # listing only
        print("Showing the first one.\n")
    print(query.format_rule(query.rule(conn, matches[0]["id"])))


def cmd_setup(args: argparse.Namespace) -> None:
    from . import claude_setup
    if args.launch is not None:
        print(subprocess.list2cmdline(claude_setup.launch_command(args.launch)))
        return
    for line in claude_setup.setup(claude_code=not args.no_claude_code,
                                   desktop=not args.no_desktop,
                                   command_center=not args.no_command_center,
                                   dry_run=args.dry_run):
        print(line)


def main(argv: list[str] | None = None) -> None:
    # Rules text has curly quotes etc.; Windows defaults to cp1252 when output is piped.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    p = argparse.ArgumentParser(prog="servitor", description="Warhammer 40k companion")
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="download a Wahapedia snapshot")
    f.add_argument("--import", dest="do_import", action="store_true", help="import right after")
    f.set_defaults(func=cmd_fetch)

    i = sub.add_parser("import", help="import a snapshot folder")
    i.add_argument("folder", nargs="?")
    i.set_defaults(func=cmd_import)

    sub.add_parser("status").set_defaults(func=cmd_status)

    c = sub.add_parser("columns")
    c.add_argument("table")
    c.set_defaults(func=cmd_columns)

    fa = sub.add_parser("factions")
    fa.add_argument("query", nargs="?")
    fa.set_defaults(func=cmd_factions)

    u = sub.add_parser("unit")
    u.add_argument("name")
    u.add_argument("-f", "--faction")
    u.set_defaults(func=cmd_unit)

    fr = sub.add_parser("fetch-rules", help="download the Wahapedia rules pages")
    fr.add_argument("--import", dest="do_import", action="store_true", help="import right after")
    fr.add_argument("--no-images", dest="images", action="store_false", help="skip illustrations")
    fr.set_defaults(func=cmd_fetch_rules)

    ir = sub.add_parser("import-rules", help="import a rules snapshot folder")
    ir.add_argument("folder", nargs="?")
    ir.set_defaults(func=cmd_import_rules)

    sub.add_parser("build", help="rebuild the normalized tables").set_defaults(func=cmd_build)

    de = sub.add_parser("detachment", help="show a detachment")
    de.add_argument("name")
    de.add_argument("-f", "--faction")
    de.set_defaults(func=cmd_detachment)

    po = sub.add_parser("points", help="current points of a unit/enhancement/detachment + history")
    po.add_argument("name")
    po.set_defaults(func=cmd_points)

    ch = sub.add_parser("changes", help="points and rules text changed since a date")
    ch.add_argument("--since", help="YYYY-MM-DD (default: since the first import)")
    ch.set_defaults(func=cmd_changes)

    va = sub.add_parser("validate", help="check an army list (TOML roster)")
    va.add_argument("roster", help="a .toml roster, or a text list (GW app / NewRecruit)")
    va.add_argument("--date", help="use the points in force on YYYY-MM-DD")
    va.set_defaults(func=cmd_validate)

    il = sub.add_parser("import-list", help="convert a text army list into a TOML roster")
    il.add_argument("list")
    il.add_argument("-o", "--output", help="write the TOML roster here (default: print)")
    il.set_defaults(func=cmd_import_list)

    ff = sub.add_parser("fetch-factions", help="download each faction's front page")
    ff.add_argument("--import", dest="do_import", action="store_true", help="import right after")
    ff.set_defaults(func=cmd_fetch_factions)

    ifa = sub.add_parser("import-factions", help="import a faction pages snapshot folder")
    ifa.add_argument("folder", nargs="?")
    ifa.set_defaults(func=cmd_import_factions)

    r = sub.add_parser("rule", help="show a rule by number or search the rules")
    r.add_argument("query", nargs="*")
    r.add_argument("-k", "--kind", help="heading, action, ability, stratagem, army_rule, "
                   "detachment, enhancement, detachments_overview, primary_mission, "
                   "secondary_mission, deployment, twist, force_disposition, layout")
    r.add_argument("-p", "--page", help="e.g. core-rules, mission-deck-2026-27, necrons")
    r.set_defaults(func=cmd_rule)

    se = sub.add_parser("setup", help="register the MCP server with Claude Code and Claude Desktop")
    se.add_argument("--dry-run", action="store_true", help="show what would be done")
    se.add_argument("--no-claude-code", action="store_true")
    se.add_argument("--no-desktop", action="store_true")
    se.add_argument("--no-command-center", action="store_true",
                    help="don't write the file Command Center's \"Ask the Servitor\" reads")
    se.add_argument("--launch", metavar="PROMPT", help="print the command Command Center's "
                    "\"Ask the Servitor\" button runs with this prompt, and stop")
    se.set_defaults(func=cmd_setup)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
