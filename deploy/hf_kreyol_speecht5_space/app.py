"""Audition SpeechT5 : trois timbres pour le créole haïtien."""

import gradio as gr
import spaces
import torch
from datasets import load_dataset
from transformers import SpeechT5ForTextToSpeech, SpeechT5HifiGan, SpeechT5Processor


MODEL_ID = "idajikuu/SpeechT5_TTS_Haitian"
VOICE_PRESETS = {
    "Timbre A — doux": 7306,
    "Timbre B — profond": 3000,
    "Timbre C — clair": 1000,
}
_processor = _model = _vocoder = _embeddings = None


def _engine():
    global _processor, _model, _vocoder, _embeddings
    if _model is None:
        device = "cuda" if torch.cuda.is_available() else "cpu"
        _processor = SpeechT5Processor.from_pretrained(MODEL_ID)
        _model = SpeechT5ForTextToSpeech.from_pretrained(MODEL_ID).to(device).eval()
        _vocoder = SpeechT5HifiGan.from_pretrained("microsoft/speecht5_hifigan").to(device).eval()
        dataset = load_dataset("Matthijs/cmu-arctic-xvectors", split="validation")
        _embeddings = {
            name: torch.tensor(dataset[index]["xvector"]).unsqueeze(0).to(device)
            for name, index in VOICE_PRESETS.items()
        }
    return _processor, _model, _vocoder, _embeddings


@spaces.GPU(duration=60)
def generate_haitian_speecht5(text: str, voice: str):
    if not (text or "").strip():
        raise gr.Error("Le texte est requis.")
    processor, model, vocoder, embeddings = _engine()
    selected = voice if voice in embeddings else next(iter(embeddings))
    inputs = processor(text=text.strip(), return_tensors="pt").to(model.device)
    with torch.inference_mode():
        audio = model.generate_speech(inputs["input_ids"], embeddings[selected], vocoder=vocoder)
    return (16000, audio.detach().float().cpu().numpy())


with gr.Blocks(title="Studio IA — Audition créole") as demo:
    gr.Markdown("## Voix créoles — essais SpeechT5")
    text = gr.Textbox(label="Tèks an Kreyòl", lines=4)
    voice = gr.Dropdown(list(VOICE_PRESETS), value="Timbre A — doux", label="Timbre")
    button = gr.Button("Générer l'extrait")
    audio = gr.Audio(label="Audio")
    button.click(generate_haitian_speecht5, [text, voice], audio, api_name="generate_haitian_speecht5")


if __name__ == "__main__":
    demo.launch()
