"""Voix VITS multispeakers dédiées au créole haïtien pour Studio IA."""

import gradio as gr
import numpy as np
import spaces
import torch
from huggingface_hub import hf_hub_download
from TTS.tts.utils.speakers import SpeakerManager
from TTS.utils.synthesizer import Synthesizer


MODEL_REPO = "multilingual-tts/VITS-OpenBible-Haitian-Creole"
_synthesizer = None
_speakers = None


def _engine():
    global _synthesizer, _speakers
    if _synthesizer is None:
        checkpoint = hf_hub_download(MODEL_REPO, "model_last.pth")
        config = hf_hub_download(MODEL_REPO, "config.json")
        speakers = hf_hub_download(MODEL_REPO, "speakers.pth")
        _synthesizer = Synthesizer(
            tts_checkpoint=checkpoint,
            tts_config_path=config,
            tts_speakers_file=speakers,
            use_cuda=torch.cuda.is_available(),
        )
        if _synthesizer.tts_model.speaker_manager is None:
            _synthesizer.tts_model.speaker_manager = SpeakerManager(
                speaker_id_file_path=speakers
            )
        _speakers = sorted(_synthesizer.tts_model.speaker_manager.speaker_names)
    return _synthesizer, _speakers


@spaces.GPU(duration=60)
def list_haitian_speakers():
    """Expose les voix intégrées afin que Studio IA les propose à l'utilisateur."""
    _, speakers = _engine()
    return speakers


@spaces.GPU(duration=60)
def generate_haitian_vits(text: str, speaker: str = ""):
    """Génère du créole haïtien avec l'une des voix intégrées au modèle."""
    if not (text or "").strip():
        raise gr.Error("Le texte est requis.")
    synthesizer, speakers = _engine()
    chosen = speaker if speaker in speakers else speakers[0]
    waveform = np.asarray(
        synthesizer.tts(text=text.strip(), speaker_name=chosen, split_sentences=True),
        dtype=np.float32,
    )
    return (22050, waveform)


with gr.Blocks(title="Studio IA — Kreyol Ayisyen") as demo:
    gr.Markdown("## Studio IA — voix créoles haïtiennes\nVoix multiples intégrées au modèle VITS.")
    text = gr.Textbox(label="Tèks an Kreyòl", lines=5)
    speaker = gr.Textbox(label="Nom de la voix (laisse vide pour la première)")
    list_button = gr.Button("Afficher les voix disponibles")
    names = gr.JSON(label="Voix disponibles")
    button = gr.Button("Générer")
    audio = gr.Audio(label="Audio")
    list_button.click(list_haitian_speakers, outputs=names, api_name="list_haitian_speakers")
    button.click(generate_haitian_vits, [text, speaker], audio, api_name="generate_haitian_vits")


if __name__ == "__main__":
    demo.launch()
