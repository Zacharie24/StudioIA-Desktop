import json, os, sys, requests, shutil, random, gc, time
from pathlib import Path
from services.media.licensing import provenance
from services.media.christian_safety import est_requete_appropriee, metadata_appropriees

# Support relative imports when called as module or direct
try:
    from ..api_keys import get_pexels_key, get_unsplash_key
except (ImportError, ValueError):
    # When called directly from PowerShell, api_keys is in parent modules/
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from api_keys import get_pexels_key, get_unsplash_key

try:
    from core import paths
except ImportError:
    _rac = Path(__file__).resolve().parent
    while not (_rac / "core" / "paths.py").exists() and _rac.parent != _rac:
        _rac = _rac.parent
    sys.path.insert(0, str(_rac))
    from core import paths

# Timeout pour les requêtes IA (évite les blocages)
OLLAMA_TIMEOUT = 60

def requete_avec_retry(url, json_data, max_retries=3, timeout=OLLAMA_TIMEOUT):
    """
    Effectue une requête HTTP avec retry et backoff exponentiel
    Pour gérer les tempêtes ou surcharge de l'IA locale
    """
    derniere_erreur = None
    for tentative in range(max_retries):
        try:
            r = requests.post(url, json=json_data, timeout=timeout)
            r.raise_for_status()
            return r
        except requests.exceptions.RequestException as e:
            derniere_erreur = e
            if tentative < max_retries - 1:
                # Backoff exponentiel: 1s, 2s, 4s
                delai = 2 ** tentative
                log(f"Tentative {tentative + 1}/{max_retries} échouée, attente {delai}s...")
                time.sleep(delai)
            else:
                log(f"Toutes les tentatives ({max_retries}) ont échoué")
    raise derniere_erreur

def log(msg):
    print(f"[IMAGES] {msg}")


def image_valide(path):
    """Un fichier cache doit être réellement décodable avant réutilisation."""
    try:
        from PIL import Image
        with Image.open(path) as image:
            image.verify()
        return Path(path).stat().st_size > 0
    except Exception:
        return False


def normaliser_image_fond(path):
    """Décode et réécrit un fond externe en JPEG RGB portable.

    Cette porte d'entrée corrige orientation EXIF, alpha, profils/couleurs et
    dimensions déraisonnables avant le montage FFmpeg.
    """
    try:
        from PIL import Image, ImageOps
        cible = Path(path)
        temp = cible.with_suffix(cible.suffix + ".normalizing.jpg")
        with Image.open(cible) as image:
            image = ImageOps.exif_transpose(image)
            if image.mode != "RGB":
                # Fond blanc neutre pour les PNG transparents.
                fond = Image.new("RGB", image.size, "white")
                if "A" in image.getbands():
                    fond.paste(image, mask=image.getchannel("A"))
                    image = fond
                else:
                    image = image.convert("RGB")
            image.thumbnail((3840, 2160), Image.Resampling.LANCZOS)
            image.save(temp, "JPEG", quality=92, optimize=True, progressive=True)
        os.replace(temp, cible)
        return image_valide(cible)
    except Exception as e:
        log(f"Image externe rejetée/non normalisable ({Path(path).name}) : {e}")
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass
        return False


def installer_image_externe(contenu, dest_path):
    """Installe une image réseau atomiquement avant sa normalisation."""
    cible = Path(dest_path)
    temporaire = cible.with_suffix(cible.suffix + ".download")
    try:
        temporaire.write_bytes(contenu)
        os.replace(temporaire, cible)
        return normaliser_image_fond(cible)
    except OSError as e:
        log(f"Installation image externe impossible : {e}")
        return False
    finally:
        try:
            temporaire.unlink(missing_ok=True)
        except OSError:
            pass

def lire_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)

