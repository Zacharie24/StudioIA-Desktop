"""Channel-scoped action memory. A mention is evidence to review, not proof of fulfilment."""
import hashlib
import json
import re
import threading
import unicodedata
from datetime import datetime, timezone

_lock = threading.RLock()

def normalized(value):
    return ' '.join(re.findall(r'\w+', ''.join(c for c in unicodedata.normalize('NFD', str(value).lower()) if unicodedata.category(c) != 'Mn')))

def _path(root, channel):
    if not re.fullmatch(r'UC[\w-]{20,30}', channel):
        raise ValueError('Identifiant de chaîne invalide')
    return root / ('actions_' + channel + '.json')

def _read(path):
    if not path.exists(): return {}
    return json.loads(path.read_text(encoding='utf-8'))

def _save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)

def set_state(root, channel, action_id, state):
    if state not in {'a_faire', 'fait', 'teste', 'ecarte'}: raise ValueError('État invalide')
    with _lock:
        path = _path(root, channel); data = _read(path)
        if action_id not in data: raise ValueError('Action inconnue pour cette chaîne')
        if state == 'a_faire':
            data[action_id]['mentions_ignorees'] = data[action_id].get('preuve', [])
        data[action_id]['etat'] = state
        data[action_id]['updated_at'] = datetime.now(timezone.utc).isoformat()
        _save(path, data)

def reconcile(root, channel, audit):
    with _lock:
        path = _path(root, channel); memory = _read(path)
        comments = audit.get('commentaires') or {}
        # Statistics stay intact; only the actionable recommendations change.
        recos = [r for r in audit.get('recommandations', []) if r.get('titre') not in {
            'Cite les prieurs des commentaires', 'Reponds aux besoins ecrits dans les commentaires'}]
        for request in comments.get('demandes_priere', []):
            identity = request.get('comment_id') or '|'.join(str(request.get(k,'')) for k in ('video_id','auteur','date','demande_exacte'))
            recos.append({'priorite':'moyenne', 'titre':'Demande de prière à traiter : '+request.get('auteur',''),
                          'detail':request.get('demande_exacte',''), '_key':'prayer:'+identity, 'request':request})
        videos = {v['id']:v for v in (audit.get('videos', []) + audit.get('top_historique', [])) if v.get('id')}
        for field, items in [('recommandations',recos), ('idees_a_tester',audit.get('idees_a_tester', []))]:
            pending=[]
            for item in items:
                key = item.get('_key') or field+':'+(str(item['source_video_id']) if item.get('source_video_id') else normalized(item.get('titre') or item.get('idee')))
                action_id = hashlib.sha256(key.encode()).hexdigest()[:24]
                record = memory.setdefault(action_id, {'etat':'a_faire','first_seen':datetime.now(timezone.utc).isoformat()})
                record.update({'titre':item.get('titre') or item.get('idee'), 'detail':item.get('detail',''), 'kind':field})
                source = videos.get(item.get('source_video_id'))
                if source:
                    views = int(source.get('vues') or 0)
                    baseline = record.setdefault('source_baseline_views', views)
                    record['source_video_id'] = source['id']
                    record['source_current_views'] = views
                    if record['etat'] in {'fait','teste'}:
                        record['detail'] = (f"La vidéo source est passée de {baseline} à {views} vues. "
                            "Cela ne prouve pas le résultat de ton essai. Pour reprendre ce thème, choisir un autre besoin, contexte ou passage biblique ; ne pas reproduire le même script.")
                req = item.get('request')
                if req and record['etat']=='a_faire':
                    author = normalized(req.get('auteur',''))
                    # Only full, distinctive names/handles; never infer from 'Jean'.
                    distinctive = len(author)>=9 and (len(author.split())>=2 or any(c.isdigit() for c in author))
                    matches = [v for v in videos.values() if v['id'] not in record.get('mentions_ignorees', []) and distinctive and author in normalized(v.get('titre','')+' '+v.get('description','')) and str(v.get('date_publication') or v.get('published_at') or '')[:10] >= str(req.get('date') or '9999')[:10]]
                    if matches:
                        record['etat']='a_confirmer'
                        record['preuve']=[v['id'] for v in matches]
                item['action_id']=action_id
                if record['etat']=='a_faire': pending.append(item)
            audit[field]=pending
        audit['memoire_actions']={'channel_id':channel,'actions':[dict(r,action_id=k) for k,r in memory.items() if r['etat']!='a_faire'],
            'resume':'Les tâches traitées restent dans le suivi, pas dans les nouvelles recommandations. Une mention détectée demande confirmation ; une idée testée ne prouve pas une réussite.'}
        _save(path,memory)
        return audit
