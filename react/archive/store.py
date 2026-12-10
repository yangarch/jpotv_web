"""Versioned documents, distinct URLs and many-to-many URL occurrences."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from extract import extract_occurrences, is_excluded_host, PARSER_VERSION, URL_FILTER_VERSION

SCHEMA = '''
CREATE TABLE IF NOT EXISTS documents (
 id INTEGER PRIMARY KEY, source TEXT NOT NULL, external_id TEXT NOT NULL,
 kind TEXT NOT NULL DEFAULT 'post', parent_id INTEGER REFERENCES documents(id),
 url TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '',
 published_raw TEXT NOT NULL DEFAULT '', first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending', missing_count INTEGER NOT NULL DEFAULT 0,
 last_error TEXT, next_fetch REAL NOT NULL DEFAULT 0, latest_version INTEGER,
 UNIQUE(source,external_id)
);
CREATE TABLE IF NOT EXISTS versions (
 id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
 content_hash TEXT NOT NULL, body TEXT NOT NULL, content_html TEXT NOT NULL DEFAULT '',
 metadata TEXT NOT NULL, observed_at TEXT NOT NULL, parser_version TEXT NOT NULL, parse_error TEXT
);
CREATE TABLE IF NOT EXISTS urls (
 id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE, scheme TEXT NOT NULL, host TEXT NOT NULL,
 path TEXT NOT NULL, service TEXT NOT NULL, url_type TEXT NOT NULL, pattern TEXT NOT NULL,
 query_json TEXT NOT NULL, parameters TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mentions (
 id INTEGER PRIMARY KEY, version_id INTEGER NOT NULL REFERENCES versions(id),
 url_id INTEGER NOT NULL REFERENCES urls(id), line_number INTEGER NOT NULL, position INTEGER NOT NULL,
 raw_value TEXT NOT NULL, context TEXT NOT NULL, day_label TEXT NOT NULL, time_label TEXT NOT NULL,
 event_label TEXT NOT NULL, team_a TEXT NOT NULL, team_b TEXT NOT NULL, kind TEXT NOT NULL,
 normalization TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS mentions_url ON mentions(url_id);
CREATE INDEX IF NOT EXISTS mentions_version ON mentions(version_id);
CREATE INDEX IF NOT EXISTS versions_doc ON versions(document_id,id);
CREATE TABLE IF NOT EXISTS observations (
 id INTEGER PRIMARY KEY, url_id INTEGER NOT NULL REFERENCES urls(id), generation TEXT NOT NULL,
 checked_at TEXT NOT NULL, status TEXT NOT NULL, content_status TEXT NOT NULL, payload TEXT NOT NULL,
 UNIQUE(url_id,generation)
);
CREATE INDEX IF NOT EXISTS observations_url_time ON observations(url_id,checked_at DESC);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (token_hash TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sources (
 id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, interval_seconds INTEGER NOT NULL DEFAULT 60,
 next_scan REAL NOT NULL DEFAULT 0, last_scan TEXT, last_success TEXT, error TEXT,
 failure_count INTEGER NOT NULL DEFAULT 0, comment_error TEXT
);
INSERT OR IGNORE INTO sources(id) VALUES('dcinside:link');
'''

def utcnow(): return datetime.now(timezone.utc).isoformat()

@contextmanager
def connect(path):
    connection = sqlite3.connect(path, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    connection.execute('PRAGMA busy_timeout=15000')
    try:
        with connection: yield connection
    finally: connection.close()

def initialize(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript(SCHEMA)
        if 'parse_error' not in {row[1] for row in db.execute('PRAGMA table_info(versions)')}:
            db.execute('ALTER TABLE versions ADD COLUMN parse_error TEXT')
        db.execute('BEGIN IMMEDIATE')
        applied = db.execute("SELECT value FROM settings WHERE key='url_filter_version'").fetchone()
        if not applied or applied[0] != URL_FILTER_VERSION:
            excluded = [(row['id'],) for row in db.execute('SELECT id,host FROM urls') if is_excluded_host(row['host'])]
            # Remove derived URL records only; source documents and versions remain intact.
            for table in ('mentions', 'observations'):
                db.executemany('DELETE FROM '+table+' WHERE url_id=?', excluded)
            db.executemany('DELETE FROM urls WHERE id=?', excluded)
            db.execute("INSERT INTO settings VALUES('url_filter_version',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (URL_FILTER_VERSION,))

def ingest(path, *, source, external_id, title, body, url='', author='', published_raw='', content_html='', kind='post', parent_id=None):
    stamp = utcnow()
    metadata = {'title':title, 'author':author, 'published_raw':published_raw}
    digest = hashlib.sha256(json.dumps([metadata, body], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    parse_error = None
    try: occurrences = extract_occurrences(body)
    except (ValueError,TypeError) as error:
        occurrences=[]; parse_error=type(error).__name__
    with connect(path) as db:
        db.execute('INSERT INTO documents(source,external_id,kind,parent_id,url,title,author,published_raw,first_seen,last_seen,state) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source,external_id) DO UPDATE SET last_seen=excluded.last_seen',
                   (source,external_id,kind,parent_id,url,title,author,published_raw,stamp,stamp,'available'))
        document = db.execute('SELECT * FROM documents WHERE source=? AND external_id=?',(source,external_id)).fetchone()
        previous = db.execute('SELECT content_hash FROM versions WHERE id=?',(document['latest_version'],)).fetchone()
        if previous and previous['content_hash']==digest:
            db.execute('UPDATE urls SET last_seen=? WHERE id IN (SELECT url_id FROM mentions WHERE version_id=?)',(stamp,document['latest_version']))
            db.execute("UPDATE documents SET state='available',missing_count=0,last_error=NULL WHERE id=?",(document['id'],))
            return document['id'], False
        version = db.execute('INSERT INTO versions(document_id,content_hash,body,content_html,metadata,observed_at,parser_version) VALUES(?,?,?,?,?,?,?)',
                             (document['id'],digest,body,content_html,json.dumps(metadata,ensure_ascii=False),stamp,PARSER_VERSION)).lastrowid
        if parse_error: db.execute('UPDATE versions SET parse_error=? WHERE id=?',(parse_error,version))
        for occurrence in occurrences:
            db.execute('INSERT INTO urls(url,scheme,host,path,service,url_type,pattern,query_json,parameters,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET last_seen=excluded.last_seen',
                       (occurrence['url'],occurrence['scheme'],occurrence['host'],occurrence['path'],occurrence['service'],occurrence['url_type'],occurrence['pattern'],json.dumps(occurrence['query'],ensure_ascii=False),json.dumps(occurrence['parameters']),stamp,stamp))
            url_id = db.execute('SELECT id FROM urls WHERE url=?',(occurrence['url'],)).fetchone()[0]
            db.execute('INSERT INTO mentions(version_id,url_id,line_number,position,raw_value,context,day_label,time_label,event_label,team_a,team_b,kind,normalization) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (version,url_id,*[occurrence[key] for key in ('line_number','position','raw_value','context','day_label','time_label','event_label','team_a','team_b','kind')],json.dumps(occurrence['normalization'])))
        db.execute("UPDATE documents SET latest_version=?,title=?,author=?,published_raw=?,state='available',missing_count=0,last_error=NULL WHERE id=?",(version,title,author,published_raw,document['id']))
        return document['id'], True

def mark_unavailable(path, document_id):
    with connect(path) as db:
        db.execute("UPDATE documents SET missing_count=missing_count+1,state=CASE WHEN missing_count>=1 THEN 'unavailable' ELSE 'missing_suspected' END,last_error='not_available' WHERE id=?",(document_id,))

def search_mentions(path, filters, *, limit=50, offset=0):
    where, values = [], []
    if filters.get('q'):
        columns={'url':['u.url'],'event':['m.event_label'],'all':['d.title','m.context','u.url','m.event_label']}.get(filters.get('field','all'),['d.title','m.context','u.url','m.event_label'])
        where.append('('+' OR '.join(column+' LIKE ?' for column in columns)+')')
        values.extend(['%'+filters['q']+'%']*len(columns))
    for key, column in [('service','u.service'),('type','u.url_type'),('day','m.day_label')]:
        if filters.get(key): where.append(column+'=?'); values.append(filters[key])
    for key, symbol in [('since','>='),('until','<=')]:
        if filters.get(key): where.append("date(v.observed_at,'+9 hours')"+symbol+'?'); values.append(filters[key])
    if filters.get('history') != '1': where.append('v.id=d.latest_version')
    base=' FROM mentions m JOIN versions v ON v.id=m.version_id JOIN documents d ON d.id=v.document_id JOIN urls u ON u.id=m.url_id'
    clause=' WHERE '+' AND '.join(where) if where else ''
    with connect(path) as db:
        count=db.execute('SELECT COUNT(*)'+base+clause,values).fetchone()[0]
        rows=db.execute('SELECT m.*,u.url,u.service,u.url_type,u.pattern,u.parameters,u.first_seen,u.last_seen,d.id AS document_id,d.title,d.source,d.url AS source_url,d.state,d.kind AS document_kind,v.observed_at'+base+clause+' ORDER BY v.id DESC,m.line_number,m.position LIMIT ? OFFSET ?',values+[limit,offset]).fetchall()
        result=[dict(row) for row in rows]
        for row in result:
            observation=db.execute('SELECT checked_at,status,content_status FROM observations WHERE url_id=? ORDER BY checked_at DESC LIMIT 1',(row['url_id'],)).fetchone()
            row['verification']=dict(observation) if observation else None
            row['parameters']=json.loads(row['parameters'])
    return {'total':count,'items':result}

def import_observations(path, manifest):
    if manifest.get('schema_version')!=1: return
    with connect(path) as db:
        for channel in manifest.get('channels',[]):
            row=db.execute('SELECT id FROM urls WHERE url=?',(channel.get('url'),)).fetchone()
            if row:
                db.execute('INSERT OR IGNORE INTO observations(url_id,generation,checked_at,status,content_status,payload) VALUES(?,?,?,?,?,?)',
                           (row[0],manifest['generation'],channel['checked_at'],channel['status'],channel.get('content_status','unknown'),json.dumps(channel)))

def export_rows(path, filters):
    # The cursor holds one SQLite read snapshot throughout an export.
    where,values=[],[]
    if filters.get('q'):
        columns={'url':['u.url'],'event':['m.event_label'],'all':['d.title','m.context','u.url','m.event_label']}.get(filters.get('field','all'),['d.title','m.context','u.url','m.event_label'])
        where.append('('+' OR '.join(column+' LIKE ?' for column in columns)+')')
        values.extend(['%'+filters['q']+'%']*len(columns))
    for key,column in [('service','u.service'),('type','u.url_type'),('day','m.day_label')]:
        if filters.get(key): where.append(column+'=?'); values.append(filters[key])
    for key,symbol in [('since','>='),('until','<=')]:
        if filters.get(key): where.append("date(v.observed_at,'+9 hours')"+symbol+'?'); values.append(filters[key])
    if filters.get('history')!='1': where.append('v.id=d.latest_version')
    sql='''SELECT m.*,u.url,u.service,u.url_type,u.pattern,u.parameters,d.id AS document_id,
                  d.title,d.source,d.url AS source_url,d.state,v.observed_at
           FROM mentions m JOIN versions v ON v.id=m.version_id
           JOIN documents d ON d.id=v.document_id JOIN urls u ON u.id=m.url_id'''
    if where: sql+=' WHERE '+' AND '.join(where)
    with connect(path) as db:
        for row in db.execute(sql+' ORDER BY v.id DESC,m.line_number,m.position',values): yield dict(row)