def ecrire_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def generer_mots_cles(sujet, langue):
    """Génère des mots-clés pour les images en utilisant Hugging Face"""
    style = lire_json(str(paths.chemin_app("style_redaction.json")))
    eviter = ", ".join(style.get("mots_a_eviter", []))
    privilegier_list = []
    privilegier_list.extend(style.get("regles_generales", []))
    privilegier_list.extend(style.get("regles_priere", []))
    privilegier_list.extend(style.get("regles_storytelling", []))
    privilegier = ", ".join(privilegier_list)

    # Essayer d'abord avec Hugging Face Direct
    try:
        from modules.hf_direct import generer_mots_cles_hf
        log("Utilisation de Hugging Face pour générer les mots-clés...")
        result = generer_mots_cles_hf(sujet, langue)
        
        # Vérifier et compléter si nécessaire
        backgrounds = [str(m).strip() for m in result.get("backgrounds", []) if est_requete_appropriee(str(m))]
        overlays = [str(m).strip() for m in result.get("overlays", []) if est_requete_appropriee(str(m))]
        
        if len(set(backgrounds)) < 10:
            mots_supplementaires = [
                "prayer hands", "sunrise light", "peaceful nature", "calm water",
                "mountain view", "forest path", "ocean waves", "starry night",
                "gentle rain", "morning mist", "golden hour", "quiet meadow",
                "spiritual light", "hope symbol", "faith journey"
            ]
            for mot in mots_supplementaires:
                if mot not in backgrounds:
                    backgrounds.append(mot)
            backgrounds = backgrounds[:15]
            result["backgrounds"] = backgrounds
        
        log(f"Mots-clés générés avec succès via Hugging Face")
        return result
    except Exception as e:
        log(f"Hugging Face échec ({e}), utilisation du fallback...")
    
    # Fallback avec mots-clés par défaut
    log("Utilisation des mots-clés par défaut (fallback)")
    return {
        "backgrounds": [
            "prayer hands", "sunrise light", "peaceful nature", "calm water",
            "mountain view", "forest path", "ocean waves", "starry night",
            "gentle rain", "morning mist", "golden hour", "quiet meadow",
            "spiritual light", "hope symbol", "faith journey"
        ],
        "overlays": [
            "cross symbol", "dove peace", "bible open", "light rays",
            "praying hands", "heart faith", "olive branch", "soft glow"
        ]
    }

def generer_nom(sujet, mot_cle, index, type_img, langue):
    prompt = f"""Sujet video : "{sujet}", langue : {langue}, mot-cle image : "{mot_cle}".
Donne un nom de fichier descriptif en {langue}, sans espaces, sans accents, minuscules, underscores, max 4 mots.
UNIQUEMENT le nom sans extension."""
    try:
        try:
            from llm import appeler_llm
        except ImportError:
            sys.path.insert(0, str(Path(__file__).parent.parent))
            from llm import appeler_llm
        texte = appeler_llm(prompt, modele="mistral", timeout=OLLAMA_TIMEOUT)
        nom = texte.strip().lower()
        nom = "".join(c for c in nom.replace(" ","_").replace("-","_") if c.isalnum() or c=="_")
        return f"{type_img}_{index:02d}_{nom[:30]}"
    except Exception as e:
        log(f"Erreur generation nom: {e}")
        return f"{type_img}_{index:02d}_img"

def telecharger_pexels(mot_cle, dest_path):
    if not est_requete_appropriee(mot_cle):
        log(f"Requête image refusée par le filtre éditorial : {mot_cle!r}")
        return False
    try:
        from services.media import local_cache
        from types import SimpleNamespace
        validator = lambda p: SimpleNamespace(valid=image_valide(p))
        if local_cache.get_by_query("images", mot_cle, dest_path, validator):
            return True
    except Exception:
        local_cache = None
        validator = None
    pexels_key = get_pexels_key()
    if not pexels_key:
        log("Clé Pexels absente")
        return False
    headers = {"Authorization": pexels_key}
    url = f"https://api.pexels.com/v1/search?query={mot_cle}&per_page=5&orientation=landscape"
    try:
        r = requests.get(url, headers=headers, timeout=15)
        r.raise_for_status()
        data = r.json()
        photos = [p for p in data.get("photos", []) if metadata_appropriees(p, mot_cle)]
        if photos:
            # Sélection aléatoire mais vérifiée
            photo = photos[random.randint(0, min(len(photos)-1, 4))]
            img_url = photo.get("src", {}).get("large2x")
            if img_url:
                img_r = requests.get(img_url, timeout=30)
                img_r.raise_for_status()
                ok = installer_image_externe(img_r.content, dest_path)
                if ok and local_cache and validator:
                    local_cache.put(
                        img_url, dest_path, "images", validator, query=mot_cle,
                        metadata=provenance(
                            "pexels", img_url,
                            source_page=photo.get("url", ""),
                            author=photo.get("photographer", ""),
                            credit=f"Photo fournie par {photo.get('photographer', 'Pexels')} sur Pexels",
                        ),
                    )
                return ok
    except requests.exceptions.RequestException as e:
        log(f"Pexels erreur ({mot_cle}): {e}")
    except Exception as e:
        log(f"Pexels erreur inattendue ({mot_cle}): {e}")
    return False

