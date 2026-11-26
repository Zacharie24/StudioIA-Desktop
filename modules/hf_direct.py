"""Accès Hugging Face Inference Providers pour Studio IA.

Les appels de texte passent par le routeur actuel de Hugging Face, plutôt que
par l'ancienne URL ``api-inference.huggingface.co/models/...``. Le routeur
choisit un fournisseur distant : aucune inférence LLM ne doit donc démarrer sur
Ollama sans que la configuration l'autorise explicitement.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

import requests

try:
    from core import paths
except ImportError:  # exécution directe historique
    from pathlib import Path
    import sys
    root = Path(__file__).resolve().parent.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from core import paths


logger = logging.getLogger("studioia.huggingface")
ROUTER_URL = "https://router.huggingface.co/v1"
WHOAMI_URL = "https://huggingface.co/api/whoami-v2"


class HuggingFaceError(RuntimeError):
    """Erreur exploitable et non silencieuse du fournisseur distant."""


def _network_retry_settings() -> tuple[int, tuple[int, ...]]:
    """Politique de patience pour les services distants.

    Une perte de réseau de quelques minutes est normale sur un poste local.
    On préfère donc attendre et reprendre la même requête plutôt que perdre un
    pipeline. Les valeurs restent bornées : une mauvaise clé ou une panne
    prolongée ne laisse jamais un job bloqué sans fin.
    """
    cfg = _hf_config()
    retries = max(1, min(10, int(cfg.get("network_retries") or 7)))
    delays = (5, 10, 20, 30, 45, 60, 90, 120, 120)
    return retries, delays


def _transient_status(status: int) -> bool:
    """Les 401/403/404 ne s'améliorent pas en attendant ; 429/5xx oui."""
    return status == 408 or status == 425 or status == 429 or status >= 500


def _request_with_network_retry(method: str, url: str, *, headers: dict | None = None,
                                 timeout: int = 60, retries: int | None = None,
                                 **kwargs) -> requests.Response:
    """Rejoue proprement une requête HF après une coupure ou une surcharge.

    Ne répète pas les erreurs de configuration et indique dans les logs le
    délai réellement appliqué ; la boucle est synchrone afin que le pipeline
    garde son contexte, ses fichiers et son étape en cours.
    """
    configured_retries, delays = _network_retry_settings()
    retries = configured_retries if retries is None else max(1, int(retries))
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            response = requests.request(method, url, headers=headers, timeout=timeout, **kwargs)
            if not _transient_status(response.status_code):
                return response
            last_error = HuggingFaceError(f"Hugging Face temporairement indisponible (HTTP {response.status_code}).")
        except requests.RequestException as exc:
            last_error = exc

        if attempt + 1 < retries:
            delay = delays[min(attempt, len(delays) - 1)]
            logger.warning(
                "Hugging Face indisponible (%s/%s) ; nouvelle tentative dans %ss : %s",
                attempt + 1, retries, delay, last_error,
            )
            time.sleep(delay)

    raise HuggingFaceError(
        f"Connexion Hugging Face indisponible après {retries} tentative(s). "
        f"Dernière erreur : {last_error}"
    ) from last_error


def _hf_config() -> dict[str, Any]:
    cfg = paths.lire_config() or {}
    hf = dict(cfg.get("huggingface") or {})
    # Compatibilité avec les anciennes configurations.
    hf.setdefault("api_key", cfg.get("huggingface_api_key") or cfg.get("hf_api_key") or "")
    hf.setdefault("enabled", bool(hf.get("api_key")))
    hf.setdefault("fallback_to_ollama", False)
    return hf


