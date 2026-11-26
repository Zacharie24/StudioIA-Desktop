# -*- coding: utf-8 -*-
"""
ia_online.py — Génération IA en ligne via Hugging Face (gratuit)

Fonctionnalités :
- Utilise Hugging Face Inference API pour des modèles de qualité
- Fallback automatique vers local si pas d'internet
- Configurable via config.json (ia_provider: "local" ou "huggingface")
"""

import sys
from pathlib import Path

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent
    while not (_rac / "core" / "paths.py").exists() and _rac.parent != _rac:
        _rac = _rac.parent
    sys.path.insert(0, str(_rac))
    from core import paths


# ============================================================
# Configuration
# ============================================================

def get_huggingface_key():
    """Récupère la clé Hugging Face depuis config ou environnement"""
    try:
        config = paths.lire_config() or {}
        return str((config.get("huggingface") or {}).get("api_key") or config.get("huggingface_api_key") or "").strip() or None
    except Exception:
        return None


def estimator_tokens(text):
    """Estime le nombre de tokens (1 token ≈ 4 caractères en français)"""
    return len(text) // 4


def generer_avec_huggingface(prompt, model="mistral", max_tokens=2048, temperature=0.7):
    """
    Génère du texte avec Hugging Face Inference API
    """
    try:
        from modules.hf_direct import get_hf_api, HuggingFaceError
        api = get_hf_api()
        return api.generate_text(prompt, max_tokens=max_tokens, temperature=temperature), None
    except HuggingFaceError as exc:
        return None, str(exc)
    except Exception as e:
        return None, str(e)


def generer_prompt_online(prompt, model="mistral", provider="huggingface",
                           max_tokens=2048, temperature=0.7):
    """
    Génère du texte avec le fournisseur spécifié
    Fallback vers local si pas d'internet ou erreur
    """
    if provider == "huggingface":
        # Ne pas décider qu'Internet est coupé en testant seulement le DNS de
        # Google (8.8.8.8:53). Ce port est souvent filtré alors que le routeur
        # HTTPS Hugging Face fonctionne parfaitement. Le client HF effectue
        # déjà les tentatives espacées et renvoie l'erreur réellement utile.
        texte, erreur = generer_avec_huggingface(
            prompt, model=model, max_tokens=max_tokens, temperature=temperature,
        )

        if texte:
            return texte, True, None
        else:
            return None, True, erreur

    return None, False, f"Provider inconnu: {provider}"


def est_connecte_internet(host="8.8.8.8", port=53, timeout=3):
    """
    Vérifie si une connexion internet est disponible
    """
    try:
        import socket
        socket.setdefaulttimeout(timeout)
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect((host, port))
        return True
    except socket.error:
        return False


# ============================================================
# Usage en ligne de commande
# ============================================================

def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Génération IA en ligne via Hugging Face"
    )
    parser.add_argument("prompt", help="Prompt à générer")
    parser.add_argument("--model", default="mistral", choices=["mistral", "llama", "qwen", "gemma"],
                       help="Modèle à utiliser")
    parser.add_argument("--json", action="store_true", help="Sortie JSON")

    args = parser.parse_args()

    print(f"[IA Online] Prompt: {args.prompt[:50]}...")
    print(f"[IA Online] Modèle: {args.model}")
    print(f"[IA Online] Provider: Hugging Face")
    print(f"[IA Online] Internet: {'CONNECTÉ' if est_connecte_internet() else 'HORS LIGNE'}")

    texte, internet, erreur = generer_prompt_online(args.prompt, model=args.model)

    if not internet:
        if args.json:
            print(json.dumps({"succes": False, "erreur": erreur}))
        else:
            print(f"[IA Online] ERROR: {erreur}")
        return 1

    if texte:
        if args.json:
            print(json.dumps({"succes": True, "texte": texte}))
        else:
            print(f"\n[IA Online] RÉSULTAT:")
            print(texte)
        return 0
    else:
        if args.json:
            print(json.dumps({"succes": False, "erreur": erreur}))
        else:
            print(f"[IA Online] ERROR: {erreur}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