def telecharger_unsplash(mot_cle, dest_path):
    # Unsplash exige que les URLs API soient utilisées directement (hotlinking).
    # Le pipeline fabrique un export local : par défaut, ne pas télécharger via
    # cette API tant qu'un adaptateur conforme n'est pas explicitement activé.
    if not bool((paths.lire_config() or {}).get("unsplash_api_download_enabled", False)):
        log("Unsplash ignoré : téléchargement local automatique désactivé (règle hotlinking API)")
        return False
    if not est_requete_appropriee(mot_cle):
        log(f"Requête image refusée par le filtre éditorial : {mot_cle!r}")
        return False
    try:
        from services.media import local_cache
        from types import SimpleNamespace
        validator = lambda p: SimpleNamespace(valid=image_valide(p))
        if local_cache.get_by_query("images", mot_cle, dest_path, validator):
            return True
    except Exception:
        local_cache = None
        validator = None
    url = f"https://api.unsplash.com/search/photos?query={mot_cle}&per_page=5&orientation=landscape"
    unsplash_key = get_unsplash_key()
    if not unsplash_key:
        log("Clé Unsplash absente")
        return False
    headers = {"Authorization": f"Client-ID {unsplash_key}"}
    try:
        r = requests.get(url, headers=headers, timeout=15)
        r.raise_for_status()
        data = r.json()
        results = [photo for photo in data.get("results", []) if metadata_appropriees(photo, mot_cle)]
        if results:
            idx = random.randint(0, min(len(results)-1, 4))
            photo = results[idx]
            img_url = photo.get("urls", {}).get("full")
            if img_url:
                img_r = requests.get(img_url, timeout=30)
                img_r.raise_for_status()
                ok = installer_image_externe(img_r.content, dest_path)
                if ok and local_cache and validator:
                    local_cache.put(
                        img_url, dest_path, "images", validator, query=mot_cle,
                        metadata=provenance(
                            "unsplash", img_url,
                            source_page=(photo.get("links") or {}).get("html", ""),
                            author=(photo.get("user") or {}).get("name", ""),
                            credit=f"Photo par {(photo.get('user') or {}).get('name', 'Unsplash')} sur Unsplash",
                            hotlinked=False,
                        ),
                    )
                return ok
    except requests.exceptions.RequestException as e:
        log(f"Unsplash erreur ({mot_cle}): {e}")
    except Exception as e:
        log(f"Unsplash erreur inattendue ({mot_cle}): {e}")
    return False

def telecharger_image(mot_cle, dest_path, source="aleatoire"):
    """Télécharge une image avec fallback: Pexels → Unsplash → Local assets"""
    if not est_requete_appropriee(mot_cle):
        log(f"Image ignorée : requête non compatible avec les règles visuelles ({mot_cle!r})")
        return False
    # Pexels est le fournisseur d'images automatique compatible avec l'export
    # local actuel. Unsplash reste opt-in après activation d'un flux conforme.
    sources = ["pexels"] if source == "aleatoire" else [source]
    random.shuffle(sources)
    for src in sources:
        if src == "pexels":
            if telecharger_pexels(mot_cle, dest_path):
                return True
        elif src == "unsplash":
            if telecharger_unsplash(mot_cle, dest_path):
                return True

    # Fallback: utiliser une image locale des assets/backgrounds
    return _fallback_local_image(mot_cle, dest_path)