class HuggingFaceDirectAPI:
    """Petit client synchrone pour le texte et les contrôles de santé HF."""

    def __init__(self, api_key: str | None = None):
        self._explicit_api_key = api_key

    @property
    def api_key(self) -> str:
        return str(self._explicit_api_key or _hf_config().get("api_key") or os.getenv("HF_TOKEN") or os.getenv("HF_API_KEY") or "").strip()

    @property
    def model(self) -> str:
        return str(_hf_config().get("model") or "Qwen/Qwen3-8B").strip()

    @property
    def fallback_to_ollama(self) -> bool:
        return bool(_hf_config().get("fallback_to_ollama", False))

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise HuggingFaceError("Clé Hugging Face absente. Ouvre Configuration puis enregistre un token HF avec l'autorisation Inference Providers.")
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def health(self, timeout: int = 15, retry: bool = True) -> dict[str, Any]:
        """Valide le token et indique si le modèle configuré est routable.

        Cette méthode ne génère aucun contenu et ne consomme pas de crédits de
        génération.
        """
        try:
            headers = self._headers()
            # Le diagnostic de démarrage doit être informatif mais ne doit
            # jamais retarder l'ouverture de l'interface plusieurs minutes.
            # Les vrais appels du pipeline gardent, eux, la patience réseau.
            attempts = None if retry else 1
            identity = _request_with_network_retry("GET", WHOAMI_URL, headers=headers, timeout=timeout, retries=attempts)
            if identity.status_code != 200:
                return {"ok": False, "stage": "token", "status": identity.status_code,
                        "message": "Token Hugging Face refusé ou expiré."}
            models = _request_with_network_retry("GET", f"{ROUTER_URL}/models", headers=headers, timeout=timeout, retries=attempts)
            if models.status_code != 200:
                return {"ok": False, "stage": "router", "status": models.status_code,
                        "message": "Le routeur Hugging Face est indisponible pour ce token."}
            available = {str(item.get("id") or "") for item in models.json().get("data", [])}
            model = self.model
            return {
                "ok": model in available,
                "token_ok": True,
                "model": model,
                "model_available": model in available,
                "message": "Hugging Face prêt." if model in available else f"Le modèle configuré ({model}) n'est plus disponible via Inference Providers.",
            }
        except requests.RequestException as exc:
            return {"ok": False, "stage": "network", "message": f"Connexion Hugging Face impossible : {exc}"}
        except HuggingFaceError as exc:
            message = str(exc)
            stage = "network" if message.startswith("Connexion Hugging Face indisponible") else "token"
            return {"ok": False, "stage": stage, "message": message}

    def generate_text(self, prompt: str, model: str | None = None,
                      max_tokens: int = 500, temperature: float = 0.7,
                      timeout: int = 120) -> str:
        """Génère du texte sur Hugging Face avec un repli cloud borné.

        Si un fournisseur accepte la requête mais renvoie une réponse vide, ou
        si le modèle n'est plus servi par les fournisseurs activés, un second
        modèle Hugging Face est essayé uniquement s'il apparaît dans /models
        pour ce token. Ollama n'est jamais utilisé par cette méthode.
        """
        chosen_model = str(model or self.model).strip()
        if not chosen_model or chosen_model in {"default", "mistral"}:
            chosen_model = self.model
        try:
            return self._generate_text_once(prompt, chosen_model, max_tokens, temperature, timeout)
        except HuggingFaceError as first_error:
            message = str(first_error).lower()
            retry_tokens = int(max_tokens)
            # When a router cuts off generation exactly at the requested token
            # ceiling, retry the same model once with a larger bounded budget
            # before switching models. Short generation commonly uses the
            # 512-token default; Qwen may consume that ceiling without
            # returning usable ``content``. Keep this cloud-only so an
            # automatic local-model switch never overrides the user's choice.
            if "finish_reason=length" in message:
                retry_tokens = min(4096, max(int(max_tokens) + 1, int(max_tokens) * 2))
                if retry_tokens > int(max_tokens):
                    logger.warning(
                        "Réponse Hugging Face tronquée avec %s tokens; nouvel essai du même modèle avec %s.",
                        max_tokens, retry_tokens,
                    )
                    try:
                        return self._generate_text_once(
                            prompt, chosen_model, retry_tokens, temperature, timeout
                        )
                    except HuggingFaceError as retry_error:
                        first_error = HuggingFaceError(
                            f"{first_error}; nouvel essai à {retry_tokens} tokens également inutilisable : {retry_error}"
                        )
                        message = str(first_error).lower()

            recoverable = (
                "sans texte exploitable" in message
                or "a répondu sans texte" in message
                or "not supported by any provider" in message
                or "no provider" in message
            )
            if not recoverable:
                raise

            candidates = _hf_config().get("text_fallback_models")
            if not isinstance(candidates, list):
                candidates = [
                    "Qwen/Qwen3.5-9B",
                    "meta-llama/Llama-3.3-70B-Instruct",
                ]
            candidates = [str(item).strip() for item in candidates if str(item).strip()]
            candidates = [item for item in candidates if item.casefold() != chosen_model.casefold()]
            supported = self._supported_models(timeout=min(20, max(5, int(timeout))))
            available_fallbacks = [item for item in candidates if item in supported]
            if not available_fallbacks:
                raise HuggingFaceError(
                    f"Le modèle Hugging Face {chosen_model} n'a pas fourni de texte exploitable "
                    f"({first_error}). Aucun modèle de secours Hugging Face configuré n'est "
                    "actuellement annoncé comme disponible par tes fournisseurs. "
                    "Aucun repli Ollama n'a été lancé."
                ) from first_error

            fallback_errors = []
            for fallback_model in available_fallbacks:
                logger.warning(
                    "Réponse Hugging Face inutilisable avec %s; essai cloud avec %s.",
                    chosen_model, fallback_model,
                )
                fallback_budget = retry_tokens
                try:
                    return self._generate_text_once(
                        prompt, fallback_model, fallback_budget, temperature, timeout
                    )
                except HuggingFaceError as fallback_error:
                    fallback_errors.append(f"{fallback_model}: {fallback_error}")
                    # A provider may hit the same generation ceiling on a
                    # fallback. Give that model one bounded larger attempt,
                    # then move on to the next supported model.
                    if "finish_reason=length" in str(fallback_error).lower() and fallback_budget < 4096:
                        larger_budget = min(4096, max(fallback_budget + 1, fallback_budget * 2))
                        try:
                            return self._generate_text_once(
                                prompt, fallback_model, larger_budget, temperature, timeout
                            )
                        except HuggingFaceError as larger_error:
                            fallback_errors.append(
                                f"{fallback_model} ({larger_budget} tokens): {larger_error}"
                            )

            details = "; ".join(fallback_errors)
            raise HuggingFaceError(
                f"Hugging Face n'a pas fourni de texte exploitable. Modèle principal "
                f"{chosen_model}: {first_error}. Modèles de secours essayés: {details}. "
                "Aucun repli Ollama n'a été lancé."
            ) from first_error

    def _supported_models(self, timeout: int = 15) -> set[str]:
        """Liste les modèles routables avec ce token; ne déclenche aucune génération."""
        try:
            response = requests.get(f"{ROUTER_URL}/models", headers=self._headers(), timeout=timeout)
            if response.status_code != 200:
                return set()
            body = response.json()
            return {str(item.get("id") or "") for item in body.get("data", []) if isinstance(item, dict)}
        except (requests.RequestException, ValueError, TypeError):
            return set()

    def _generate_text_once(self, prompt: str, chosen_model: str, max_tokens: int,
                            temperature: float, timeout: int) -> str:
        payload = {
            "model": chosen_model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": max(0.0, min(float(temperature), 2.0)),
            "max_tokens": max(1, int(max_tokens)),
        }
        # Qwen3 active sa réflexion par défaut. Pour un pipeline de scripts,
        # elle gaspille les petits budgets de sortie dans ``reasoning_content``
        # et peut laisser ``content`` vide. Le protocole Qwen prévoit cette
        # désactivation explicite pour une génération rapide et exploitable.
        if chosen_model.lower().startswith("qwen/qwen3"):
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        response = _request_with_network_retry(
            "POST", f"{ROUTER_URL}/chat/completions", headers=self._headers(),
            json=payload, timeout=timeout,
        )
        if response.status_code != 200:
            detail = ""
            try:
                body = response.json()
                error = body.get("error") if isinstance(body, dict) else ""
                detail = str((error.get("message") if isinstance(error, dict) else error) or (body.get("message") if isinstance(body, dict) else "") or "")
            except ValueError:
                detail = response.text[:240]
            raise HuggingFaceError(f"Hugging Face a refusé le modèle {chosen_model} (HTTP {response.status_code}){': ' + detail if detail else ''}")
        try:
            body = response.json()
            choice = (body.get("choices") or [])[0]
            message = choice.get("message") or {}
            content = message.get("content")
            if isinstance(content, list):
                text = "".join(
                    str(part.get("text") or "")
                    if isinstance(part, dict) and part.get("type") in (None, "text")
                    else str(part or "") if isinstance(part, str) else ""
                    for part in content
                ).strip()
            elif isinstance(content, dict):
                text = (str(content.get("text") or "")
                        if content.get("type") in (None, "text") else "").strip()
            else:
                text = str(content or "").strip()
            if not text:
                finish = str(choice.get("finish_reason") or "unknown")
                reasoning_only = bool(str(message.get("reasoning_content") or "").strip())
                usage = body.get("usage") or {}
                completion_tokens = usage.get("completion_tokens") if isinstance(usage, dict) else None
                details = f"finish_reason={finish}, reasoning_only={reasoning_only}"
                if completion_tokens is not None:
                    details += f", completion_tokens={completion_tokens}"
                raise HuggingFaceError(f"Hugging Face a répondu sans texte exploitable ({details}).")
        except HuggingFaceError:
            raise
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
            raise HuggingFaceError("Réponse Hugging Face illisible.") from exc
        return text

    def generate_keywords(self, sujet: str, langue: str = "fr") -> dict[str, list[str]]:
        prompt = f'''Tu proposes des mots-clés de visuels YouTube. Sujet : {sujet!r}. Langue : {langue}.
Réponds seulement en JSON : {{"backgrounds":[15 mots-clés anglais],"overlays":[8 mots-clés anglais]}}.
Style sombre, doux, apaisant. Exclure saints, anges, statues, icônes, portraits religieux et personnes sexualisées.'''
        response_text = self.generate_text(prompt, max_tokens=450, temperature=0.4)
        start, end = response_text.find("{"), response_text.rfind("}") + 1
        if start < 0 or end <= start:
            raise HuggingFaceError("Les mots-clés Hugging Face ne sont pas au format JSON.")
        result = json.loads(response_text[start:end])
        return {"backgrounds": list(result.get("backgrounds") or []), "overlays": list(result.get("overlays") or [])}

    def _generate_image_paid(self, prompt: str, model: str | None = None, width: int = 1024,
                             height: int = 768) -> bytes:
        """Génération par Inference Provider configuré (route avec crédits)."""
        chosen_model = str(model or _hf_config().get("image_model") or "").strip()
        if not chosen_model:
            raise HuggingFaceError("Aucun modèle d'image Hugging Face n'est configuré. Les images du pipeline restent donc téléchargées depuis Pexels, sans calcul local.")
        try:
            from huggingface_hub import InferenceClient
        except ImportError as exc:
            raise HuggingFaceError("Le client huggingface_hub manque dans cet environnement.") from exc
        last_error = None
        # Un fournisseur partagé peut être momentanément en file d'attente.
        # Trois essais espacés évitent de refaire manuellement un lot complet,
        # sans envoyer de requêtes simultanées qui aggraveraient la saturation.
        for attempt in range(3):
            try:
                image = InferenceClient(provider="auto", api_key=self.api_key).text_to_image(
                    prompt, model=chosen_model, width=int(width), height=int(height),
                )
                from io import BytesIO
                output = BytesIO()
                image.save(output, format="PNG")
                return output.getvalue()
            except Exception as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
        raise HuggingFaceError(f"Génération image Hugging Face impossible : {last_error}") from last_error

    @staticmethod
    def _public_space_image(base_url: str, api_name: str, prompt: str) -> bytes:
        """Appelle un Space Gradio compatible, sans utiliser de crédits API.

        Le Space doit exposer une API Gradio qui reçoit le prompt comme premier
        champ et retourne une URL de fichier image. Cette convention est
        explicitement configurable car les Spaces publics ne partagent pas tous
        la même interface.
        """
        base = str(base_url).rstrip("/")
        started = requests.post(f"{base}/gradio_api/call/{api_name}", json={"data": [prompt]}, timeout=60)
        started.raise_for_status()
        event_id = str(started.json().get("event_id") or "")
        if not event_id:
            raise HuggingFaceError("Le Space public n'a pas retourné d'identifiant de tâche.")
        stream = requests.get(f"{base}/gradio_api/call/{api_name}/{event_id}", stream=True, timeout=360)
        stream.raise_for_status()

        def find_url(value):
            if isinstance(value, dict):
                candidate = value.get("url") or value.get("path")
                if isinstance(candidate, str) and candidate.startswith("http"):
                    return candidate
                for nested in value.values():
                    located = find_url(nested)
                    if located:
                        return located
            if isinstance(value, list):
                for nested in value:
                    located = find_url(nested)
                    if located:
                        return located
            if isinstance(value, str) and value.startswith("http"):
                return value
            return ""

        for line in stream.iter_lines(decode_unicode=True):
            if not line.startswith("data: "):
                continue
            try:
                url = find_url(json.loads(line[6:]))
            except ValueError:
                url = ""
            if url:
                response = requests.get(url, timeout=120)
                response.raise_for_status()
                return response.content
        raise HuggingFaceError("Le Space public n'a pas retourné d'image.")

    def generate_image(self, prompt: str, model: str | None = None, width: int = 1024,
                       height: int = 768) -> bytes:
        """Priorité gratuite : Space public → attente → Provider payant.

        Si aucun Space d'image n'est configuré, le journal le rend explicite et
        la route Inference Providers existante reste le repli opérationnel.
        """
        settings = _hf_config()
        route = str(settings.get("image_route") or "public_then_paid").lower()
        public_space = str(settings.get("public_image_space_url") or "").strip()
        api_name = str(settings.get("public_image_api_name") or "generate").strip().lstrip("/")
        retries = max(1, min(6, int(settings.get("public_image_retries") or 3)))
        if route in {"public", "public_then_paid"} and public_space:
            delays = (15, 30, 60, 120, 300)
            last_error = None
            for attempt in range(retries):
                try:
                    return self._public_space_image(public_space, api_name, prompt)
                except Exception as exc:
                    last_error = exc
                    if attempt + 1 < retries:
                        time.sleep(delays[min(attempt, len(delays) - 1)])
            if route == "public":
                raise HuggingFaceError(f"Space public d'image indisponible après {retries} tentative(s) : {last_error}")
            logger.warning("Space public d'image indisponible ; bascule vers Inference Providers : %s", last_error)
        elif route == "public":
            raise HuggingFaceError("Aucun Space public d'image configuré.")
        elif route == "public_then_paid":
            logger.info("Aucun Space public d'image configuré ; Inference Providers est utilisé directement.")
        return self._generate_image_paid(prompt, model=model, width=width, height=height)


def get_hf_api() -> HuggingFaceDirectAPI:
    # Pas de singleton : une clé ou un modèle enregistré dans l'interface est
    # pris en compte immédiatement par le processus web déjà ouvert.
    return HuggingFaceDirectAPI()


def generer_mots_cles_hf(sujet: str, langue: str = "fr") -> dict[str, list[str]]:
    return get_hf_api().generate_keywords(sujet, langue)


def generer_script_hf(sujet: str, langue: str = "fr", duree: int = 1) -> str:
    prompt = f"Crée un script vidéo de {duree} minute(s) sur {sujet!r}, en {langue}. Texte naturel et prêt pour une voix off."
    return get_hf_api().generate_text(prompt, max_tokens=max(256, min(4000, duree * 160)))
