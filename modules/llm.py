"""
Module central LLM — Unifie les appels Ollama (local) et OmniRoute (cloud).

Tous les modules StudioIA passent par ce module pour leurs appels IA.
- Ollama (défaut) : API native localhost:11434 (inchangé)
- OmniRoute : API compatible OpenAI localhost:20128 (cloud, auto-switch providers)

Config (config.json) :
  "fournisseur_llm": "ollama" | "omniroute" | "openai"
  "fournisseur_llm_modele": "auto/fast" | "mistral" | "gpt-5.4" | ...
"""

import json
import logging
import os
import sys
import time
import subprocess
from pathlib import Path

import requests

logger = logging.getLogger("studioia.llm")

# ── URLs ──────────────────────────────────────────────────────────────────────
OLLAMA_URL = "http://localhost:11434"
RUNPOD_OLLAMA_URL = "http://69.30.85.241:11434" # IP du Pod actif
OMNIROUTE_URL = "http://localhost:20128/v1"
OPENAI_URL = "https://api.openai.com/v1"
HUGGINGFACE_URL = "https://api-inference.huggingface.co"


def _diagnostiquer_et_recuperer_ollama(modele: str) -> dict:
    """Diagnostique Ollama et tente uniquement des réparations locales sûres.

    - serveur arrêté/injoignable : démarre ``ollama serve``;
    - serveur actif + modèle chargé mais figé : décharge le modèle afin que la
      tentative suivante le recharge proprement;
    - modèle absent : le signale, sans lancer silencieusement un gros download.
    """
    diagnostic = {"server_active": False, "model_present": False,
                  "action": "none", "ok": False, "message": ""}
    try:
        from core import ollama
        from core import services

        diagnostic["server_active"] = ollama.test_connexion(timeout=5)
        if not diagnostic["server_active"]:
            ok, message = services.demarrer_serveur()
            diagnostic.update(action="start_server", ok=ok, message=message,
                              server_active=ollama.test_connexion(timeout=5))
            if not diagnostic["server_active"]:
                return diagnostic

        diagnostic["model_present"] = ollama.modele_present(modele, timeout=5)
        if not diagnostic["model_present"]:
            diagnostic.update(
                action="model_missing", ok=False,
                message=f"Le serveur Ollama répond, mais le modèle '{modele}' est absent.",
            )
            return diagnostic

        # Le serveur répond mais la génération s'est figée : décharger le
        # modèle libère son worker et sa RAM. La prochaine requête le recharge.
        exe = services.detecter_executable()
        if exe:
            completed = subprocess.run(
                [exe, "stop", modele], capture_output=True, text=True,
                timeout=20, creationflags=getattr(services, "CREATE_NO_WINDOW", 0),
            )
            diagnostic.update(
                action="reload_model", ok=completed.returncode == 0,
                message=("Modèle Ollama déchargé; rechargement à la prochaine tentative."
                         if completed.returncode == 0 else
                         f"Le modèle n'a pas pu être déchargé (code {completed.returncode})."),
            )
        else:
            diagnostic.update(action="none", ok=True,
                              message="Serveur et modèle disponibles; nouvelle tentative simple.")
    except Exception as exc:
        diagnostic["message"] = f"Diagnostic Ollama impossible: {type(exc).__name__}: {exc}"
    return diagnostic


# ── Configuration ─────────────────────────────────────────────────────────────

def _lire_config() -> dict:
    """Lit config.json en priorisant STUDIOIA_DATA_DIR, puis racine Next, puis racine."""
    # 1. Via core.paths (Desktop installé ou dev avec STUDIOIA_DATA_DIR)
    try:
        if "core" in sys.modules:
            from core.paths import lire_config
            return lire_config()
        # Import direct si core.paths pas encore chargé
        project_root = Path(__file__).resolve().parent.parent
        sys.path.insert(0, str(project_root))
        from core.paths import lire_config
        return lire_config()
    except Exception:
        pass
    # 2. Fallback : racine du projet (Next ou Desktop)
    for candidate in [
        os.environ.get("STUDIOIA_DATA_DIR", ""),
        str(Path(__file__).resolve().parent.parent),
    ]:
        try:
            p = Path(candidate) / "config.json"
            if p.exists():
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            continue
    return {}


