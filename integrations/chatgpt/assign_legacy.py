"""Offline administrator-only ownership assignment; never exposed as a tool."""
import argparse

from app import storage
from .amvera import db, safe_id


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--subject',required=True,help='Exact Site-scoped identity from connectionStatus')
    parser.add_argument('--kind',required=True,choices=['session','novel','draft'])
    parser.add_argument('--id',required=True)
    args=parser.parse_args()
    resource=safe_id(args.id)
    paths={'session':storage.SESSIONS_DIR/resource,'novel':storage.LIBRARY_DIR/f'{resource}.json','draft':storage.DATA_DIR/'novel_drafts'/f'{resource}.json'}
    if not paths[args.kind].exists():
        parser.error('Resource does not exist')
    with db() as conn:
        existing=conn.execute('SELECT subject FROM owners WHERE kind=? AND resource=?',(args.kind,resource)).fetchone()
        if existing and existing[0]!=args.subject:
            parser.error('Resource already has a different owner; refusing to reassign')
        conn.execute('INSERT OR IGNORE INTO owners VALUES (?,?,?)',(args.kind,resource,args.subject))
    print('Ownership assigned; engine state was not changed.')


if __name__=='__main__':
    main()
