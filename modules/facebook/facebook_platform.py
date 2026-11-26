"""OAuth Facebook Pages et upload explicite de vidéos locales.

Les tokens restent dans DATA_DIR, hors du dépôt et hors des projets vidéo.
"""
from __future__ import annotations

import json, secrets, time, re
from pathlib import Path
from urllib.parse import urlencode
import requests

from core.paths import DATA_DIR, lire_config
from modules.automation.job_state import atomic_write_json

ROOT = DATA_DIR / "data" / "facebook_oauth"
ACCOUNTS = ROOT / "accounts.json"
GRAPH = "https://graph.facebook.com/v22.0"

def _slug(v): return re.sub(r"[^a-z0-9]+", "_", str(v).lower()).strip("_")[:48] or "facebook"
def _read(p, default):
    try: return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError): return default
def _load():
    d = _read(ACCOUNTS, {"accounts": {}})
    return d if isinstance(d.get("accounts"), dict) else {"accounts": {}}
def _save(d): ROOT.mkdir(parents=True, exist_ok=True); atomic_write_json(ACCOUNTS, d)
def _cfg():
    c=lire_config()
    return {"app_id":str(c.get("facebook_app_id") or "").strip(), "app_secret":str(c.get("facebook_app_secret") or "").strip(), "redirect_uri":str(c.get("facebook_redirect_uri") or "").strip()}
def _pending(account_id): return ROOT / "pending" / f"{_slug(account_id)}.json"
def _token(account_id): return ROOT / "tokens" / f"{_slug(account_id)}.json"
def create_account(name):
    d=_load(); base=_slug(name); aid=base; n=2
    while aid in d["accounts"]: aid=f"{base}_{n}"; n+=1
    d["accounts"][aid]={"id":aid,"name":str(name).strip()[:100],"created_at":time.time()}; _save(d); return d["accounts"][aid]
def list_accounts():
    return [{**a,"status":status(a["id"])} for a in sorted(_load()["accounts"].values(),key=lambda x:x["name"].lower())]
def status(account_id):
    c=_cfg(); a=_load()["accounts"].get(account_id); t=_read(_token(account_id),{})
    if not c["app_id"] or not c["app_secret"]: return {"configured":False,"message":"App ID et App Secret Meta requis dans Configuration."}
    if not a or not t: return {"configured":False,"message":"Compte Facebook non connecté."}
    page=a.get("page") or {}
    return {"configured":True,"connected":True,"page_name":page.get("name",""),"page_id":page.get("id",""),"message":f"Connecté — Page : {page.get('name') or 'à choisir'}"}
def authorization_url(account_id):
    c=_cfg()
    if not c["app_id"] or not c["app_secret"]: raise ValueError("Configure l’App ID et l’App Secret Meta d’abord.")
    if not c["redirect_uri"].startswith("https://"):
        raise ValueError("Facebook Login for Business exige une URI HTTPS. Active l’accès privé Tailscale puis utilise son URL HTTPS.")
    if account_id not in _load()["accounts"]: raise ValueError("Compte Facebook inconnu.")
    state=secrets.token_urlsafe(32); p=_pending(account_id); p.parent.mkdir(parents=True,exist_ok=True); atomic_write_json(p,{"state":state,"created_at":time.time()})
    q={"client_id":c["app_id"],"redirect_uri":c["redirect_uri"],"state":state,"response_type":"code","scope":"pages_show_list,pages_read_engagement,pages_manage_posts,publish_video"}
    return "https://www.facebook.com/v22.0/dialog/oauth?"+urlencode(q)
def complete_authorization(account_id, code, state):
    pending=_read(_pending(account_id),{})
    if not pending or not secrets.compare_digest(str(pending.get("state") or ""),str(state or "")): raise ValueError("Connexion Facebook expirée : recommence.")
    c=_cfg(); r=requests.get(f"{GRAPH}/oauth/access_token",params={"client_id":c["app_id"],"client_secret":c["app_secret"],"redirect_uri":c["redirect_uri"],"code":code},timeout=30); data=r.json()
    if r.status_code>=300 or not data.get("access_token"): raise ValueError(data.get("error",{}).get("message") or "Connexion Facebook refusée.")
    p=_token(account_id); p.parent.mkdir(parents=True,exist_ok=True); atomic_write_json(p,data)
    try:_pending(account_id).unlink()
    except OSError:pass
    return pages(account_id)
def pages(account_id):
    t=_read(_token(account_id),{}).get("access_token")
    if not t: raise ValueError("Reconnecte le compte Facebook.")
    r=requests.get(f"{GRAPH}/me/accounts",params={"access_token":t,"fields":"id,name,access_token,tasks"},timeout=30); d=r.json()
    if r.status_code>=300: raise ValueError(d.get("error",{}).get("message") or "Lecture des Pages refusée.")
    return [{"id":x.get("id"),"name":x.get("name"),"access_token":x.get("access_token"),"tasks":x.get("tasks",[])} for x in d.get("data",[])]
def select_page(account_id,page_id):
    options=pages(account_id); chosen=next((p for p in options if str(p["id"])==str(page_id)),None)
    if not chosen: raise ValueError("Page Facebook introuvable pour ce compte.")
    d=_load(); d["accounts"][account_id]["page"]={"id":chosen["id"],"name":chosen["name"],"access_token":chosen["access_token"]}; _save(d); return d["accounts"][account_id]["page"]
def publish_video(account_id, video, title, description="", expected_page_id=None, *, as_draft=False):
    a=_load()["accounts"].get(account_id) or {}; page=a.get("page") or {}; token=page.get("access_token")
    if not page.get("id") or not token: raise ValueError("Choisis d’abord une Page Facebook pour ce compte.")
    if expected_page_id is not None and str(page['id']) != str(expected_page_id):
        raise ValueError('La Page Facebook associée a changé depuis la programmation. Sélectionne à nouveau la Page prévue.')
    payload={"title":title[:255],"description":description[:5000],"access_token":token}
    if as_draft:
        # Facebook Page video uploads are published by default. Explicitly
        # mark Edition's review uploads as unpublished drafts.
        payload.update({"published":"false","unpublished_content_type":"DRAFT"})
    with open(video,"rb") as fh:
        r=requests.post(f"{GRAPH}/{page['id']}/videos",data=payload,files={"source":(Path(video).name,fh,"video/mp4")},timeout=900)
    data=r.json() if "json" in r.headers.get("content-type","") else {}
    if r.status_code>=300: raise ValueError(data.get("error",{}).get("message") or "Upload Facebook refusé.")
    return {"video_id":data.get("id"),"published":not as_draft,
            "status":"brouillon" if as_draft else "publie",
            "message":"Vidéo envoyée comme brouillon à la Page Facebook." if as_draft else "Vidéo envoyée à la Page Facebook."}
