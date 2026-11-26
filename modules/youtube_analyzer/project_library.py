"""Reversible on-disk channel library, preserving working project paths."""
import hashlib
import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path
from core import paths
from .upload_discovery import _read_json, _video_files, _metadata_for
from .youtube_upload import _write_json_atomic, _get_access_token, _youtube_service
from .youtube_accounts import list_accounts

LOCK = threading.RLock()

def registry():
    return Path(paths.DATA_DIR) / 'data' / 'project_library.json'

def safe_name(value):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', str(value))
    name = re.sub(r'\s+', ' ', name).strip(' .')[:85].rstrip(' .') or 'Sans titre'
    if name.upper().split('.')[0] in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}:
        name = '_' + name
    return name

def remote_inventory(account):
    token = _get_access_token(account)
    if not token:
        raise ValueError('Reconnexion YouTube requise')
    service = _youtube_service(token)
    channels = service.channels().list(part='id,snippet,contentDetails', mine=True).execute().get('items', [])
    if len(channels) != 1:
        raise ValueError('Chaîne connectée non identifiée')
    ch = channels[0]
    playlist = ch['contentDetails']['relatedPlaylists']['uploads']
    ids, page = [], None
    while True:
        result = service.playlistItems().list(part='contentDetails', playlistId=playlist, maxResults=50, pageToken=page).execute()
        ids.extend(i['contentDetails']['videoId'] for i in result.get('items', []))
        page = result.get('nextPageToken')
        if not page:
            break
    videos = {}
    for start in range(0, len(ids), 50):
        result = service.videos().list(part='snippet,status', id=','.join(ids[start:start+50])).execute()
        for v in result.get('items', []):
            videos[v['id']] = {'title':v['snippet']['title'], 'date':v['snippet'].get('publishedAt','')[:10],
                              'visibility':v.get('status',{}).get('privacyStatus',''),
                              'scheduled':bool(v.get('status',{}).get('publishAt'))}
    return {'id': ch['id'], 'name':ch['snippet']['title'], 'videos':videos}

def preview(sync=False):
    root = Path(paths.PROJECTS_DIR).resolve()
    previous = _read_json(registry())
    accounts = {a['id']: a for a in list_accounts()}
    remote, errors = {}, {}
    if sync:
        for account in accounts:
            try:
                remote[account] = remote_inventory(account)
            except Exception as exc:
                errors[account] = str(exc)
    queues = list(root.rglob('*upload*.json')) + list((Path(paths.DATA_DIR)/'data'/'local_upload_calendar').glob('*.json'))
    references = {}
    for q in queues:
        data = _read_json(q)
        for v in data.get('videos', []):
            if v.get('video'):
                references.setdefault(str(Path(v['video']).resolve()), []).append((data, v))
    rows = []
    for meta_path in root.rglob('project.json'):
        project = meta_path.parent
        if project.is_symlink():
            continue
        data, plan = _read_json(meta_path), _read_json(project/'plan.json')
        account = str(data.get('youtube_account_id') or '')
        if not account:
            account = 'unassigned'
        for video in _video_files(project):
            video = video.resolve()
            key = hashlib.sha256(str(video).encode()).hexdigest()[:12]
            meta = _metadata_for(project, video, data, plan)
            refs = references.get(str(video), [])
            if account == 'unassigned':
                known_accounts = {str(q.get('account_id')) for q,v in refs if q.get('platform','youtube')=='youtube' and q.get('account_id') in accounts}
                if len(known_accounts)==1:
                    account = known_accounts.pop()
            yt = [(q,v) for q,v in refs if q.get('platform','youtube')=='youtube' and q.get('account_id')==account and v.get('video_id')]
            vid = yt[-1][1]['video_id'] if yt else ''
            info = remote.get(account,{}).get('videos',{}).get(vid)
            old = previous.get('items',{}).get(key,{})
            state = 'À vérifier'
            if info:
                state = 'Sur YouTube'
            elif vid and account in remote:
                # An ID absent from a listing is not proof of deletion.
                state = 'À vérifier'
            elif not vid and any(v.get('status') in ('pending','scheduled') for q,v in refs):
                state = 'À publier'
            removed = _read_json(registry().with_name('library_removed.json'))
            if vid and vid in removed.get(account, []):
                state = 'Retirées de YouTube'
            if any(q.get('platform')=='facebook' and v.get('video_id') for q,v in refs):
                state = 'Publié sur Facebook' if not info else state
            if not sync and old and not (vid and vid in removed.get(account, [])):
                state = old.get('state',state)
            channel = remote.get(account,{}).get('name') or data.get('channel_name') or accounts.get(account,{}).get('name') or 'À identifier'
            title = info['title'] if info else meta['title']
            date = info['date'] if info else datetime.fromtimestamp(video.stat().st_mtime).strftime('%Y-%m-%d')
            dest = root / safe_name(channel) / state / (safe_name(date+' — '+title)+' ['+key+']')
            rows.append({'key':key,'account':account,'channel':channel,'title':title,'state':state,'date':date,
                         'video_id':vid,'visibility':info.get('visibility','') if info else '',
                         'source':str(video),'thumbnail':meta.get('thumbnail',''),'destination':str(dest),
                         'existing':old.get('destination',''), 'project':str(project)})
    return {'ok':True,'items':rows,'errors':errors,'synced':sync}

