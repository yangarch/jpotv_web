import argparse
import hashlib
import json
import os
from pathlib import Path
from api import bootstrap
from store import ingest

parser=argparse.ArgumentParser()
parser.add_argument('command',choices=['init','password','import','backup'])
parser.add_argument('--file',type=Path)
parser.add_argument('--title',default='사용자 제공 자료')
parser.add_argument('--published-raw',default='')
args=parser.parse_args()
database=os.getenv('ARCHIVE_DB','/archive/archive.sqlite3')
bootstrap(database)
if args.command=='password':
    print((Path(database).parent/'admin-password').read_text().strip())
elif args.command=='backup':
    import sqlite3
    if not args.file: parser.error('--file is required')
    with sqlite3.connect(database) as source, sqlite3.connect(args.file) as destination:
        source.backup(destination)
    os.chmod(args.file,0o600)
    print('SQLite backup completed')
elif args.command=='import':
    if not args.file: parser.error('--file is required')
    body=args.file.read_text()
    external_id=hashlib.sha256((args.title+'\n\n'+body).encode()).hexdigest()
    result=ingest(database,source='manual',external_id=external_id,title=args.title,body=body,published_raw=args.published_raw)
    print(json.dumps({'document_id':result[0],'changed':result[1]}))
