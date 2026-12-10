"""Single-leader poller; archives first, analyzes locally, never opens found URLs."""
import fcntl
import json
import logging
import os
from pathlib import Path
import signal
import threading
import time
from dcinside import Gallery, FetchError, Unavailable
from store import connect, initialize, ingest, import_observations, mark_unavailable, utcnow

LOG=logging.getLogger('archive-worker')

def scan(db_path, gallery=None, budget=8, request_gap=1):
    gallery=gallery or Gallery()
    with connect(db_path) as db:
        source=dict(db.execute("SELECT * FROM sources WHERE id='dcinside:link'").fetchone())
    if not source['enabled']: return
    stamp=utcnow()
    started=time.time()
    try:
        listings=gallery.listing()
        if not source['last_success'] and len(listings)>=50:
            listings+=gallery.listing(page=2)
        with connect(db_path) as db:
            for record in listings:
                db.execute("INSERT OR IGNORE INTO documents(source,external_id,title,author,published_raw,url,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?)",
                           ('dcinside:link',record['id'],record['title'],record['author'],record['published_raw'],
                            'https://gall.dcinside.com/mgallery/board/view/?id=link&no='+record['id'],stamp,stamp))
            candidates=[dict(row) for row in db.execute("SELECT * FROM documents WHERE source='dcinside:link' AND kind='post' AND next_fetch<=? ORDER BY (latest_version IS NULL) DESC,CASE WHEN latest_version IS NULL THEN -CAST(external_id AS INTEGER) ELSE next_fetch END LIMIT ?",(time.time(),budget))]
        comment_errors=[]
        post_errors=[]
        for record in candidates:
            try:
                post,url=gallery.post(record['external_id'])
                token=post.pop('comment_token')
                document_id,_=ingest(db_path,source='dcinside:link',external_id=record['external_id'],url=url,**post)
                try:
                    comments,complete=gallery.comments(record['external_id'],token,url)
                    for comment in comments:
                        if comment.pop('deleted'):
                            with connect(db_path) as db:
                                old=db.execute('SELECT id FROM documents WHERE source=? AND external_id=?',('dcinside:link',record['external_id']+':comment:'+comment['id'])).fetchone()
                            if old: mark_unavailable(db_path,old[0])
                            continue
                        comment_id=comment.pop('id')
                        ingest(db_path,source='dcinside:link',external_id=record['external_id']+':comment:'+comment_id,
                               kind='comment',parent_id=document_id,title=post['title']+' · 댓글',url=url+'#comment_'+comment_id,**comment)
                    if not complete: comment_errors.append('comment_page_limit_reached')
                except (FetchError,ValueError,KeyError,TypeError):
                    comment_errors.append('comments_fetch_failed')
            except Unavailable:
                mark_unavailable(db_path,record['id'])
            except (FetchError,ValueError,KeyError,TypeError) as error:
                post_errors.append(type(error).__name__)
                with connect(db_path) as db: db.execute('UPDATE documents SET last_error=? WHERE id=?',('fetch_failed',record['id']))
            finally:
                with connect(db_path) as db: db.execute('UPDATE documents SET next_fetch=? WHERE id=?',(time.time()+300,record['id']))
            if request_gap: time.sleep(request_gap)
        with connect(db_path) as db:
            db.execute("UPDATE sources SET last_scan=?,last_success=?,next_scan=?,failure_count=0,error=?,comment_error=? WHERE id='dcinside:link'",
                       (stamp,utcnow(),max(time.time()+5,started+source['interval_seconds']),'some_posts_failed' if post_errors else None,','.join(sorted(set(comment_errors))) or None))
        LOG.info('Gallery scan: discovered=%s fetched=%s post_errors=%s comment_errors=%s',len(listings),len(candidates),len(post_errors),len(comment_errors))
    except Exception as error:
        failures=source['failure_count']+1
        with connect(db_path) as db:
            db.execute("UPDATE sources SET last_scan=?,error=?,failure_count=?,next_scan=? WHERE id='dcinside:link'",
                       (stamp,str(error)[:160] if isinstance(error,FetchError) else type(error).__name__,failures,time.time()+min(3600,60*2**min(failures,5))))
        LOG.warning('Gallery scan failed: %s; archived data retained',type(error).__name__)

def run(db_path, once=False):
    initialize(db_path)
    stop=threading.Event()
    signal.signal(signal.SIGTERM,lambda *_:stop.set())
    signal.signal(signal.SIGINT,lambda *_:stop.set())
    gallery=Gallery()
    with (Path(db_path).parent/'worker.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while not stop.is_set():
            with connect(db_path) as db: source=db.execute("SELECT enabled,next_scan FROM sources WHERE id='dcinside:link'").fetchone()
            if source['enabled'] and source['next_scan']<=time.time(): scan(db_path,gallery)
            manifest=Path(os.getenv('CHANNEL_MANIFEST','/channels/manifest.json'))
            try: import_observations(db_path,json.loads(manifest.read_text()))
            except (OSError,ValueError,KeyError,TypeError): pass
            if once: break
            stop.wait(5)
    gallery.http.close()

if __name__=='__main__':
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    run(os.getenv('ARCHIVE_DB','/archive/archive.sqlite3'),'--once' in os.sys.argv)