def record_deleted(account, video_id):
    path = registry().with_name('library_removed.json')
    with LOCK:
        data = _read_json(path)
        data.setdefault(account or 'default', [])
        if video_id not in data[account or 'default']:
            data[account or 'default'].append(video_id)
        _write_json_atomic(path,data)
    # Only reorganize an already-created library; sources stay untouched.
    if registry().exists():
        apply(preview())

def apply(report):
    root = Path(paths.PROJECTS_DIR).resolve()
    with LOCK:
        old = _read_json(registry())
        journal = []
        def checkpoint():
            _write_json_atomic(registry(),{'items':old.get('items',{}), 'undo':journal,
                                           'previous':old.get('items',{}), 'in_progress':True})
        for item in report['items']:
            source, dest = Path(item['source']).resolve(), Path(item['destination']).resolve()
            if root not in source.parents or root not in dest.parents:
                raise ValueError('Chemin hors des projets')
            existing = Path(item['existing']) if item.get('existing') else None
            if existing and existing.resolve()!=dest and existing.exists():
                if root not in existing.resolve().parents or dest.exists():
                    raise ValueError('Conflit de rangement')
                dest.parent.mkdir(parents=True, exist_ok=True)
                existing.rename(dest)
                journal.append({'move':[str(existing),str(dest)]})
                checkpoint()
            if not dest.exists():
                dest.mkdir(parents=True)
                journal.append({'created':str(dest)})
                checkpoint()
            name = safe_name(item['title'])+'.mp4'
            target = dest/name
            if not target.exists():
                os.link(source,target)
                journal.append({'link':str(target)})
                checkpoint()
            thumb = Path(item['thumbnail']) if item.get('thumbnail') else None
            if thumb and thumb.is_file() and not (dest/'Miniature.png').exists():
                os.link(thumb,dest/'Miniature.png')
                journal.append({'link':str(dest/'Miniature.png')})
                checkpoint()
            match = re.search(r'short_(\d+)',source.stem)
            subtitle = Path(item['project'])/'audio'/f'short_{int(match.group(1)):02d}.srt' if match else source.with_suffix('.srt')
            if subtitle.is_file() and not (dest/'Sous-titres.srt').exists():
                os.link(subtitle,dest/'Sous-titres.srt')
                journal.append({'link':str(dest/'Sous-titres.srt')})
                checkpoint()
            item['library_video'] = str(target)
        _write_json_atomic(registry(),{'items':{i['key']:i for i in report['items']}, 'undo':journal,'previous':old.get('items',{}), 'updated_at':datetime.now().isoformat()})
    return {'ok':True,'count':len(report['items'])}

def undo():
    root = Path(paths.PROJECTS_DIR).resolve()
    with LOCK:
        data = _read_json(registry())
        for action in reversed(data.get('undo',[])):
            target = Path(action.get('link') or action.get('created') or action['move'][1]).resolve()
            if root not in target.parents:
                raise ValueError('Chemin invalide')
            if 'link' in action and target.is_file():
                target.unlink()
            elif 'created' in action and target.is_dir():
                target.rmdir()
            elif 'move' in action:
                original = Path(action['move'][0]).resolve()
                if root not in original.parents or original.exists():
                    raise ValueError('Annulation impossible : conflit de dossier')
                target.rename(original)
        _write_json_atomic(registry(),{'items':data.get('previous',{})})
    return {'ok':True}
