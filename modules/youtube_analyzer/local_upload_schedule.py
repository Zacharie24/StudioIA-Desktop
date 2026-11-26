"""Persistent local upload calendar. A task always retains its chosen account."""
import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core import paths
from .upload_discovery import _read_json, _video_files, _metadata_for
from .youtube_upload import initialiser_lot_upload, executer_lot_upload, _write_json_atomic

LOCK = threading.RLock()
STOP = threading.Event()
WORKER = None

def store():
    return Path(paths.DATA_DIR) / 'data' / 'local_upload_calendar'

def tasks():
    return [dict(_read_json(p), task_id=p.stem) for p in sorted(store().glob('*.json'))]

def calendar(start, times, count):
    day = datetime.fromisoformat(start).date()
    slots = sorted(set(datetime.strptime(t.strip(), '%H:%M').time() for t in times))
    if not slots or count < 1:
        raise ValueError('Sélectionne des vidéos et au moins un horaire.')
    now = datetime.now().astimezone()
    if day < now.date():
        raise ValueError('La date de départ est passée.')
    result = []
    while len(result) < count:
        for slot in slots:
            when = datetime.combine(day, slot).astimezone()
            if when > now:
                result.append(when.isoformat())
            if len(result) == count:
                break
        day += timedelta(days=1)
    return result

def prepare(selection, start, times, account_id, save=False, platform='youtube', visibility='private', page_id=''):
    if platform not in ('youtube', 'facebook', 'tiktok'):
        raise ValueError('Plateforme invalide.')
    if visibility not in ('private', 'public', 'unlisted', 'SELF_ONLY') or (platform == 'facebook' and visibility != 'public'):
        raise ValueError('Facebook Pages : publication publique uniquement dans ce mode.')
    if platform == 'tiktok' and visibility != 'SELF_ONLY':
        raise ValueError('TikTok : envoi uniquement comme brouillon avec les droits actuels.')
    if platform == 'facebook' and not page_id:
        raise ValueError('Sélectionne une Page Facebook connectée.')
    if not account_id or not selection or len(selection) > 500:
        raise ValueError('Compte et sélection de 1 à 500 vidéos requis.')
    root = Path(paths.PROJECTS_DIR).resolve()
    entries = []
    seen = set()
    for item in selection:
        project = (root / item['project']).resolve()
        video = (project / item['video']).resolve()
        if root not in project.parents or project not in video.parents or video not in [p.resolve() for p in _video_files(project)]:
            raise ValueError('Vidéo finale introuvable dans les projets.')
        if str(video) in seen:
            continue
        seen.add(str(video))
        for queue_path in project.glob('*upload*.json'):
            queue = _read_json(queue_path)
            if platform == 'youtube' and queue.get('account_id') == account_id and any(
                str(v.get('video')) == str(video) and v.get('status') in ('completed', 'running')
                for v in queue.get('videos', [])
            ):
                raise ValueError(f'Vidéo déjà envoyée ou en cours : {video.name}')
        project_data = _read_json(project / 'project.json')
        from modules.video.exact_duration import project_timing_error
        if project_timing_error(project_data):
            raise ValueError(project_timing_error(project_data))
        meta = _metadata_for(project, video, project_data, _read_json(project / 'plan.json'))
        identity = account_id + str(video) if platform == 'youtube' else platform + ':' + account_id + ':' + page_id + ':' + str(video)
        task_id = hashlib.sha256(identity.encode()).hexdigest()
        previous = _read_json(store() / (task_id + '.json'))
        if previous:
            raise ValueError(f"Déjà programmé : {meta['title']}. Annule d'abord la tâche si nécessaire.")
        entries.append(dict(video=str(video), **meta, task_id=task_id))
    dates = calendar(start, times, len(entries))
    for entry, date in zip(entries, dates):
        scheduled = datetime.fromisoformat(date)
        # YouTube's scheduled-publication upload must be sent while the video
        # is still private, with publishAt in UTC. Start transfer one hour
        # before the chosen local publication slot.
        publish_at = scheduled.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
        entry['publish_at'] = publish_at if platform == 'youtube' else None
        entry['due_at'] = (scheduled - timedelta(hours=1)).isoformat() if platform == 'youtube' else date
        entry['account_id'] = account_id
        entry['platform'] = platform
        entry['visibility'] = visibility
        entry['page_id'] = page_id
        if platform == 'youtube':
            project = Path(entry['video']).parents[2]
            project_data = _read_json(project / 'project.json')
            short_index = None
            import re
            match = re.search(r'short_(\d+)', Path(entry['video']).stem, re.I)
            if match:
                short_index = int(match.group(1))
            people = project_data.get('personnes_ciblees') or []
            handle = str(people[short_index - 1] or '').strip() if short_index and short_index <= len(people) else ''
            entry['personne_ciblee'] = handle
            language = str(project_data.get('langue') or 'fr').lower()
            entry['reply_language'] = 'ht' if language.startswith('ht') else 'en' if language.startswith('en') else 'fr'
    if save:
        with LOCK:
            if any((store() / (e['task_id'] + '.json')).exists() for e in entries):
                raise ValueError('Une vidéo vient déjà d’être programmée. Actualise la liste.')
            for entry in entries:
                path = store() / (entry['task_id'] + '.json')
                state = initialiser_lot_upload([entry], path, account_id=account_id)
                state.update(due_at=entry['due_at'], publish_at=entry.get('publish_at'), status='scheduled', title=entry['title'],
                             platform=platform, visibility=visibility, page_id=page_id)
                state['videos'][0]['publish_at'] = entry.get('publish_at')
                state['videos'][0]['personne_ciblee'] = entry.get('personne_ciblee', '')
                state['videos'][0]['reply_language'] = entry.get('reply_language', 'fr')
                _write_json_atomic(path, state)
    return entries

