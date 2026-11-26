"""VITS OpenBible haïtien : synthèse locale CPU."""
import os, subprocess
from pathlib import Path
from core import paths

ROOT = paths.chemin_data("vits_ht", "models", "openbible-haitian-creole")

def available():
    return all((ROOT / n).is_file() for n in ("model_last.pth", "config.json", "speakers.pth"))

def generate(text, output_wav):
    if not available(): return None
    py = paths.XTTS_DIR / "venv" / "Scripts" / "python.exe"
    if not py.is_file(): return None
    code = ("import os,soundfile as sf;from TTS.utils.synthesizer import Synthesizer;"
            "from TTS.tts.utils.speakers import SpeakerManager;root=r'%s';"
            "s=Synthesizer(tts_checkpoint=root+r'\\model_last.pth',tts_config_path=root+r'\\config.json',tts_speakers_file=root+r'\\speakers.pth',use_cuda=False);"
            "s.tts_model.speaker_manager=SpeakerManager(speaker_id_file_path=root+r'\\speakers.pth');"
            "w=s.tts(text=%r,speaker_name='SPEAKER_00_Haitian Creole',split_sentences=True);"
            "os.makedirs(os.path.dirname(r'%s'),exist_ok=True);sf.write(r'%s',w,22050)") % (ROOT,text,output_wav,output_wav)
    r = subprocess.run([str(py), "-c", code], capture_output=True, timeout=420,
                       env={**os.environ, "PYTHONUTF8":"1"})
    return str(output_wav) if r.returncode == 0 and Path(output_wav).is_file() else None
