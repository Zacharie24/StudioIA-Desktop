# Configuration partagée des voix TTS pour le projet StudioIA
# Ce fichier est partagé par run_tts.py et generate_shorts.py

# Langues supportées (codes internes)
LANGUES_SUPPORTEES = ["fr", "en", "ht"]

VOIX_DISPONIBLES = {
    "1":  {"label": "XTTS - Vwa Gra (FR clone)",      "moteur": "xtts",  "voix": "xtts_clone_vwa_gra"},
    "2":  {"label": "XTTS - Vwa Soft (FR clone)",     "moteur": "xtts",  "voix": "xtts_clone_vwa_soft"},
    "3":  {"label": "Edge - Henri (FR homme)",         "moteur": "edge",  "voix": "fr_FR_henri"},
    "4":  {"label": "Edge - Remi (FR homme)",          "moteur": "edge",  "voix": "fr_FR_remi"},
    "5":  {"label": "Edge - Michael (FR homme)",       "moteur": "edge",  "voix": "fr_FR_michael"},
    "6":  {"label": "Edge - Denise (FR femme)",        "moteur": "edge",  "voix": "fr_FR_denise"},
    "7":  {"label": "Edge - Charline (FR femme BE)",   "moteur": "edge",  "voix": "fr_BE_charline"},
    "8":  {"label": "Edge - Steffan (EN homme US)",    "moteur": "edge",  "voix": "en_US_steffan"},
    "9":  {"label": "Edge - Ryan (EN homme GB)",       "moteur": "edge",  "voix": "en_GB_ryan"},
    "10": {"label": "Edge - Jenny (EN femme US)",      "moteur": "edge",  "voix": "en_US_jenny"},
    "11": {"label": "Piper - Gilles (FR homme)",       "moteur": "piper", "voix": "fr_FR_gilles"},
    "12": {"label": "Piper - Tom (FR homme)",          "moteur": "piper", "voix": "fr_FR_tom"},
    "13": {"label": "Piper - Siwis (FR femme)",        "moteur": "piper", "voix": "fr_FR_siwis"},
    "14": {"label": "Piper - Lessac (EN homme)",       "moteur": "piper", "voix": "en_US_lessac"},
    # --- F5-TTS : voix créoles haïtiennes (provider détecté auto via "moteur") ---
    "15": {"label": "F5-TTS - Haitian Female 01",      "moteur": "f5tts", "voix": "haitian_female_01", "language": "ht"},
    "16": {"label": "F5-TTS - Haitian Female 02",      "moteur": "f5tts", "voix": "haitian_female_02", "language": "ht"},
    "17": {"label": "F5-TTS - Haitian Male 01",        "moteur": "f5tts", "voix": "haitian_male_01",   "language": "ht"},
    "18": {"label": "F5-TTS - Haitian Male 02",        "moteur": "f5tts", "voix": "haitian_male_02",   "language": "ht"},
    "19": {"label": "F5-TTS - Custom Haitian Voice",   "moteur": "f5tts", "voix": "custom_haitian_voice", "language": "ht"},
    "20": {"label": "MMS - Créole haïtien (CPU)",      "moteur": "mms_ht", "voix": "mms_ht_default", "language": "ht"},
    "21": {"label": "VITS OpenBible - Créole (CPU)",  "moteur": "vits_ht", "voix": "vits_ht_default", "language": "ht"},
    "22": {"label": "ElevenLabs - English (configured voice)", "moteur": "elevenlabs", "voix": "", "language": "en"},
    "23": {"label": "Hugging Face — Uncle Fu (homme, grave, voix fixe)", "moteur": "huggingface", "voix": "hf_qwen_uncle_fu_fr", "language": "French"},
    "24": {"label": "Hugging Face — Serena (femme, douce, voix fixe)", "moteur": "huggingface", "voix": "hf_qwen_serena_fr", "language": "French"},
    "25": {"label": "Hugging Face — Ryan (homme anglais, voix fixe)", "moteur": "huggingface", "voix": "hf_qwen_ryan_en", "language": "English"},
    # Liste Hugging Face simplifiée à la demande : Uncle Fu, Serena et deux
    # voix anglaises (Ryan/Aiden). Les profils retirés restent plus bas pour
    # assurer la compatibilité des projets déjà enregistrés.
    "32": {"label": "Hugging Face — Aiden (homme anglais, voix fixe)", "moteur": "huggingface", "voix": "hf_qwen_aiden_en", "language": "English"},
    "33": {"label": "Hugging Face — Voix préférée 01", "moteur": "huggingface", "voix": "hf_qwen_preferee_01", "language": "French"},
    "34": {"label": "Hugging Face — Voix préférée 02", "moteur": "huggingface", "voix": "hf_qwen_preferee_02", "language": "French"},
    "35": {"label": "Hugging Face — Voix préférée 04", "moteur": "huggingface", "voix": "hf_qwen_preferee_04", "language": "French"},
    "36": {"label": "Hugging Face — Voix préférée 06", "moteur": "huggingface", "voix": "hf_qwen_preferee_06", "language": "French"},
    "37": {"label": "Hugging Face — Voix préférée 07", "moteur": "huggingface", "voix": "hf_qwen_preferee_07", "language": "French"},
    "38": {"label": "Hugging Face — Voix préférée 08", "moteur": "huggingface", "voix": "hf_qwen_preferee_08", "language": "French"},
}