def _config_llm() -> tuple:
    """Retourne (fournisseur, modele) lus dans config.json."""
    cfg = _lire_config()
    fournisseur = cfg.get("fournisseur_llm", "ollama").strip().lower()
    # Le sélecteur global « en ligne » servait historiquement uniquement à
    # basculer l'ancien réglage Ollama vers OpenAI. Il ne doit jamais écraser
    # un choix explicite Hugging Face : sinon un profil HF valide envoie ses
    # scripts à OpenAI et peut produire un 404 / des coûts inattendus.
    if (str(cfg.get("mode", "local")).strip().lower() == "online"
            and fournisseur in {"", "ollama"}):
        fournisseur = "openai"
    modele = cfg.get("fournisseur_llm_modele", "").strip()
    # Support Hugging Face
    if fournisseur == "huggingface":
        modele = cfg.get("huggingface", {}).get("model", "Qwen/Qwen3-8B")
    elif not modele:
        modele = "auto/fast" if fournisseur == "omniroute" else ("gpt-5.4" if fournisseur == "openai" else "mistral")
    return fournisseur, modele


# ── Appel prompt → texte (anciennement /api/generate) ────────────────────────

def appeler_llm(prompt: str, modele: str = None, temperature: float = 0.8,
                max_tokens: int = 512, timeout: int = 720,
                options: dict = None, on_progress=None) -> str:
    """
    Appel LLM unifié (prompt → texte brut).

    - Ollama : POST /api/generate (natif), options = repeat_penalty, repeat_last_n...
    - OmniRoute : POST /v1/chat/completions (OpenAI), même résultat.

    Retourne le texte généré. En cas d'échec OmniRoute → repli automatique Ollama.

    Le flux Ollama est lu progressivement : les appelants peuvent afficher une
    activité réelle. La limite de sortie est toujours transmise à Ollama, ce qui
    évite un chapitre qui génère indéfiniment sur CPU.
    """
    fournisseur, modele_defaut = _config_llm()
    if modele is None:
        modele = modele_defaut

    if fournisseur == "omniroute":
        return _appeler_omniroute_generate(prompt, modele, temperature,
                                           max_tokens, timeout)
    if fournisseur == "openai":
        return _appeler_openai_generate(prompt, modele, temperature, max_tokens, timeout)
    if fournisseur == "huggingface":
        return _appeler_huggingface_generate(prompt, modele, temperature, max_tokens, timeout)
    return _appeler_ollama_generate(prompt, modele, temperature, max_tokens, options, timeout, on_progress)


def _appeler_huggingface_generate(prompt: str, modele: str, temperature: float,
                                   max_tokens: int, timeout: int) -> str:
    """Appel Hugging Face Inference API."""
    from modules.hf_direct import get_hf_api, HuggingFaceError
    
    api = get_hf_api()
    if not api.api_key:
        raise RuntimeError("Clé API Hugging Face manquante. Aucune génération locale n'a été lancée.")
    
    # Utiliser le module hf_direct pour la génération
    try:
        return api.generate_text(prompt, model=modele, max_tokens=max_tokens,
                                 temperature=temperature, timeout=timeout)
    except HuggingFaceError as e:
        if api.fallback_to_ollama:
            logger.warning("Hugging Face échoue, repli local explicitement autorisé : %s", e)
            return _appeler_ollama_generate(prompt, modele, temperature, max_tokens, None, timeout, None)
        message = str(e)
        # Some Hugging Face recovery errors already explain why the local
        # fallback was not used. Avoid repeating that sentence in the UI.
        if "aucun repli ollama n'a été lancé" not in message.casefold():
            message = f"{message}. Aucun repli Ollama n'a été lancé."
        raise RuntimeError(f"Génération cloud Hugging Face échouée : {message}") from e


