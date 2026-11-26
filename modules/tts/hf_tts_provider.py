"""
Hugging Face TTS Provider for Studio IA
"""

import os
import requests
import json
from typing import List, Optional
from dataclasses import dataclass, field
from enum import Enum
import tempfile
import subprocess
import logging

# Logger
logger = logging.getLogger("studioia.hf_tts")

class TTSEngine(Enum):
    XTTS = "xtts"
    EDGE = "edge"
    PIPER = "piper"
    F5_TTS = "f5_tts"
    HUGGINGFACE = "huggingface"

@dataclass
class VoiceConfig:
    """Voice configuration for TTS"""
    engine: TTSEngine
    voice_id: str
    language: str
    name: str
    gender: str = "neutral"
    sample_rate: int = 22050
    # Engine-specific parameters
    speed: float = 1.0
    pitch: float = 1.0
    volume: float = 1.0
    # Hugging Face specific
    model_id: str = ""
    # F5-TTS specific
    ref_audio: Optional[str] = None
    ref_text: Optional[str] = None
    # XTTS specific
    speaker_wav: Optional[str] = None
    # Piper specific
    model_path: Optional[str] = None
    # Edge specific
    voice_name: Optional[str] = None  # e.g., "fr-FR-DeniseNeural"
    extra_args: dict = field(default_factory=dict)

@dataclass
class TTSResult:
    """Result of TTS synthesis"""
    success: bool
    output_path: Optional[str] = None
    error: Optional[str] = None
    duration_seconds: float = 0.0
    engine_used: Optional[TTSEngine] = None
    voice_used: Optional[str] = None

class HuggingFaceTTSProvider:
    """Hugging Face TTS provider - supports various models"""
    
    def __init__(self, api_key: str = None):
        self.api_key = api_key or os.getenv("HF_API_KEY")
        self.base_url = "https://api-inference.huggingface.co"
        if not self.api_key:
            logger.warning("Hugging Face API key not found. Some features may be limited.")
    
    def get_engine_name(self) -> str:
        return "Hugging Face TTS"
    
    def supports_language(self, language: str) -> bool:
        # Hugging Face supports many languages through various models
        supported = {"fr", "en", "ht", "es", "pt", "it", "de", "pl", "ru", "nl", "cs", "ar", "zh", "ja", "ko", "hu", "tr"}
        return language in supported
    
    def get_available_voices(self, language: str) -> List[VoiceConfig]:
        """Get available voices for a language"""
        voices = []
        
        # Default voices based on language
        if language == "fr":
            voices.append(VoiceConfig(
                engine=TTSEngine.HUGGINGFACE,
                voice_id="tts_models/fr_FR/mai_tts",
                language="fr",
                name="French TTS Model",
                gender="female",
                model_id="tts_models/fr_FR/mai_tts"
            ))
        elif language == "en":
            voices.append(VoiceConfig(
                engine=TTSEngine.HUGGINGFACE,
                voice_id="tts_models/en_UK/splinter_tts",
                language="en",
                name="English TTS Model",
                gender="female",
                model_id="tts_models/en_UK/splinter_tts"
            ))
        elif language == "ht":
            # Haitian Creole specific model (if available)
            voices.append(VoiceConfig(
                engine=TTSEngine.HUGGINGFACE,
                voice_id="tts_models/ht_HT/creole_tts",
                language="ht",
                name="Haitian Creole TTS",
                gender="female",
                model_id="tts_models/ht_HT/creole_tts"
            ))
        
        return voices
    
    def synthesize(self, text: str, voice_config: VoiceConfig, output_path: str) -> TTSResult:
        """
        Synthesize speech from text using Hugging Face API
        """
        try:
            if not self.api_key:
                return TTSResult(
                    success=False,
                    error="Hugging Face API key not configured",
                    engine_used=TTSEngine.HUGGINGFACE,
                )
            
            # Validate text
            if not text or not text.strip():
                return TTSResult(
                    success=False,
                    error="Empty text provided for synthesis",
                    engine_used=TTSEngine.HUGGINGFACE,
                )
            
            # Prepare payload
            payload = {
                "inputs": text,
                "parameters": {
                    "voice": voice_config.voice_id,
                    "language": voice_config.language
                }
            }
            
            # Add model-specific parameters if available
            if voice_config.model_id:
                payload["model"] = voice_config.model_id
            
            # Make API request
            headers = {"Authorization": f"Bearer {self.api_key}"}
            endpoint = "/models/" + (voice_config.model_id or "tts_models/fr_FR/mai_tts")
            
            # For inference API
            response = requests.post(
                f"{self.base_url}{endpoint}",
                headers=headers,
                json=payload,
                timeout=300
            )
            
            if response.status_code == 200:
                # Save audio file
                os.makedirs(os.path.dirname(output_path), exist_ok=True)
                with open(output_path, "wb") as f:
                    f.write(response.content)
                
                # Estimate duration (rough approximation)
                duration = self.estimate_duration(text, voice_config)
                
                return TTSResult(
                    success=True,
                    output_path=output_path,
                    engine_used=TTSEngine.HUGGINGFACE,
                    voice_used=voice_config.voice_id,
                    duration_seconds=duration
                )
            else:
                error_msg = f"Hugging Face API error: {response.status_code} - {response.text}"
                logger.error(error_msg)
                return TTSResult(
                    success=False,
                    error=error_msg,
                    engine_used=TTSEngine.HUGGINGFACE,
                )
                
        except Exception as e:
            error_msg = f"Hugging Face TTS synthesis failed: {str(e)}"
            logger.error(error_msg)
            return TTSResult(
                success=False,
                error=error_msg,
                engine_used=TTSEngine.HUGGINGFACE,
            )
    
    def estimate_duration(self, text: str, voice_config: VoiceConfig) -> float:
        """Estimate audio duration in seconds"""
        words = len(text.split())
        # Rough estimate: ~150 words per minute for normal speech
        # Adjust based on speed parameter
        duration = (words / 150) * 60 / voice_config.speed
        return duration

def get_hf_voice_config(voice_id: str, language: str) -> VoiceConfig:
    """Get Hugging Face voice configuration"""
    # Default fallback
    return VoiceConfig(
        engine=TTSEngine.HUGGINGFACE,
        voice_id=voice_id,
        language=language,
        name=voice_id,
        model_id=""
    )

def get_hf_available_models() -> dict:
    """Get available Hugging Face TTS models"""
    # This would typically be fetched from Hugging Face API
    return {
        "fr": "tts_models/fr_FR/mai_tts",
        "en": "tts_models/en_UK/splinter_tts",
        "ht": "tts_models/ht_HT/creole_tts"
    }
