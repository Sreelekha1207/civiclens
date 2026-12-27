"""Admin command line for CivicLens.

    python manage.py import-wards data/sample_wards.geojson --create-officers
    python manage.py import-places data/sample_places.csv
    python manage.py create-user asha --role officer --ward "Salt Lake" --email asha@example.com
    python manage.py wipe-demo --yes          # remove demo wards/accounts/fake reports first
    python manage.py ai-status                # check whether the AI model loads

For real use start the server with  CIVICLENS_DEMO=0  so demo data is not re-created.
"""
import argparse
import sys

from backend import admin_tools, classifier, db


def main():
    ap = argparse.ArgumentParser(description="CivicLens admin tools")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("import-wards", help="load ward boundaries from GeoJSON")
    p.add_argument("file")
    p.add_argument("--name-field", help="GeoJSON property that holds the ward name")
    p.add_argument("--create-officers", action="store_true", help="make one officer login per ward")

    p = sub.add_parser("import-places", help="load schools/hospitals from CSV (name,kind,lat,lng)")
    p.add_argument("file")

    p = sub.add_parser("create-user", help="create an account")
    p.add_argument("username")
    p.add_argument("--role", choices=["citizen", "officer", "admin"], default="citizen")
    p.add_argument("--ward", help="ward name (officers)")
    p.add_argument("--password", help="leave out to generate a random one")
    p.add_argument("--email")

    p = sub.add_parser("wipe-demo", help="remove demo wards, places, accounts and fake reports")
    p.add_argument("--yes", action="store_true", help="confirm")

    sub.add_parser("ai-status", help="try to load the AI model and report the result")

    args = ap.parse_args()
    if args.cmd == "ai-status":
        classifier.start_loading(background=False)
        print(classifier.status())
        return 0

    db.init_db()
    try:
        with db.session() as conn:
            if args.cmd == "import-wards":
                n, accounts = admin_tools.import_wards(conn, args.file, args.name_field, args.create_officers)
                print(f"Imported {n} ward(s).")
                for u, pw in accounts:
                    print(f"  officer login: {u}  password: {pw}")
                if accounts:
                    print("Save these passwords now - they are not shown again.")
            elif args.cmd == "import-places":
                print(f"Imported {admin_tools.import_places(conn, args.file)} place(s).")
            elif args.cmd == "create-user":
                pw = admin_tools.create_user(conn, args.username, args.role, args.ward, args.password, args.email)
                print(f"Created {args.role} '{args.username}'." + ("" if args.password else f" Password: {pw}"))
            elif args.cmd == "wipe-demo":
                if not args.yes:
                    print("This deletes the demo data. Run again with --yes to confirm.")
                    return 1
                admin_tools.wipe_demo(conn)
                print("Demo data removed.")
    except (ValueError, OSError, KeyError) as exc:
        print("Error:", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