def _appeler_ollama_generate(prompt: str, modele: str, temperature: float,
                              max_tokens: int, options: dict, timeout: int,
                              on_progress=None) -> str:
    """Appel natif Ollama en flux, avec limite de sortie effective."""
    opts = {"temperature": temperature}
    if options:
        opts.update(options)
    else:
        opts["repeat_penalty"] = 1.3
        opts["repeat_last_n"] = 128
    # BUG historique : max_tokens était accepté par cette fonction mais jamais
    # envoyé au serveur. Ollama utilisait alors sa valeur par défaut, parfois
    # beaucoup trop longue pour un chapitre sur CPU.
    opts.setdefault("num_predict", max(1, int(max_tokens or 512)))
    payload = {"model": modele, "prompt": prompt, "stream": True, "options": opts}
    cfg = _lire_config()
    # CPU prefill produces no stream chunks. Large editorial prompts can need
    # several minutes before the first token; don't repeatedly cancel that work.
    prefill_budget = min(600, 90 + len(prompt) // 30)
    inactivity_timeout = max(30, min(int(timeout), max(int(cfg.get("ollama_inactivity_timeout", 180)), prefill_budget)))
    max_retries = max(0, min(3, int(cfg.get("ollama_max_retries", 2))))
    last_error = None
    for attempt in range(max_retries + 1):
        parts = []
        chunks = 0
        try:
            # Le délai de lecture mesure l'absence d'activité entre deux
            # fragments. Il évite qu'un serveur vivant mais figé bloque le job
            # pendant 12 à 20 minutes sans aucun signe de progression.
            with requests.post(f"{OLLAMA_URL}/api/generate", json=payload, stream=True,
                               timeout=(10, inactivity_timeout)) as response:
                response.raise_for_status()
                invalid_lines = 0
                for raw_line in response.iter_lines(decode_unicode=True):
                    if not raw_line:
                        continue
                    line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else raw_line
                    if line.startswith("data:"):
                        line = line[5:].strip()
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        invalid_lines += 1
                        if invalid_lines <= 3:
                            logger.warning("Ligne non JSON ignorée dans le flux Ollama: %r", line[:160])
                        continue
                    fragment = data.get("response", "")
                    if fragment:
                        parts.append(fragment)
                        chunks += 1
                        if on_progress and (chunks == 1 or chunks % 12 == 0):
                            try:
                                on_progress({"chunks": chunks, "characters": sum(len(p) for p in parts),
                                             "model": modele, "attempt": attempt + 1})
                            except Exception:
                                pass
                    if data.get("done"):
                        break
            result = "".join(parts)
            if result:
                return result
            # Un flux terminé sans fragment est une panne récupérable du
            # worker Ollama (modèle bloqué, déchargé ou réponse interrompue),
            # pas une réponse métier vide. Le traiter comme une absence
            # d'activité permet au diagnostic automatique de décharger puis
            # recharger le modèle avant la tentative suivante.
            raise requests.exceptions.ReadTimeout(
                "Ollama a répondu sans texte exploitable (flux JSON invalide ou vide)."
            )
        except (requests.exceptions.ReadTimeout, requests.exceptions.ConnectionError) as exc:
            last_error = exc
            logger.warning("Ollama sans activité/connexion (tentative %s/%s): %s",
                           attempt + 1, max_retries + 1, exc)
            if attempt < max_retries:
                recovery = _diagnostiquer_et_recuperer_ollama(modele)
                logger.warning("Récupération Ollama: %s", recovery.get("message"))
                if on_progress:
                    try:
                        on_progress({"model": modele, "attempt": attempt + 1,
                                     "recovery": recovery})
                    except Exception:
                        pass
                if recovery.get("action") == "model_missing":
                    raise RuntimeError(recovery["message"]) from exc
                time.sleep(min(2 ** attempt, 4))
                continue
            break
    raise RuntimeError(
        f"Ollama indisponible après {max_retries + 1} tentative(s); "
        f"aucune activité pendant {inactivity_timeout}s. Le diagnostic et la "
        f"récupération automatiques ont échoué: {last_error}"
    ) from last_error


def _appeler_omniroute_generate(prompt: str, modele: str, temperature: float,
                                 max_tokens: int, timeout: int) -> str:
    """OmniRoute : traduction OpenAI /v1/chat/completions → texte."""
    payload = {
        "model": modele,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    try:
        r = requests.post(f"{OMNIROUTE_URL}/chat/completions", json=payload,
                          timeout=timeout)
        r.raise_for_status()
        data = r.json()
        content = data["choices"][0]["message"]["content"]
        return content.strip()
    except Exception as e:
        logger.warning("OmniRoute (generate) indisponible (%s), repli sur Ollama", e)
        return _appeler_ollama_generate(prompt, modele, temperature, max_tokens, None, timeout)

def _openai_key():
    cfg = _lire_config()
    return os.environ.get("OPENAI_API_KEY") or cfg.get("openai_api_key") or ""

def _appeler_openai_generate(prompt: str, modele: str, temperature: float, max_tokens: int, timeout: int) -> str:
    """OpenAI Responses API pour le mode en ligne (clé jamais envoyée au navigateur)."""
    key = _openai_key()
    if not key:
        raise RuntimeError("OPENAI_API_KEY manquante : configure-la dans l'environnement ou la configuration serveur")
    payload = {"model": modele, "input": prompt, "max_output_tokens": max_tokens}
    if temperature is not None:
        payload["temperature"] = temperature
    r = requests.post(f"{OPENAI_URL}/responses", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, json=payload, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    text = data.get("output_text", "")
    if not text:
        for item in data.get("output", []):
            for part in item.get("content", []) if isinstance(item, dict) else []:
                if part.get("type") in ("output_text", "text"):
                    text += part.get("text", "")
    if not text.strip():
        raise RuntimeError("OpenAI a répondu sans texte exploitable")
    return text.strip()


# ── Appel chat messages → texte (anciennement /api/chat) ─────────────────────

def appeler_chat_llm(messages: list, modele: str = None, temperature: float = 0.8,
                     max_tokens: int = 2048, timeout: int = 1200,
                     format_json: bool = False) -> str:
    """
    Appel LLM unifié en mode chat (liste de messages → texte).

    - Ollama : POST /api/chat (natif), format:"json" si format_json.
    - OmniRoute : POST /v1/chat/completions (OpenAI), response_format si format_json.

    Retourne le texte de la réponse. Repli automatique Ollama si OmniRoute échoue.

    Timeout par défaut 1200 s (même raison que appeler_llm : générations locales
    lentes sur petit PC).
    """
    fournisseur, modele_defaut = _config_llm()
    if modele is None:
        modele = modele_defaut

    if fournisseur == "omniroute":
        return _appeler_omniroute_chat(messages, modele, temperature,
                                        max_tokens, timeout, format_json)
    if fournisseur == "openai":
        return _appeler_openai_chat(messages, modele, temperature, max_tokens, timeout, format_json)
    return _appeler_ollama_chat(messages, modele, temperature,
                                max_tokens, timeout, format_json)


def _appeler_ollama_chat(messages: list, modele: str, temperature: float,
                          max_tokens: int, timeout: int, format_json: bool) -> str:
    """Appel natif Ollama /api/chat."""
    payload = {
        "model": modele,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature},
    }
    if max_tokens:
        payload["options"]["num_predict"] = max_tokens
    if format_json:
        payload["format"] = "json"
    r = requests.post(f"{OLLAMA_URL}/api/chat", json=payload, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    return data["message"]["content"].strip()


def _appeler_omniroute_chat(messages: list, modele: str, temperature: float,
                             max_tokens: int, timeout: int, format_json: bool) -> str:
    """OmniRoute : traduction OpenAI /v1/chat/completions."""
    payload = {
        "model": modele,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if format_json:
        payload["response_format"] = {"type": "json_object"}
    try:
        r = requests.post(f"{OMNIROUTE_URL}/chat/completions", json=payload,
                          timeout=timeout)
        r.raise_for_status()
        data = r.json()
        content = data["choices"][0]["message"]["content"]
        return content.strip()
    except Exception as e:
        logger.warning("OmniRoute (chat) indisponible (%s), repli sur Ollama", e)
        return _appeler_ollama_chat(messages, modele, temperature,
                                    max_tokens, timeout, format_json)

def _appeler_openai_chat(messages: list, modele: str, temperature: float, max_tokens: int, timeout: int, format_json: bool) -> str:
    key = _openai_key()
    if not key:
        raise RuntimeError("OPENAI_API_KEY manquante")
    payload = {"model": modele, "input": messages, "max_output_tokens": max_tokens}
    if temperature is not None: payload["temperature"] = temperature
    if format_json: payload["text"] = {"format": {"type": "json_object"}}
    r = requests.post(f"{OPENAI_URL}/responses", headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, json=payload, timeout=timeout)
    r.raise_for_status(); data = r.json()
    text = data.get("output_text", "")
    if not text:
        for item in data.get("output", []):
            for part in item.get("content", []) if isinstance(item, dict) else []:
                text += part.get("text", "") if part.get("type") in ("output_text", "text") else ""
    if not text.strip(): raise RuntimeError("OpenAI a répondu sans texte exploitable")
    return text.strip()
