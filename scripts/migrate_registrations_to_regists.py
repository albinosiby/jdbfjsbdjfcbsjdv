"""
Migration helper: copy documents from 'registrations' -> 'regists'

Usage:
  python scripts/migrate_registrations_to_regists.py        # dry-run, prints what would be done
  python scripts/migrate_registrations_to_regists.py --apply  # actually copy
  python scripts/migrate_registrations_to_regists.py --apply --delete  # copy then delete source docs

Notes:
- This script uses the same Firebase credentials as the app (`service.json`) in the repo root.
- Test with dry-run first.
"""
from firebase_admin import credentials, firestore, initialize_app
import firebase_admin
import argparse
import sys

def main(apply=False, delete=False):
    cred = credentials.Certificate('service.json')
    try:
        initialize_app(cred)
    except Exception:
        # app may already be initialized in some environments
        pass
    db = firestore.client()

    src = db.collection('registrations')
    dst = db.collection('regists')

    docs = list(src.stream())
    print(f"Found {len(docs)} documents in 'registrations' collection.")
    if not docs:
        return

    for doc in docs:
        doc_id = doc.id
        data = doc.to_dict()
        print(f"Will copy doc {doc_id}")
        if apply:
            try:
                dst.document(doc_id).set(data)
                print(f"  -> copied {doc_id} to 'regists'")
            except Exception as e:
                print(f"  ERROR copying {doc_id}: {e}")
            if delete:
                try:
                    src.document(doc_id).delete()
                    print(f"  -> deleted source {doc_id}")
                except Exception as e:
                    print(f"  ERROR deleting {doc_id}: {e}")

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Migrate registrations -> regists')
    parser.add_argument('--apply', action='store_true', help='Perform the copy (default is dry-run)')
    parser.add_argument('--delete', action='store_true', help='Delete source docs after copying (use with --apply)')
    args = parser.parse_args()

    if args.delete and not args.apply:
        print('--delete requires --apply')
        sys.exit(1)

    main(apply=args.apply, delete=args.delete)