# Profils HF historiques masqués des nouveaux menus, conservés pour que les
# anciens projets enregistrés avec ces IDs restent rééditables.
VOIX_HISTORIQUES_MASQUEES = {
    "26": {"label": "Hugging Face — Sohee (femme anglaise, voix fixe)", "moteur": "huggingface", "voix": "hf_qwen_sohee_en", "language": "English"},
    "27": {"label": "Hugging Face — Dylan (homme, voix fixe)", "moteur": "huggingface", "voix": "hf_qwen_dylan_fr", "language": "French"},
    "28": {"label": "Hugging Face — Eric (homme, voix fixe)", "moteur": "huggingface", "voix": "hf_qwen_eric_fr", "language": "French"},
    "29": {"label": "Hugging Face — Vivian (femme, voix fixe)", "moteur": "huggingface", "voix": "hf_qwen_vivian_fr", "language": "French"},
    "30": {"label": "Hugging Face — Ono Anna (femme, voix fixe)", "moteur": "huggingface", "voix": "hf_qwen_ono_anna_fr", "language": "French"},
    "31": {"label": "Hugging Face — Sohee (femme, voix fixe)", "moteur": "huggingface", "voix": "hf_qwen_sohee_fr", "language": "French"},
}

# Profils de voix F5-TTS (référence audio + texte pour le clonage/zero-shot)
F5TTS_VOIX_PROFILS = {
    "haitian_female_01": {
        "id": "haitian_female_01",
        "language": "ht",
        "provider": "f5tts",
        "reference_audio": "",
        "reference_text": "Bonjou, se yon bèl jou an Ayiti.",
        "supported_styles": ["story", "priye", "dokiman", "pòdpawòl", "meditasyon"],
        "metadata": {"gender": "female", "accent": "haitian_creole"},
    },
    "haitian_female_02": {
        "id": "haitian_female_02",
        "language": "ht",
        "provider": "f5tts",
        "reference_audio": "",
        "reference_text": "Bondye beni peyi sa a.",
        "supported_styles": ["story", "priye", "dokiman", "pòdpawòl", "meditasyon"],
        "metadata": {"gender": "female", "accent": "haitian_creole"},
    },
    "haitian_male_01": {
        "id": "haitian_male_01",
        "language": "ht",
        "provider": "f5tts",
        "reference_audio": "",
        "reference_text": "Yon fwa, te gen yon ti gason ki te rete toupre lanmè a.",
        "supported_styles": ["story", "priye", "dokiman", "pòdpawòl", "meditasyon"],
        "metadata": {"gender": "male", "accent": "haitian_creole"},
    },
    "haitian_male_02": {
        "id": "haitian_male_02",
        "language": "ht",
        "provider": "f5tts",
        "reference_audio": "",
        "reference_text": "Annou pale de istwa peyi nou an.",
        "supported_styles": ["story", "priye", "dokiman", "pòdpawòl", "meditasyon"],
        "metadata": {"gender": "male", "accent": "haitian_creole"},
    },
    "custom_haitian_voice": {
        "id": "custom_haitian_voice",
        "language": "ht",
        "provider": "f5tts",
        "reference_audio": "",
        "reference_text": "",
        "supported_styles": ["story", "priye", "dokiman", "pòdpawòl", "meditasyon"],
        "metadata": {"gender": "unknown", "accent": "haitian_creole", "custom": True},
    },
}

