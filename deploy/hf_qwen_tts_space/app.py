"""Space ZeroGPU privé : voix Qwen française pour Studio IA."""

import gradio as gr
import spaces
import torch
import gc
import threading
from pathlib import Path
from huggingface_hub import snapshot_download
from qwen_tts import Qwen3TTSModel
from transformers import AutoTokenizer, VitsModel

MODEL_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
CLONE_MODEL_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
SUPPORTED_SPEAKERS = {
    "Uncle_Fu", "Dylan", "Eric", "Ryan", "Aiden", "Serena",
    "Vivian", "Ono_Anna", "Sohee",
}
PREFERRED_VOICES = {item: Path(__file__).parent / "voice_refs" / f"preferred_{item}.wav"
                    for item in ("01", "02", "04", "06", "07", "08")}
_model = None
_loaded_model_id = ""
_model_lock = threading.RLock()
_haitian_tokenizer = None
_haitian_model = None
HAITIAN_MODEL_ID = "facebook/mms-tts-hat"


def _model_instance(model_id: str = MODEL_ID):
    """Ne garde qu'un checkpoint Qwen en mémoire GPU à la fois."""
    global _model, _loaded_model_id
    if _model is None or _loaded_model_id != model_id:
        _model = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        model_path = snapshot_download(model_id)
        _model = Qwen3TTSModel.from_pretrained(
            model_path,
            device_map="cuda",
            dtype=torch.bfloat16,
            attn_implementation="sdpa",
        )
        _loaded_model_id = model_id
    return _model


def _haitian_model_instance():
    """Charge le modele dedie au creole haitien a la demande."""
    global _haitian_tokenizer, _haitian_model
    if _haitian_model is None or _haitian_tokenizer is None:
        _haitian_tokenizer = AutoTokenizer.from_pretrained(HAITIAN_MODEL_ID)
        _haitian_model = VitsModel.from_pretrained(HAITIAN_MODEL_ID).to("cuda")
        _haitian_model.eval()
    return _haitian_tokenizer, _haitian_model


@spaces.GPU(duration=60)
def generate_custom_voice(text: str, language: str, speaker: str,
                          instruction: str = ""):
    """Génère avec un locuteur Qwen prédéfini, stable d'un appel à l'autre."""
    if not (text or "").strip():
        raise gr.Error("Le texte est requis.")
    speaker_key = next((item for item in SUPPORTED_SPEAKERS
                        if item.casefold() == str(speaker or "").casefold()), None)
    if not speaker_key:
        raise gr.Error("Choisis un locuteur fixe dans la liste Qwen.")
    with _model_lock:
        voice, sample_rate = _model_instance(MODEL_ID).generate_custom_voice(
            text=text.strip(),
            language=language or "French",
            speaker=speaker_key,
            instruct=(instruction or "").strip() or None,
            non_streaming_mode=True,
            max_new_tokens=2048,
        )
    return (sample_rate, voice[0])


@spaces.GPU(duration=60)
def generate_preferred_voice(text: str, language: str, voice_id: str):
    """Recrée l'une des six voix retenues depuis sa référence HF sauvegardée."""
    voice_id = str(voice_id or "").strip()
    reference = PREFERRED_VOICES.get(voice_id)
    if not (text or "").strip():
        raise gr.Error("Le texte est requis.")
    if not reference or not reference.is_file():
        raise gr.Error("La référence de cette voix préférée n'est pas installée dans le Space.")
    with _model_lock:
        voice, sample_rate = _model_instance(CLONE_MODEL_ID).generate_voice_clone(
            text=text.strip(),
            language=language or "French",
            ref_audio=str(reference),
            ref_text=None,
            x_vector_only_mode=True,
            non_streaming_mode=True,
            max_new_tokens=2048,
        )
    return (sample_rate, voice[0])


def generate_voice_design(text: str, language: str, voice_description: str):
    """Compatibilité ancienne : convertit la description en voix fixe, jamais aléatoire."""
    description = str(voice_description or "").casefold()
    speaker = "Serena" if any(word in description for word in ("female", "woman", "femme")) else "Uncle_Fu"
    instruction = "Speak calmly and clearly, with a warm, measured narration style."
    return generate_custom_voice(text, language, speaker, instruction)


@spaces.GPU(duration=60)
def generate_haitian_creole(text: str):
    """Voix native creole haitien : aucun repli sur une voix francaise."""
    if not (text or "").strip():
        raise gr.Error("Le texte est requis.")
    tokenizer, model = _haitian_model_instance()
    inputs = tokenizer(text.strip(), return_tensors="pt").to("cuda")
    with torch.inference_mode():
        waveform = model(**inputs).waveform
    return (model.config.sampling_rate, waveform[0].detach().float().cpu().numpy())


with gr.Blocks(title="Studio IA — Voix Qwen fixes") as demo:
    gr.Markdown("## Studio IA — voix Qwen à timbre fixe\nChoisis un locuteur : la même identité vocale est réutilisée pour chaque morceau.")
    with gr.Row():
        text = gr.Textbox(label="Texte", lines=5)
    language = gr.Dropdown(["French"], value="French", label="Langue")
    speaker = gr.Dropdown(sorted(SUPPORTED_SPEAKERS), value="Uncle_Fu", label="Voix fixe")
    style = gr.Textbox(value="Speak calmly and clearly, with a warm, measured narration style.", label="Style de lecture")
    button = gr.Button("Générer")
    audio = gr.Audio(label="Audio")
    button.click(generate_custom_voice, [text, language, speaker, style], audio, api_name="generate_custom_voice")
    clone_id = gr.Dropdown(sorted(PREFERRED_VOICES), value="01", label="Voix préférée sauvegardée")
    clone_button = gr.Button("Générer avec la voix préférée")
    clone_audio = gr.Audio(label="Audio — voix préférée")
    clone_button.click(generate_preferred_voice, [text, language, clone_id], clone_audio,
                       api_name="generate_preferred_voice")
    # Garde la route historique pour les anciennes installations de Studio IA.
    legacy_button = gr.Button(visible=False)
    legacy_button.click(generate_voice_design, [text, language, style], audio, api_name="generate_voice_design")

    gr.Markdown("### Creole haitien — modele dedie")
    haitian_button = gr.Button("Generer en creole haitien")
    haitian_audio = gr.Audio(label="Audio creole haitien")
    haitian_button.click(generate_haitian_creole, [text], haitian_audio, api_name="generate_haitian_creole")


if __name__ == "__main__":
    demo.launch()