def generer_image_huggingface(mot_cle, sujet, langue, dest_path):
    """Produit un fond original HF pour le projet, sans recherche Pexels.

    Cette voie est choisie explicitement par ``mode_visuel=hf_images``. Le
    fichier est écrit de façon atomique et validé avant d'être référencé.
    """
    try:
        from modules.hf_direct import get_hf_api
        from modules.images.visual_directions import visual_direction
        direction = visual_direction(f"{sujet}|{mot_cle}")
        prompt = (
            f"{direction['look']} for a {langue} video. Main topic: {sujet}. "
            f"Scene to illustrate: {mot_cle}. Use {direction['palette']}; {direction['composition']}. "
            "Dark, calming, meaningful, realistic natural composition, soft cinematic lighting, "
            "no words, no logo, no watermark. "
            "Exclude saints, angels, religious statues, religious icons, sexualized people and revealing clothing."
        )
        data = get_hf_api().generate_image(prompt, width=1024, height=576)
        if not installer_image_externe(data, dest_path):
            return False
        try:
            from modules.images.visual_library import keywords_for, register_image
            register_image(dest_path, keywords=keywords_for(f"{sujet} {mot_cle}"),
                           provider="huggingface", prompt=prompt,
                           project_id=Path(dest_path).parents[2].name)
        except Exception as library_exc:
            log(f"Index bibliothèque non bloquant : {library_exc}")
        log(f"Image Hugging Face générée : {Path(dest_path).name}")
        return True
    except Exception as exc:
        log(f"Hugging Face image échouée ({mot_cle}) : {exc}")
        return False


def provenance_image(mot_cle):
    """Provenance du fond réellement téléchargé, si le cache la connaît."""
    try:
        from services.media import local_cache
        return local_cache.provenance_by_query("images", mot_cle)
    except Exception:
        return None


def _fallback_local_image(mot_cle, dest_path) -> bool:
    """Fallback vers les images locales dans assets/backgrounds"""
    try:
        assets_bg = paths.ASSETS_DIR / "backgrounds"
        if not assets_bg.exists():
            return False

        # Chercher une image locale (jpg, png)
        local_images = list(assets_bg.glob("*.jpg")) + list(assets_bg.glob("*.png"))
        if not local_images:
            return False

        # Sélectionner une image aléatoire
        import random
        src_image = random.choice(local_images)

        # Copier vers la destination
        import shutil
        shutil.copy(str(src_image), str(dest_path))
        if not normaliser_image_fond(dest_path):
            return False
        log(f"Fallback local utilisé : {src_image.name} pour '{mot_cle}'")
        return True
    except Exception as e:
        log(f"Erreur fallback local ({mot_cle}): {e}")
        return False

def nettoyer_memoire():
    """Nettoyage mémoire après opérations lourdes"""
    gc.collect()