# Mapping pour generate_shorts.py (sous-ensemble)
VOIX_MAP_SHORTS = {
    "1": {"moteur": "xtts", "voix": "xtts_clone_vwa_gra"},
    "2": {"moteur": "xtts", "voix": "xtts_clone_vwa_soft"},
    "3": {"moteur": "edge", "voix": "fr_FR_henri"},
    "4": {"moteur": "edge", "voix": "fr_FR_remi"},
    "6": {"moteur": "edge", "voix": "fr_FR_denise"},
    "8": {"moteur": "edge", "voix": "en_US_steffan"},
    "9": {"moteur": "edge", "voix": "en_GB_ryan"},
    # F5-TTS créole ajouté au sous-ensemble Shorts
    "15": {"moteur": "f5tts", "voix": "haitian_female_01", "language": "ht"},
    "16": {"moteur": "f5tts", "voix": "haitian_female_02", "language": "ht"},
    "17": {"moteur": "f5tts", "voix": "haitian_male_01", "language": "ht"},
    "18": {"moteur": "f5tts", "voix": "haitian_male_02", "language": "ht"},
    "20": {"moteur": "mms_ht", "voix": "mms_ht_default", "language": "ht"},
    "21": {"moteur": "vits_ht", "voix": "vits_ht_default", "language": "ht"},
    "22": {"moteur": "elevenlabs", "voix": "", "language": "en"},
    "23": {"moteur": "huggingface", "voix": "hf_qwen_uncle_fu_fr", "language": "French"},
    "24": {"moteur": "huggingface", "voix": "hf_qwen_serena_fr", "language": "French"},
    "25": {"moteur": "huggingface", "voix": "hf_qwen_ryan_en", "language": "English"},
    "32": {"moteur": "huggingface", "voix": "hf_qwen_aiden_en", "language": "English"},
    **{
        str(identifier): {"moteur": "huggingface", "voix": f"hf_qwen_preferee_{number}", "language": "French"}
        for identifier, number in zip((33, 34, 35, 36, 37, 38), ("01", "02", "04", "06", "07", "08"))
    },
}

HUGGINGFACE_VOICE_PROFILES = {
    "hf_qwen_uncle_fu_fr": {
        "language": "French",
        "speaker": "Uncle_Fu",
        "instruction": "Speak French calmly and clearly, with a warm, low, measured narration style.",
    },
    "hf_qwen_serena_fr": {
        "language": "French",
        "speaker": "Serena",
        "instruction": "Speak French gently and clearly, with a warm, measured narration style.",
    },
    "hf_qwen_ryan_en": {
        "language": "English",
        "speaker": "Ryan",
        "instruction": "Speak clearly with a warm, measured narration style.",
    },
    "hf_qwen_aiden_en": {
        "language": "English",
        "speaker": "Aiden",
        "instruction": "Speak clearly with a calm, natural narration style.",
    },
    "hf_qwen_sohee_en": {
        "language": "English", "speaker": "Sohee",
        "instruction": "Speak English gently and clearly with a steady narration style.",
    },
    "hf_qwen_dylan_fr": {
        "language": "French", "speaker": "Dylan",
        "instruction": "Speak French calmly and clearly with a steady narration style.",
    },
    "hf_qwen_eric_fr": {
        "language": "French", "speaker": "Eric",
        "instruction": "Speak French calmly and clearly with a steady narration style.",
    },
    "hf_qwen_vivian_fr": {
        "language": "French", "speaker": "Vivian",
        "instruction": "Speak French gently and clearly with a steady narration style.",
    },
    "hf_qwen_ono_anna_fr": {
        "language": "French", "speaker": "Ono_Anna",
        "instruction": "Speak French gently and clearly with a steady narration style.",
    },
    "hf_qwen_sohee_fr": {
        "language": "French", "speaker": "Sohee",
        "instruction": "Speak French gently and clearly with a steady narration style.",
    },
    **{
        f"hf_qwen_preferee_{number}": {
            "language": "French",
            "mode": "qwen_voice_clone",
            "voice_id": number,
            "instruction": "",
        }
        for number in ("01", "02", "04", "06", "07", "08")
    },
}


