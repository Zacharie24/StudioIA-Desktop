"""MMS-TTS haïtien : synthèse locale CPU, sans clonage."""
import os, subprocess
from pathlib import Path
from core import paths

ROOT = paths.chemin_data("mms_tts")

def available():
    return (ROOT / "models" / "mms-tts-hat" / "model.safetensors").is_file()

def generate(text, output_wav, rate=0.90):
    if not available(): return None
    py = paths.chemin_data("f5tts", "venv", "Scripts", "python.exe")
    if not py.is_file(): return None
    code = ("import sys;sys.path.insert(0,r'%s');from mms_generator import generer_voix_creole;"
            "print(generer_voix_creole(%r,r'%s',speaking_rate=%s))") % (ROOT, text, output_wav, rate)
    r = subprocess.run([str(py), "-c", code], capture_output=True, timeout=300,
                       env={**os.environ, "PYTHONUTF8":"1"})
    return str(output_wav) if r.returncode == 0 and Path(output_wav).is_file() else None