def main():
    project_path = sys.argv[1]
    pjson = os.path.join(project_path, "project.json")
    config = lire_json(str(paths.config_path()))
    data = lire_json(pjson)

    sujet = data["sujet"]
    langue = data.get("langue", config.get("language", "fr"))

    images_dir = Path(project_path) / "images"
    bg_dir = images_dir / "backgrounds"
    overlay_dir = images_dir / "overlays"
    bg_dir.mkdir(parents=True, exist_ok=True)
    overlay_dir.mkdir(parents=True, exist_ok=True)

    assets_bg = paths.ASSETS_DIR / "backgrounds"
    assets_bg.mkdir(parents=True, exist_ok=True)

    log(f"Sujet  : {sujet}")
    log(f"Langue : {langue}")
    log("Generation mots-cles IA...")

    mots = generer_mots_cles(sujet, langue)
    backgrounds = mots.get("backgrounds", [])
    overlays    = mots.get("overlays", [])

    log(f"Fonds : {backgrounds}")
    log(f"PNG   : {overlays}")

    data["etapes"]["images"] = "en_cours"
    ecrire_json(pjson, data)

    images_data = {"backgrounds": [], "overlays": []}
    succes_bg = 0
    succes_ov = 0

    use_hf_images = data.get("mode_visuel") == "hf_images"
    use_local_library = data.get("mode_visuel") == "local_images"
    if use_hf_images:
        # Cinq visuels originaux sont suffisants pour l'alternance du montage
        # long sans multiplier inutilement les appels distants.
        backgrounds = backgrounds[:5]
        log("--- Fonds générés par Hugging Face (sans Pexels) ---")
    elif use_local_library:
        log("--- Fonds de la bibliothèque locale (sans réseau) ---")
    else:
        log("--- Fonds JPG (Pexels + Unsplash) ---")
    for i, mot in enumerate(backgrounds, 1):
        nom = generer_nom(sujet, mot, i, "bg", langue)
        # ``installer_image_externe`` normalise tous les fonds en JPEG ; garder
        # l'extension cohérente évite des lecteurs qui refusent un JPEG nommé
        # .png pendant le montage FFmpeg.
        suffix = ".jpg"
        dest = bg_dir / f"{nom}{suffix}"
        dest_global = assets_bg / f"{nom}{suffix}"

        if image_valide(dest):
            log(f"Existe deja et valide : {nom}.jpg")
            succes_bg += 1
            images_data["backgrounds"].append({
                "fichier": f"images/backgrounds/{nom}{suffix}",
                "mot_cle": mot, "nom": nom, "provenance": provenance_image(mot)})
            continue
        if dest.exists():
            log(f"Image cache invalide : nouvelle génération ({nom}{suffix})")

        log(f"Fond {i}/{len(backgrounds)} : {mot}")
        if use_local_library:
            try:
                from modules.images.visual_library import find_images, metadata_for_image
                local_matches = find_images(f"{sujet} {mot}", limit=1)
                if local_matches:
                    shutil.copy2(local_matches[0], dest)
                    ok = bool(normaliser_image_fond(dest))
                    selected_local_metadata = metadata_for_image(local_matches[0])
                else:
                    ok = _fallback_local_image(mot, str(dest))
                    selected_local_metadata = {}
            except Exception as exc:
                log(f"Bibliothèque locale indisponible ({mot}) : {exc}")
                ok = _fallback_local_image(mot, str(dest))
                selected_local_metadata = {}
        else:
            selected_local_metadata = {}
            ok = (generer_image_huggingface(mot, sujet, langue, str(dest))
                  if use_hf_images else telecharger_image(mot, str(dest), "aleatoire"))
        if ok:
            if not use_hf_images:
                shutil.copy(str(dest), str(dest_global))
            images_data["backgrounds"].append({
                "fichier": f"images/backgrounds/{nom}{suffix}",
                "mot_cle": mot, "nom": nom,
                "provenance": ("huggingface_generated" if use_hf_images else
                               (selected_local_metadata if selected_local_metadata else
                                ("local_visual_library" if use_local_library else provenance_image(mot))))})
            succes_bg += 1
            log(f"OK : {nom}.jpg")
        else:
            log(f"ECHEC : {mot}")

    log("--- PNG/SVG (Openverse) ---")
    for i, mot in enumerate(overlays, 1):
        log(f"PNG {i}/{len(overlays)} : {mot}")
        nom = generer_nom(sujet, mot, i, "ov", langue)
        dest = overlay_dir / f"{nom}.png"

        url = f"https://api.openverse.org/v1/images/?q={mot}&license_type=commercial&extension=svg&page_size=3"
        try:
            r = requests.get(url, timeout=15)
            d = r.json()
            if d.get("results"):
                img_url = d["results"][0]["url"]
                img_r = requests.get(img_url, timeout=30)
                svg_path = str(dest).replace(".png", ".svg")
                with open(svg_path, "wb") as f:
                    f.write(img_r.content)
                images_data["overlays"].append({
                    "fichier": f"images/overlays/{nom}.svg",
                    "mot_cle": mot, "nom": nom})
                succes_ov += 1
                log(f"OK : {nom}")
            else:
                log(f"ECHEC : {mot}")
        except Exception as e:
            log(f"Erreur ({mot}): {e}")

    data["images_data"] = images_data
    data["etapes"]["images"] = "termine"
    ecrire_json(pjson, data)

    log(f"Termine : {succes_bg}/{len(backgrounds)} fonds, {succes_ov}/{len(overlays)} PNG")

if __name__ == "__main__":
    main()