def get_huggingface_voice_profile(voice_key):
    """Retourne le profil Qwen fixe, y compris pour les anciens projets sauvegardés."""
    key = str(voice_key or "")
    aliases = {
        "hf_fr_male_calm": "hf_qwen_uncle_fu_fr",
        "hf_fr_female_warm": "hf_qwen_serena_fr",
        "hf_en_male_narrator": "hf_qwen_ryan_en",
        "hf_en_female_narrator": "hf_qwen_sohee_en",
    }
    return HUGGINGFACE_VOICE_PROFILES.get(aliases.get(key, key))

# === VOIX CLONÉES ===
CLONED_VOICES = [
    # Anciens identifiants conservés pour ouvrir les projets existants; ils
    # restent des références de compatibilité XTTS, les choix actuels sont HF.
    {"key": "xtts_clone_hf_preferee_01", "sample_path": r"C:\tts-pentest\cloned_voices\hf_preferee_01.wav", "name": "Ancien projet — voix 01 (XTTS local)", "gender": "Male", "language": "fr"},
    {"key": "xtts_clone_hf_preferee_02", "sample_path": r"C:\tts-pentest\cloned_voices\hf_preferee_02.wav", "name": "Ancien projet — voix 02 (XTTS local)", "gender": "Male", "language": "fr"},
    {"key": "xtts_clone_hf_preferee_04", "sample_path": r"C:\tts-pentest\cloned_voices\hf_preferee_04.wav", "name": "Ancien projet — voix 04 (XTTS local)", "gender": "Male", "language": "fr"},
    {"key": "xtts_clone_hf_preferee_06", "sample_path": r"C:\tts-pentest\cloned_voices\hf_preferee_06.wav", "name": "Ancien projet — voix 06 (XTTS local)", "gender": "Male", "language": "fr"},
    {"key": "xtts_clone_hf_preferee_07", "sample_path": r"C:\tts-pentest\cloned_voices\hf_preferee_07.wav", "name": "Ancien projet — voix 07 (XTTS local)", "gender": "Male", "language": "fr"},
    {"key": "xtts_clone_hf_preferee_08", "sample_path": r"C:\tts-pentest\cloned_voices\hf_preferee_08.wav", "name": "Ancien projet — voix 08 (XTTS local)", "gender": "Male", "language": "fr"},
]
for _clone in CLONED_VOICES:
    VOIX_MAP_SHORTS[_clone["key"]] = {"moteur": "xtts", "voix": _clone["key"], "language": _clone.get("language", "fr")}
# === FIN VOIX CLONÉES ===

def get_voix_label(voix_id):
    """Retourne le label d'une voix a partir de son ID"""
    for voix in CLONED_VOICES:
        if voix.get("key") == voix_id:
            return voix.get("name", voix_id)
    return (VOIX_DISPONIBLES.get(voix_id) or VOIX_HISTORIQUES_MASQUEES.get(voix_id) or {}).get("label", "Voix inconnue")

def get_voix_config(voix_id, moteur_par_defaut="edge"):
    """Retourne la configuration complete d'une voix"""
    # Vérifier d'abord les voix clonées
    for v in CLONED_VOICES:
        if v.get("key") == voix_id:
            return {"moteur": "xtts", "voix": voix_id}

    if voix_id in VOIX_DISPONIBLES:
        return VOIX_DISPONIBLES[voix_id]
    if voix_id in VOIX_HISTORIQUES_MASQUEES:
        return VOIX_HISTORIQUES_MASQUEES[voix_id]
    return {"moteur": moteur_par_defaut, "voix": "fr_FR_henri"}