def tick():
    for task in tasks():
        if STOP.is_set():
            return
        with LOCK:
            path = store() / (task['task_id'] + '.json')
            state = _read_json(path)
            # Recovery path for a completed upload whose reply queue write was
            # interrupted. enqueue_reply is idempotent for this target/handle.
            if state.get('platform', 'youtube') == 'youtube':
                item = (state.get('videos') or [{}])[0]
                handle = str(item.get('personne_ciblee') or '').strip()
                if item.get('status') == 'completed' and item.get('video_id') and handle and not item.get('reply_job_id'):
                    try:
                        from .comment_reply_scheduler import enqueue_reply
                        reply = enqueue_reply(
                            account_id=state.get('account_id', 'default'),
                            target_video_id=str(item['video_id']), target_title=str(item.get('title') or ''),
                            not_before=str(item.get('publish_at') or state.get('publish_at') or ''),
                            person_handle=handle, language=item.get('reply_language', 'fr'),
                            source='local_upload_calendar',
                        )
                        item['reply_job_id'] = reply.get('job_id', '')
                        item['reply_status'] = reply.get('status', 'error') if reply.get('ok') else 'error'
                        item['reply_error'] = reply.get('error', '')
                        state['videos'][0] = item
                        _write_json_atomic(path, state)
                    except Exception as exc:
                        item['reply_error'] = str(exc)[:300]
                        state['videos'][0] = item
                        _write_json_atomic(path, state)
            if state.get('status') not in ('scheduled', 'waiting_auth'):
                continue
            if datetime.fromisoformat(state['due_at']) > datetime.now().astimezone():
                continue
            retry = state.get('retry_after')
            if retry and datetime.fromisoformat(retry) > datetime.now().astimezone():
                continue
            state['status'] = 'dispatching'
            _write_json_atomic(path, state)
        try:
            if state.get('platform', 'youtube') == 'facebook':
                from modules.facebook.facebook_platform import publish_video
                item = state['videos'][0]
                result = publish_video(state['account_id'], item['video'], item['title'],
                                       item.get('description', ''), expected_page_id=state['page_id'])
                if not result.get('video_id'):
                    raise ValueError('Facebook n’a pas confirmé l’identifiant de la vidéo. Vérifie la Page avant de relancer.')
                item.update(status='completed', video_id=result['video_id'])
                state.update(status='completed', result=result)
                _write_json_atomic(path, state)
            elif state.get('platform') == 'tiktok':
                from modules.tiktok.tiktok_platform import publish_video
                item = state['videos'][0]
                result = publish_video(state['account_id'], item['video'], item['title'],
                                       privacy_level='SELF_ONLY')
                if not result.get('publish_id'):
                    raise ValueError('TikTok n’a pas confirmé l’identifiant de l’envoi. Vérifie le compte avant de relancer.')
                item.update(status='completed', publish_id=result['publish_id'])
                state.update(status='completed', result=result)
                _write_json_atomic(path, state)
            else:
                executer_lot_upload(path)
                state = _read_json(path)
                item = (state.get('videos') or [{}])[0]
                # An uploadLimitExceeded response is temporary: retry on the
                # next local morning, with a bounded number of daily retries.
                errors = ' '.join(str(v.get('error') or '') for v in state.get('videos', []))
                if state.get('status') == 'recoverable' and 'uploadLimitExceeded' in errors:
                    attempt = int(state.get('limit_retry_count') or 0) + 1
                    if attempt <= 7:
                        next_try = (datetime.now().astimezone() + timedelta(days=1)).replace(
                            hour=8, minute=0, second=0, microsecond=0)
                        state.update(status='scheduled', due_at=next_try.isoformat(),
                                     limit_retry_count=attempt,
                                     retry_note='Limite quotidienne YouTube; reprise automatique demain.')
                        _write_json_atomic(path, state)
        except Exception as exc:
            state = _read_json(path)
            state.update(status='failed', error=str(exc))
            _write_json_atomic(path, state)
        with LOCK:
            state = _read_json(path)
            if state.get('status') == 'waiting_auth':
                state['retry_after'] = (datetime.now().astimezone() + timedelta(minutes=5)).isoformat()
                _write_json_atomic(path, state)

