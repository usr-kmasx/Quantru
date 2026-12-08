"""Local SQLite chat archive. Pages never include attachment bodies."""
import contextlib
import hashlib
import json
import pathlib
import re
import sqlite3
import time
import uuid
from . import documents, attachment_store, html_edit

DB = pathlib.Path(__file__).resolve().parent / 'chats.sqlite3'
PAGE = 12

@contextlib.contextmanager
def connect():
    db = sqlite3.connect(DB, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        with db:
            yield db
    finally:
        db.close()

def init():
    with connect() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript("""
        CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY,title TEXT NOT NULL,updated REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS turns(chat TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
          seq INTEGER NOT NULL,text TEXT NOT NULL,answer TEXT NOT NULL DEFAULT '',
          thinking TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'pending',
          content TEXT NOT NULL,files TEXT NOT NULL,PRIMARY KEY(chat,seq));
        CREATE INDEX IF NOT EXISTS chats_updated ON chats(updated DESC,id);
        CREATE TABLE IF NOT EXISTS html_runtime_errors(
          chat TEXT NOT NULL,seq INTEGER NOT NULL,block_id TEXT NOT NULL,diagnostics TEXT NOT NULL,
          PRIMARY KEY(chat,seq,block_id),FOREIGN KEY(chat,seq) REFERENCES turns(chat,seq) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS generated_images(
          chat TEXT NOT NULL,seq INTEGER NOT NULL,idx INTEGER NOT NULL,png BLOB NOT NULL,prompt TEXT NOT NULL,
          PRIMARY KEY(chat,seq,idx), FOREIGN KEY(chat,seq) REFERENCES turns(chat,seq) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS shell_runs(
          chat TEXT NOT NULL,seq INTEGER NOT NULL,idx INTEGER NOT NULL,
          command TEXT NOT NULL,cwd TEXT NOT NULL,output TEXT NOT NULL DEFAULT '',
          exit_code INTEGER,status TEXT NOT NULL DEFAULT 'running',
          PRIMARY KEY(chat,seq,idx),FOREIGN KEY(chat,seq) REFERENCES turns(chat,seq) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS gallery_items(
          chat TEXT NOT NULL,seq INTEGER NOT NULL,idx INTEGER NOT NULL,position INTEGER NOT NULL,
          path TEXT NOT NULL,digest TEXT,status TEXT NOT NULL,error TEXT NOT NULL DEFAULT '',
          PRIMARY KEY(chat,seq,idx,position),
          FOREIGN KEY(chat,seq,idx) REFERENCES shell_runs(chat,seq,idx) ON DELETE CASCADE);
        UPDATE shell_runs SET status='interrupted' WHERE status='running';
        """)
        db.execute('BEGIN IMMEDIATE')
        if 'idx' not in {r[1] for r in db.execute('PRAGMA table_info(generated_images)')}:
            db.execute('ALTER TABLE generated_images RENAME TO generated_images_legacy')
            db.execute('''CREATE TABLE generated_images(
                chat TEXT NOT NULL,seq INTEGER NOT NULL,idx INTEGER NOT NULL,png BLOB NOT NULL,prompt TEXT NOT NULL,
                PRIMARY KEY(chat,seq,idx),FOREIGN KEY(chat,seq) REFERENCES turns(chat,seq) ON DELETE CASCADE)''')
            db.execute('INSERT INTO generated_images SELECT chat,seq,1,png,prompt FROM generated_images_legacy')
            db.execute('DROP TABLE generated_images_legacy')
        if 'generation_id' not in {r[1] for r in db.execute('PRAGMA table_info(turns)')}:
            db.execute('ALTER TABLE turns ADD COLUMN generation_id TEXT')
        if 'generation_stats' not in {r[1] for r in db.execute('PRAGMA table_info(turns)')}:
            db.execute('ALTER TABLE turns ADD COLUMN generation_stats TEXT')
        if 'thinking_boundaries' not in {r[1] for r in db.execute('PRAGMA table_info(turns)')}:
            db.execute('ALTER TABLE turns ADD COLUMN thinking_boundaries TEXT')
        if 'timeline' not in {r[1] for r in db.execute('PRAGMA table_info(turns)')}:
            db.execute('ALTER TABLE turns ADD COLUMN timeline TEXT')
        if 'html_edit' not in {r[1] for r in db.execute('PRAGMA table_info(turns)')}:
            db.execute('ALTER TABLE turns ADD COLUMN html_edit TEXT')
        if 'html_failure' not in {r[1] for r in db.execute('PRAGMA table_info(turns)')}:
            db.execute('ALTER TABLE turns ADD COLUMN html_failure TEXT')
        if 'html_change' not in {r[1] for r in db.execute('PRAGMA table_info(turns)')}:
            db.execute('ALTER TABLE turns ADD COLUMN html_change TEXT')
        if 'tool_context' not in {r[1] for r in db.execute('PRAGMA table_info(turns)')}:
            db.execute('ALTER TABLE turns ADD COLUMN tool_context TEXT')
        columns={r[1] for r in db.execute('PRAGMA table_info(shell_runs)')}
        if 'kind' not in columns:db.execute("ALTER TABLE shell_runs ADD COLUMN kind TEXT NOT NULL DEFAULT 'shell'")
        if 'image_digest' not in columns:db.execute('ALTER TABLE shell_runs ADD COLUMN image_digest TEXT')
        if 'gallery_total' not in columns:db.execute('ALTER TABLE shell_runs ADD COLUMN gallery_total INTEGER')
        db.execute("UPDATE turns SET status='stopped' WHERE status='pending'")
        from . import context_memory
        context_memory.init(db)
        documents.init(db)
        attachment_store.migrate(db)
    # Enable full auto-vacuum once, including for existing archives. It returns
    # deleted pages to the filesystem after commit/checkpoint.
    with connect() as db:
        if db.execute('PRAGMA auto_vacuum').fetchone()[0]!=1:
            db.execute('PRAGMA auto_vacuum=FULL')
            db.execute('VACUUM')
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    DB.chmod(0o600)

def ident(value):
    if not isinstance(value,str) or not re.fullmatch(r'[a-f0-9-]{36}',value):
        raise ValueError('Invalid chat ID')
    return value

def seqnum(value):
    if type(value) is not int or not 1 <= value <= 1000000000:
        raise ValueError('Invalid message number')
    return value

def list_chats(offset=0):
    with connect() as db:
        rows=db.execute('SELECT id,title,updated FROM chats ORDER BY updated DESC,id LIMIT 51 OFFSET ?', (max(0,offset),)).fetchall()
    return {'chats':[dict(r) for r in rows[:50]],'more':len(rows)>50}

def page(chat,before=None):
    ident(chat)
    with connect() as db:
        revision=db.execute('SELECT updated FROM chats WHERE id=?',(chat,)).fetchone()
        if not revision: raise ValueError('Chat not found')
        rows=db.execute('SELECT seq,text,answer,thinking,status,files,generation_stats,thinking_boundaries,timeline,html_edit,generation_id,EXISTS(SELECT 1 FROM generated_images g WHERE g.chat=turns.chat AND g.seq=turns.seq) AS generated_image FROM turns WHERE chat=? AND seq<? ORDER BY seq DESC LIMIT ?', (chat,before or 1000000001,PAGE+1)).fetchall()
        turns=[dict(r,files=json.loads(r['files']),generation_stats=json.loads(r['generation_stats']) if r['generation_stats'] else None) for r in reversed(rows[:PAGE])]
        for turn in turns:
            turn['code_revision']=html_edit.code_revision(turn.pop('generation_id'))
            turn['thinking_boundaries']=json.loads(turn['thinking_boundaries']) if turn['thinking_boundaries'] else []
            turn['timeline']=json.loads(turn['timeline']) if turn['timeline'] is not None else None
            turn['html_edit']=json.loads(turn['html_edit']) if turn['html_edit'] else None
            turn['shell_runs']=[dict(r) for r in db.execute('SELECT idx,command,cwd,output,exit_code,status,kind,gallery_total FROM shell_runs WHERE chat=? AND seq=? ORDER BY idx',(chat,turn['seq']))]
            for run in turn['shell_runs']:
                if run['kind']=='view_all_images':
                    run['gallery_items']=[dict(r) for r in db.execute('SELECT position,path,status,error FROM gallery_items WHERE chat=? AND seq=? AND idx=? ORDER BY position',(chat,turn['seq'],run['idx']))]
    return {'turns':turns,'more':len(rows)>PAGE,'revision':revision[0]}

def content(chat,seq):
    with connect() as db:
        row=db.execute('SELECT content FROM turns WHERE chat=? AND seq=?',(ident(chat),seqnum(seq))).fetchone()
        if row is None: raise ValueError('Message not found')
        return attachment_store.restore(db,chat,seq,json.loads(row[0]))

def sync_state(chat):
    from . import chat_sync
    with connect() as db:
        db.execute('BEGIN')
        rows=db.execute('SELECT id,title,updated FROM chats ORDER BY id').fetchall()
        revision=next((r['updated'] for r in rows if r['id']==chat),None)
        digest=hashlib.sha256(json.dumps([tuple(r) for r in rows],ensure_ascii=False).encode()).hexdigest()
        pending=db.execute("SELECT seq FROM turns WHERE chat=? AND status='pending' ORDER BY seq DESC LIMIT 1",(chat,)).fetchone()
    live=chat_sync.get(chat)
    return {'list_revision':digest,'revision':revision,'pending':pending[0] if pending else None,'live':live}

def verify_generation(chat,seq,owner):
    with connect() as db:
        row=db.execute('SELECT generation_id,status FROM turns WHERE chat=? AND seq=?',(ident(chat),seqnum(seq))).fetchone()
        if not row or row[0]!=owner or row[1]!='pending':raise ValueError('This message is no longer awaiting generation.')

def claim_generation(chat,seq,owner):
    from . import chat_sync
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT generation_id,status FROM turns WHERE chat=? AND seq=?',(ident(chat),seqnum(seq))).fetchone()
        if not row or row[0]!=owner or row[1]!='pending':raise ValueError('This message is no longer awaiting generation.')
        chat_sync.start(chat,seq,owner)

def html_edit_reference(target, seq):
    if isinstance(target,dict) and set(target)=={'block_id'}:
        selected,_,_,_=html_edit.block_coordinates(target['block_id'])
        if selected>=seq:raise ValueError('Select an HTML block from an earlier response.')
        return json.dumps(target)
    if not isinstance(target,dict) or set(target)!={'seq','segment','line','source'}:
        raise ValueError('Invalid HTML edit target.')
    src=seqnum(target['seq'])
    segment,line,source=(target[k] for k in ('segment','line','source'))
    if src>=seq or any(type(n) is not int or n<0 for n in (segment,line)):
        raise ValueError('Select an HTML block from an earlier completed response.')
    if not isinstance(source,str) or not source or html_edit.size(source)>html_edit.MAX_HTML_BYTES:
        raise ValueError('Select an HTML block of at most 1 MiB.')
    return json.dumps({'seq':src,'segment':segment,'line':line,'digest':html_edit.digest(source)})

def read_html_block(db,chat,ref):
    if 'block_id' in ref:
        selected,revision,offset,line=html_edit.block_coordinates(ref['block_id'])
    else:
        selected,revision,offset,line=ref['seq'],None,ref['segment'],ref['line']
    src=db.execute("SELECT answer,timeline,status,generation_id,html_edit FROM turns WHERE chat=? AND seq=? AND status<>'pending'",(chat,selected)).fetchone()
    if src is None:
        raise ValueError('The selected HTML block changed or is no longer available. Select it again.')
    actual_revision=html_edit.code_revision(src['generation_id'])
    if revision is not None and revision!=actual_revision:
        raise ValueError('The selected HTML block changed or is no longer available. Select it again.')
    source=src['answer']
    if src['timeline'] is not None:
        segment=next((item for item in json.loads(src['timeline'])
                      if item['kind']=='text' and item['start']==offset),None)
        if (src['status']!='complete' or src['html_edit']) and not (segment and segment.get('html_result')):
            raise ValueError('The selected HTML block changed or is no longer available. Select it again.')
        source=source[segment['start']:segment['end']] if segment else ''
    elif offset!=0 or src['status']!='complete' or src['html_edit']:
        source=''
    source=html_edit.resolve_fence(source,line,ref.get('digest'))
    if not source or html_edit.size(source)>html_edit.MAX_HTML_BYTES:
        raise ValueError('Select an HTML block of at most 1 MiB.')
    return source,html_edit.block_id(selected,actual_revision,offset,line)

def html_edit_job(chat, seq):
    with connect() as db:
        db.execute('BEGIN')
        row=db.execute('SELECT html_edit FROM turns WHERE chat=? AND seq=?',(ident(chat),seqnum(seq))).fetchone()
        if not row or not row['html_edit']:return None,None,None
        ref=json.loads(row['html_edit'])
        if 'repair' in ref:
            failed=db.execute("SELECT html_failure FROM turns WHERE chat=? AND seq=? AND generation_id=? AND status='error'",
                              (chat,ref['repair'],ref['generation_id'])).fetchone()
            if not failed or not failed['html_failure']:
                raise ValueError('The failed HTML attempt is no longer available.')
            repair=json.loads(failed['html_failure'])
            return repair['source'],repair,f"draft:{ref['repair']}:{html_edit.code_revision(ref['generation_id'])}"
        source,version=read_html_block(db,chat,ref)
        return source,None,version

def read_html_runtime_errors(db,chat,version):
    seq,_,_,_=html_edit.block_coordinates(version)
    row=db.execute('SELECT diagnostics FROM html_runtime_errors WHERE chat=? AND seq=? AND block_id=?',(chat,seq,version)).fetchone()
    return json.loads(row['diagnostics']) if row else []

def html_runtime_errors(chat,version):
    with connect() as db:
        return read_html_runtime_errors(db,chat,version)

def save_html_runtime_errors(db,chat,version,reports):
    seq,_,_,_=html_edit.block_coordinates(version)
    source,_=read_html_block(db,chat,{'block_id':version})
    saved=read_html_runtime_errors(db,chat,version)
    for diagnostic in html_edit.runtime_diagnostics(source,reports):
        if diagnostic not in saved and len(saved)<html_edit.MAX_RUNTIME_ERRORS:saved.append(diagnostic)
    if saved:
        db.execute("""INSERT INTO html_runtime_errors(chat,seq,block_id,diagnostics) VALUES(?,?,?,?)
            ON CONFLICT(chat,seq,block_id) DO UPDATE SET diagnostics=excluded.diagnostics""",
            (chat,seq,version,json.dumps(saved,ensure_ascii=False)))

def mutate(op,d,authoritative=False):
    chat=ident(d['chat'])
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        from . import chat_sync
        if op=='html-diagnostics':
            save_html_runtime_errors(db,chat,d['block_id'],d['diagnostics'])
            return {}
        if op in ('begin','delete') and chat_sync.get(chat):raise ValueError('This chat is generating on another device.')
        current=db.execute('SELECT updated FROM chats WHERE id=?',(chat,)).fetchone()
        revision=current[0] if current else None
        if op=='begin' and 'expected_revision' in d and revision!=d['expected_revision']:
            raise ValueError('Chat changed on another device. Your message was not sent. Try again.')
        if op in ('begin','delete'):
            pending=db.execute("SELECT 1 FROM turns WHERE chat=? AND status='pending' AND generation_id IS NOT NULL",(chat,)).fetchone()
            if pending and revision is not None and time.time()-revision<45:
                raise ValueError('This chat is generating on another device.')
        if op=='delete':
            db.execute('DELETE FROM chats WHERE id=?',(chat,))
            attachment_store.collect(db)
            db.commit()
            # A checkpoint releases the WAL after auto-vacuum has moved
            # live pages and truncated the logical database. Readers may
            # defer it; never fail an already committed deletion.
            try:db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            except sqlite3.OperationalError:pass
            return {}
        if op=='rename':
            title=d['title'].strip()[:100]
            if not title: raise ValueError('Title required')
            db.execute('UPDATE chats SET title=? WHERE id=?',(title,chat))
            return {}
        seq=seqnum(d['seq'])
        if op=='begin':
            text=d['text']; files=d['files']; value=d['content']
            if not isinstance(text,str) or not isinstance(files,list) or not isinstance(value,(str,list)): raise ValueError('Invalid message')
            if len(files)>16: raise ValueError('Too many attachments')
            owner=d.get('generation_id')
            if owner is not None:ident(owner)
            if d.get('mode')=='append':
                latest=db.execute('SELECT COALESCE(max(seq),0) FROM turns WHERE chat=?',(chat,)).fetchone()[0]
                if seq!=latest+1:raise ValueError('Chat changed on another device. Your message was not sent. Try again.')
            reference=None
            if d.get('mode')=='replace':
                previous=db.execute('SELECT html_edit FROM turns WHERE chat=? AND seq=?',(chat,seq)).fetchone()
                if not previous:raise ValueError('Message no longer exists.')
                reference=previous['html_edit']
            elif d.get('html_edit') is not None:
                if d.get('mode')!='append':raise ValueError('HTML edits must append a new message.')
                target=d['html_edit']
                if isinstance(target,dict) and set(target)=={'repair','generation_id'}:
                    failed_seq=seqnum(target['repair'])
                    generation_id=ident(target['generation_id'])
                    failed=db.execute("SELECT 1 FROM turns WHERE chat=? AND seq=? AND generation_id=? AND status='error' AND html_failure IS NOT NULL",
                                      (chat,failed_seq,generation_id)).fetchone()
                    if failed_seq>=seq or not failed:
                        raise ValueError('The failed HTML attempt is no longer available.')
                    reference=json.dumps({'repair':failed_seq,'generation_id':generation_id})
                else:
                    reference=html_edit_reference(target,seq)
                    if d.get('runtime_diagnostics') is not None and 'block_id' in target:
                        save_html_runtime_errors(db,chat,target['block_id'],d['runtime_diagnostics'])
            prepared=documents.prepare(value)
            title=' '.join(text.split())[:70] or (prepared[0][1][:70] if prepared else 'Attachment')
            db.execute('INSERT OR IGNORE INTO chats VALUES(?,?,?)',(chat,title,time.time()))
            # Editing/retrying an existing turn replaces its later branch.
            db.execute('DELETE FROM turns WHERE chat=? AND seq>?',(chat,seq))
            db.execute('DELETE FROM generated_images WHERE chat=? AND seq=?',(chat,seq))
            db.execute('DELETE FROM shell_runs WHERE chat=? AND seq=?',(chat,seq))
            db.execute('DELETE FROM html_runtime_errors WHERE chat=? AND seq=?',(chat,seq))
            db.execute("""INSERT INTO turns(chat,seq,text,content,files,generation_id,html_edit) VALUES(?,?,?,?,?,?,?)
                 ON CONFLICT(chat,seq) DO UPDATE SET text=excluded.text,content=excluded.content,files=excluded.files,
                 answer='',thinking='',status='pending',generation_stats=NULL,thinking_boundaries=NULL,timeline=NULL,
                 generation_id=excluded.generation_id,html_edit=excluded.html_edit,html_failure=NULL,html_change=NULL,tool_context=NULL""",(chat,seq,text,json.dumps(text,ensure_ascii=False),json.dumps(files,ensure_ascii=False),owner,reference))
            value=documents.store(db,chat,seq,value,prepared)
            value=attachment_store.store(db,chat,seq,value)
            db.execute('UPDATE turns SET content=? WHERE chat=? AND seq=?',(json.dumps(value,ensure_ascii=False),chat,seq))
            attachment_store.collect(db)
            revision=time.time()
            db.execute('UPDATE chats SET updated=? WHERE id=?',(revision,chat))
            return {'revision':revision,'code_revision':html_edit.code_revision(owner)}
        elif op=='finish':
            state=d['status']
            if state not in ('complete','stopped','error'): raise ValueError('Invalid status')
            row=db.execute('SELECT generation_id,status,html_edit FROM turns WHERE chat=? AND seq=?',(chat,seq)).fetchone()
            if not row or row[0]!=d.get('generation_id'):raise ValueError('Message was changed on another device.')
            if row[1]!='pending' and row[0] is not None:return {'revision':revision}
            live=chat_sync.get(chat)
            if live and not authoritative:return {'revision':revision,'pending':True}
            if live:
                state='error' if live['failed'] else 'complete' if live['done'] else 'stopped'
                answer=live['answer'];thinking=live['thinking']
                metrics=live.get('generation_stats')
                boundaries=live.get('thinking_boundaries',[])
                timeline=chat_sync.final_timeline(live,state)
            else:
                answer=d['answer'];thinking=d['thinking']
                metrics=None;boundaries=[];timeline=None
                if state=='error' and not answer and not thinking and isinstance(d.get('error'),str):
                    timeline=[{'id':1,'kind':'error','message':d['error'][:4000]}]
            failure=d.get('html_failure') if authoritative and state=='error' else None
            change=d.get('html_change') if authoritative else None
            if row['html_edit'] and timeline:
                answer=html_edit.redact_echoes(answer,timeline)
            tool_context=d.get('tool_context') if authoritative else None
            db.execute('UPDATE turns SET answer=?,thinking=?,status=?,generation_stats=?,thinking_boundaries=?,timeline=?,html_failure=?,html_change=?,tool_context=? WHERE chat=? AND seq=?',
                       (answer,thinking,state,json.dumps(metrics) if metrics else None,json.dumps(boundaries) if boundaries else None,json.dumps(timeline,ensure_ascii=False) if timeline is not None else None,json.dumps(failure,ensure_ascii=False) if failure is not None else None,json.dumps(change,ensure_ascii=False) if change is not None else None,tool_context,chat,seq))
        else: raise ValueError('Unknown operation')
        revision=time.time()
        db.execute('UPDATE chats SET updated=? WHERE id=?',(revision,chat))
    return {'revision':revision}

def model_messages(chat,seq,context):
    """Select a bounded recent suffix. Old attachments are not sent again."""
    chat=ident(chat);seq=seqnum(seq)
    current=content(chat,seq)
    def cost(text):
        return len(text.encode('utf-8'))//2+32
    current_text=current if isinstance(current,str) else ' '.join(p.get('text','') for p in current if isinstance(p,dict))
    budget=max(0,int(context*.65)-cost(current_text))
    if isinstance(current,list):
        budget=max(0,budget-2048*sum(p.get('type')!='text' for p in current if isinstance(p,dict)))
    result=[]
    with connect() as db:
        # Lengths first, to avoid reading giant old code blocks unnecessarily.
        rows=db.execute("""SELECT seq,length(CAST(text AS BLOB)) + length(CAST(answer AS BLOB)) AS size
           FROM turns WHERE chat=? AND seq<? AND answer<>'' ORDER BY seq DESC LIMIT 64""",(chat,seq)).fetchall()
        for row in rows:
            if row['size']//2+64>budget: break
            t=db.execute('SELECT text,answer,files FROM turns WHERE chat=? AND seq=?',(chat,row['seq'])).fetchone()
            u=t['text']
            if json.loads(t['files']): u=(u+'\n[Earlier attachments omitted from model context.]').strip()
            n=cost(u)+cost(t['answer'])
            if n>budget: break
            budget-=n
            result.insert(0,[{'role':'user','content':u},{'role':'assistant','content':t['answer']}])
    return [m for pair in result for m in pair]+[{'role':'user','content':current}]

def user_text(chat,seq):
    with connect() as db:
        row=db.execute('SELECT text FROM turns WHERE chat=? AND seq=?',(ident(chat),seqnum(seq))).fetchone()
        return row[0] if row else ''

def store_image(chat,seq,png,prompt,idx=1):
    with connect() as db:
        db.execute('INSERT OR REPLACE INTO generated_images VALUES(?,?,?,?,?)',(ident(chat),seqnum(seq),seqnum(idx),png,prompt))

def generated_image(chat,seq,idx=None):
    with connect() as db:
        key=(ident(chat),seqnum(seq))
        if idx is None:
            row=db.execute('SELECT png FROM generated_images WHERE chat=? AND seq=? ORDER BY idx DESC LIMIT 1',key).fetchone()
        else:
            row=db.execute('SELECT png FROM generated_images WHERE chat=? AND seq=? AND idx=?',(*key,seqnum(idx))).fetchone()
        return row[0] if row else None

def start_shell(chat,seq,idx,command,cwd,kind='shell'):
    with connect() as db:
        db.execute('INSERT INTO shell_runs(chat,seq,idx,command,cwd,kind) VALUES(?,?,?,?,?,?)',(ident(chat),seqnum(seq),idx,command,cwd,kind))

def finish_shell(chat,seq,idx,output,code,status,image_digest=None):
    with connect() as db:
        db.execute('UPDATE shell_runs SET output=?,exit_code=?,status=?,image_digest=? WHERE chat=? AND seq=? AND idx=?',(output,code,status,image_digest,ident(chat),seqnum(seq),idx))

def viewed_image_reference(chat,seq,idx):
    with connect() as db:
        row=db.execute("SELECT command,image_digest FROM shell_runs WHERE chat=? AND seq=? AND idx=? AND kind='view_image' AND status='complete' AND image_digest IS NOT NULL",(ident(chat),seqnum(seq),seqnum(idx))).fetchone()
        return tuple(row) if row else None


def set_gallery_total(chat,seq,idx,total):
    with connect() as db:
        db.execute("UPDATE shell_runs SET gallery_total=? WHERE chat=? AND seq=? AND idx=? AND kind='view_all_images'",(total,ident(chat),seqnum(seq),idx))

def store_gallery_items(chat,seq,idx,items):
    with connect() as db:
        db.executemany('INSERT INTO gallery_items(chat,seq,idx,position,path,digest,status,error) VALUES(?,?,?,?,?,?,?,?)',
                       [(ident(chat),seqnum(seq),idx,i['position'],i['path'],i.get('digest'),i['status'],i.get('error','')) for i in items])

def gallery_image_reference(chat,seq,idx,position):
    with connect() as db:
        row=db.execute("SELECT path,digest FROM gallery_items WHERE chat=? AND seq=? AND idx=? AND position=? AND status='viewed' AND digest IS NOT NULL",(ident(chat),seqnum(seq),seqnum(idx),seqnum(position))).fetchone()
        return tuple(row) if row else None

def append_gallery_notes(chat,seq,idx,notes):
    with connect() as db:
        db.execute("UPDATE shell_runs SET output=output||? WHERE chat=? AND seq=? AND idx=? AND kind='view_all_images'",(notes,ident(chat),seqnum(seq),idx))

def finish_gallery(chat,seq,idx,status):
    with connect() as db:
        db.execute("UPDATE shell_runs SET status=? WHERE chat=? AND seq=? AND idx=? AND kind='view_all_images'",(status,ident(chat),seqnum(seq),idx))

def read_gallery_results(chat,args):
    """Resolve saved gallery positions without consulting the filesystem or model."""
    chat=ident(chat)
    if not isinstance(args,dict):raise ValueError('Invalid gallery lookup.')
    seq=args.get('seq');idx=args.get('idx')
    if (seq is None)!=(idx is None):raise ValueError('Provide both seq and idx, or omit both for the latest gallery.')
    start=seqnum(args.get('start',1))
    limit=args.get('limit',10)
    if type(limit) is not int or not 1<=limit<=10:raise ValueError('Limit must be 1 to 10.')
    positions=args.get('positions')
    if positions is not None:
        if not isinstance(positions,list) or not 1<=len(positions)<=10:raise ValueError('Provide 1 to 10 image numbers.')
        positions=sorted(set(seqnum(i) for i in positions))
    with connect() as db:
        if seq is None:
            run=db.execute("SELECT seq,idx,command,status,gallery_total FROM shell_runs WHERE chat=? AND kind='view_all_images' ORDER BY seq DESC,idx DESC LIMIT 1",(chat,)).fetchone()
        else:
            run=db.execute("SELECT seq,idx,command,status,gallery_total FROM shell_runs WHERE chat=? AND seq=? AND idx=? AND kind='view_all_images'",(chat,seqnum(seq),seqnum(idx))).fetchone()
        if run is None:raise ValueError('No matching image gallery in this conversation.')
        key=(chat,run['seq'],run['idx'])
        fields='SELECT position AS image_number,path AS absolute_path,status,error FROM gallery_items WHERE chat=? AND seq=? AND idx=?'
        if positions is not None:
            rows=db.execute(fields+' AND position IN ('+','.join('?' for _ in positions)+') ORDER BY position',(*key,*positions)).fetchall()
            missing=sorted(set(positions)-{r['image_number'] for r in rows})
            next_start=None
        else:
            rows=db.execute(fields+' AND position>=? ORDER BY position LIMIT ?',(*key,start,limit+1)).fetchall()
            next_start=rows[limit]['image_number'] if len(rows)>limit else None
            rows=rows[:limit];missing=[]
        return {'status':'success','gallery':{'seq':run['seq'],'idx':run['idx'],'directory':run['command'],'status':run['status'],'total':run['gallery_total']},
                'items':[dict(r) for r in rows],'missing_positions':missing,'next_start':next_start,
                'note':'Exact historical paths, not classifications. Files may have changed since inspection. Never guess paths for missing positions.'}
