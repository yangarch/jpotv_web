"""Authenticated archive API. Credentials and SQLite files are private volumes."""
import csv
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import secrets
import time
from urllib.parse import urlsplit
from flask import Flask, Response, jsonify, request
from werkzeug.security import generate_password_hash, check_password_hash
from store import connect, initialize, ingest, search_mentions, export_rows

COOKIE='jpotv_archive_session'

def bootstrap(db_path, password=None):
    initialize(db_path)
    password_file=Path(db_path).parent/'admin-password'
    with connect(db_path) as db:
        if db.execute("SELECT 1 FROM settings WHERE key='password_hash'").fetchone(): return
        value=password or os.getenv('ARCHIVE_ADMIN_PASSWORD')
        if not value and password_file.exists(): value=password_file.read_text().strip()
        if not value:
            value=secrets.token_urlsafe(24)
            descriptor=os.open(password_file,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(descriptor,'w') as handle: handle.write(value+'\n')
        db.execute("INSERT OR IGNORE INTO settings VALUES('password_hash',?)",(generate_password_hash(value),))

def create_app(db_path=None, password=None, secure_cookie=None):
    app=Flask(__name__)
    app.config['MAX_CONTENT_LENGTH']=2097152
    db_path=db_path or os.getenv('ARCHIVE_DB','/archive/archive.sqlite3')
    secure_cookie=secure_cookie if secure_cookie is not None else os.getenv('COOKIE_SECURE','true').lower()!='false'
    bootstrap(db_path,password)

    @app.after_request
    def private_headers(response):
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='same-origin'
        return response

    @app.before_request
    def authorize():
        if request.method=='POST' and not isinstance(request.get_json(silent=True),dict): return jsonify(error='json_object_required'),400
        if request.method=='OPTIONS': return jsonify(error='not_allowed'),405
        origin=request.headers.get('Origin')
        if request.method!='GET' and origin and urlsplit(origin).netloc!=request.host:
            return jsonify(error='origin_not_allowed'),403
        if request.path in ('/health','/archive/api/login'): return None
        token=request.cookies.get(COOKIE,'')
        token_hash=hashlib.sha256(token.encode()).hexdigest()
        with connect(db_path) as db:
            session=db.execute('SELECT * FROM sessions WHERE token_hash=? AND expires>?',(token_hash,time.time())).fetchone()
        if not session: return jsonify(error='login_required'),401
        if request.method not in ('GET','HEAD') and not hmac.compare_digest(request.headers.get('X-Archive-CSRF',''),session['csrf']):
            return jsonify(error='csrf_required'),403
        request.archive_session=dict(session)

    @app.errorhandler(413)
    def too_large(error): return jsonify(error='request_too_large'),413

    @app.errorhandler(404)
    def not_found(error): return jsonify(error='not_found'),404

    @app.get('/health')
    def health(): return jsonify(ok=True)

    @app.post('/archive/api/login')
    def login():
        data=request.get_json(silent=True) or {}
        if not isinstance(data.get('password'),str) or len(data['password'])>1024: return jsonify(error='invalid_login'),400
        with connect(db_path) as db:
            db.execute('BEGIN IMMEDIATE')
            entry=db.execute("SELECT value FROM settings WHERE key='login_attempts'").fetchone()
            attempts=[stamp for stamp in json.loads(entry[0] if entry else '[]') if stamp>time.time()-60]
            if len(attempts)>=10: return jsonify(error='try_again_later'),429
            attempts.append(time.time())
            db.execute("INSERT INTO settings VALUES('login_attempts',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(json.dumps(attempts),))
            saved=db.execute("SELECT value FROM settings WHERE key='password_hash'").fetchone()[0]
        if data.get('username','admin')!='admin' or not check_password_hash(saved,data['password']): return jsonify(error='invalid_login'),401
        token,csrf=secrets.token_urlsafe(32),secrets.token_urlsafe(24)
        with connect(db_path) as db:
            db.execute('DELETE FROM sessions WHERE expires<?',(time.time(),))
            db.execute('INSERT INTO sessions VALUES(?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),csrf,time.time()+28800))
        response=jsonify(username='admin',csrf=csrf)
        response.set_cookie(COOKIE,token,max_age=28800,secure=secure_cookie,httponly=True,samesite='Strict',path='/archive')
        return response

    @app.get('/archive/api/session')
    def session(): return jsonify(username='admin',csrf=request.archive_session['csrf'])

    @app.post('/archive/api/logout')
    def logout():
        with connect(db_path) as db: db.execute('DELETE FROM sessions WHERE token_hash=?',(request.archive_session['token_hash'],))
        response=jsonify(ok=True)
        response.delete_cookie(COOKIE,path='/archive',secure=secure_cookie,httponly=True,samesite='Strict')
        return response

    @app.get('/archive/api/stats')
    def stats():
        with connect(db_path) as db:
            counts={table:db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0] for table in ('documents','versions','urls','mentions','observations')}
            sources=[dict(row) for row in db.execute('SELECT * FROM sources')]
            services=[dict(row) for row in db.execute('SELECT service,COUNT(*) AS count FROM urls GROUP BY service ORDER BY count DESC')]
        return jsonify(counts=counts,sources=sources,services=services)

    def pagination():
        try: return min(200,max(1,int(request.args.get('limit','50')))),max(0,int(request.args.get('offset','0')))
        except ValueError: return 50,0

    @app.get('/archive/api/mentions')
    def mentions():
        limit,offset=pagination()
        return jsonify(search_mentions(db_path,request.args,limit=limit,offset=offset))

    @app.get('/archive/api/documents')
    def documents():
        limit,offset=pagination()
        value='%'+request.args.get('q','')+'%'
        with connect(db_path) as db:
            total=db.execute('SELECT COUNT(*) FROM documents WHERE title LIKE ? OR EXISTS(SELECT 1 FROM versions v WHERE v.document_id=documents.id AND v.body LIKE ?)',(value,value)).fetchone()[0]
            items=[dict(row) for row in db.execute('SELECT d.*,(SELECT COUNT(*) FROM versions v WHERE v.document_id=d.id) AS version_count FROM documents d WHERE d.title LIKE ? OR EXISTS(SELECT 1 FROM versions v WHERE v.document_id=d.id AND v.body LIKE ?) ORDER BY id DESC LIMIT ? OFFSET ?',(value,value,limit,offset))]
        return jsonify(items=items,total=total)

    @app.get('/archive/api/documents/<int:document_id>')
    def document(document_id):
        with connect(db_path) as db:
            row=db.execute('SELECT * FROM documents WHERE id=?',(document_id,)).fetchone()
            if not row: return jsonify(error='not_found'),404
            versions=[dict(v) for v in db.execute('SELECT * FROM versions WHERE document_id=? ORDER BY id DESC',(document_id,))]
        return jsonify(document=dict(row),versions=versions)

    @app.post('/archive/api/import')
    def manual_import():
        data=request.get_json(silent=True) or {}
        body=data.get('body','')
        if not isinstance(body,str) or not body.strip(): return jsonify(error='body_required'),400
        title=data.get('title') or '사용자 제공 자료'
        url=data.get('url') or ''
        if not isinstance(title,str) or not isinstance(url,str) or not isinstance(data.get('published_raw',''),str) or len(title)>500: return jsonify(error='invalid_metadata'),400
        if url and urlsplit(url).scheme not in ('http','https'): return jsonify(error='invalid_source_url'),400
        # Manual evidence is never attributed to an unverified gallery post.
        identity=hashlib.sha256((title+'\n'+url+'\n'+body).encode()).hexdigest()
        document_id,changed=ingest(db_path,source='manual',external_id=identity,title=title,body=body,url=url,published_raw=data.get('published_raw') or '')
        return jsonify(id=document_id,changed=changed)

    @app.get('/archive/api/patterns')
    def patterns():
        with connect(db_path) as db:
            rows=db.execute('SELECT u.service,u.pattern,COUNT(DISTINCT u.id) AS url_count,COUNT(m.id) AS occurrence_count,MIN(u.first_seen) AS first_seen,MAX(u.last_seen) AS last_seen FROM urls u LEFT JOIN mentions m ON m.url_id=u.id WHERE u.pattern LIKE ? OR u.service LIKE ? GROUP BY u.service,u.pattern ORDER BY last_seen DESC',('%'+request.args.get('q','')+'%',)*2).fetchall()
        return jsonify(items=[dict(row) for row in rows])

    @app.post('/archive/api/source')
    def source_settings():
        data=request.get_json(silent=True) or {}
        enabled=data.get('enabled',True)
        interval=data.get('interval_seconds',60)
        if not isinstance(enabled,bool) or type(interval)!=int or not 60<=interval<=3600: return jsonify(error='invalid_settings'),400
        with connect(db_path) as db: db.execute("UPDATE sources SET enabled=?,interval_seconds=?,next_scan=? WHERE id='dcinside:link'",(int(enabled),interval,time.time()))
        return jsonify(ok=True)

    @app.post('/archive/api/scan')
    def scan_request():
        with connect(db_path) as db:
            db.execute("UPDATE sources SET next_scan=0 WHERE id='dcinside:link' AND enabled=1")
        return jsonify(ok=True)

    @app.get('/archive/api/export/<format>')
    def export(format):
        if format not in ('csv','json'): return jsonify(error='invalid_format'),400
        filters=request.args.to_dict()
        fields=['id','document_id','version_id','source','source_url','title','state','observed_at','url','raw_value','service','url_type','pattern','parameters','day_label','time_label','event_label','team_a','team_b','line_number','kind','context','normalization']
        def chunks():
            if format=='json':
                yield '['
                first=True
                for row in export_rows(db_path,filters):
                    yield ('' if first else ',')+json.dumps(row,ensure_ascii=False)
                    first=False
                yield ']'
            else:
                yield '\ufeff'
                buffer=io.StringIO(newline='')
                writer=csv.writer(buffer)
                writer.writerow(fields)
                yield buffer.getvalue()
                for row in export_rows(db_path,filters):
                    buffer.seek(0); buffer.truncate(0)
                    # Prevent spreadsheet formula execution in exported text.
                    values=[str(row.get(key,'') if row.get(key) is not None else '') for key in fields]
                    writer.writerow(["'"+value if value.lstrip().startswith(('=','+','-','@')) else value for value in values])
                    yield buffer.getvalue()
        return Response(chunks(),content_type='application/json; charset=utf-8' if format=='json' else 'text/csv; charset=utf-8',headers={'Content-Disposition':f'attachment; filename="link-archive.{format}"'})

    return app