def cancel(task_id):
    with LOCK:
        if len(task_id) != 64 or any(c not in '0123456789abcdef' for c in task_id):
            raise ValueError('Tâche invalide.')
        path = store() / (task_id + '.json')
        state = _read_json(path)
        if state.get('status') not in ('scheduled', 'waiting_auth', 'failed'):
            raise ValueError('Cette tâche ne peut plus être annulée.')
        path.unlink()

def start_worker():
    global WORKER
    if WORKER and WORKER.is_alive():
        return
    STOP.clear()
    # A dispatch marker can be written just before OAuth preflight. If no video
    # request began, safely resume it. Once an item entered upload, require
    # reconciliation to avoid creating a duplicate after a crash.
    for task in tasks():
        item_states = task.get('videos') or []
        safe_to_resume = bool(item_states) and all(
            item.get('status') in ('pending', 'waiting_auth')
            and int(item.get('attempts') or 0) == 0 and not item.get('video_id')
            for item in item_states
        )
        known_interrupted_preflight = (
            task.get('status') == 'failed'
            and 'Transfert interrompu' in str(task.get('error') or '')
            and safe_to_resume
        )
        if task.get('status') in ('running', 'dispatching') or known_interrupted_preflight:
            if safe_to_resume:
                retry_at = datetime.now().astimezone() + timedelta(minutes=5)
                next_status = 'waiting_auth' if any(item.get('status') == 'waiting_auth' for item in item_states) else 'scheduled'
                task.update(status=next_status, due_at=retry_at.isoformat(),
                            retry_after=retry_at.isoformat(),
                            recovery_note='Reprise sûre : aucune vidéo ne semble avoir commencé son envoi.')
                task.pop('error', None)
            else:
                task.update(status='failed', error='Transfert interrompu après le début : vérifier YouTube avant toute reprise.')
            _write_json_atomic(store() / (task['task_id'] + '.json'), task)
    def run():
        while not STOP.is_set():
            try:
                tick()
            except Exception:
                import logging
                logging.exception('Local upload calendar')
            STOP.wait(30)
    WORKER = threading.Thread(target=run, name='local-upload-calendar', daemon=True)
    WORKER.start()
