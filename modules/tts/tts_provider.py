"""
TTSProvider Interface - Abstract base for all TTS engines
Implementations: XTTSProvider, EdgeTTSProvider, PiperTTSProvider, F5TTSProvider
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any
from enum import Enum
import subprocess
import tempfile
import os
from pathlib import Path


class TTSEngine(Enum):
    XTTS = "xtts"
    EDGE = "edge"
    PIPER = "piper"
    F5_TTS = "f5_tts"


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
    # F5-TTS specific
    ref_audio: Optional[str] = None
    ref_text: Optional[str] = None
    # XTTS specific
    speaker_wav: Optional[str] = None
    # Piper specific
    model_path: Optional[str] = None
    # Edge specific
    voice_name: Optional[str] = None  # e.g., "fr-FR-DeniseNeural"
    extra_args: Dict[str, Any] = field(default_factory=dict)


@dataclass
class TTSResult:
    """Result of TTS synthesis"""
    success: bool
    output_path: Optional[str] = None
    error: Optional[str] = None
    duration_seconds: float = 0.0
    engine_used: Optional[TTSEngine] = None
    voice_used: Optional[str] = None


class TTSProvider(ABC):
    """Abstract base class for TTS providers"""

    @property
    @abstractmethod
    def engine(self) -> TTSEngine:
        """Return the engine type"""
        pass

    @abstractmethod
    def synthesize(self, text: str, voice_config: VoiceConfig, output_path: str) -> TTSResult:
        """
        Synthesize speech from text.

        Args:
            text: Text to synthesize
            voice_config: Voice configuration
            output_path: Path to save audio file

        Returns:
            TTSResult with success status and output path
        """
        pass

    @abstractmethod
    def get_available_voices(self, language: str) -> List[VoiceConfig]:
        """Get list of available voices for a language"""
        pass

    @abstractmethod
    def supports_language(self, language: str) -> bool:
        """Check if provider supports a language"""
        pass

    @abstractmethod
    def get_engine_name(self) -> str:
        """Get human-readable engine name"""
        pass

    def validate_config(self, voice_config: VoiceConfig) -> bool:
        """Validate voice configuration before synthesis"""
        return voice_config.engine == self.engine

    def preprocess_text(self, text: str, voice_config: VoiceConfig) -> str:
        """Preprocess text before synthesis (override in subclasses)"""
        return text

    def estimate_duration(self, text: str, voice_config: VoiceConfig) -> float:
        """Estimate audio duration in seconds (rough approximation)"""
        words = len(text.split())
        # Rough estimate: ~150 words per minute for normal speech
        return (words / 150) * 60 / voice_config.speed


class XTTSProvider(TTSProvider):
    """XTTS v2 provider - supports multiple languages"""

    @property
    def engine(self) -> TTSEngine:
        return TTSEngine.XTTS

    def get_engine_name(self) -> str:
        return "XTTS v2"

    def supports_language(self, language: str) -> bool:
        # XTTS supports many languages
        supported = {"fr", "en", "es", "pt", "it", "de", "pl", "ru", "nl", "cs", "ar", "zh", "ja", "ko", "hu", "tr"}
        return language in supported

    def get_available_voices(self, language: str) -> List[VoiceConfig]:
        # XTTS uses speaker reference files
        voices = []
        # Default voices per language (would be populated from actual speaker files)
        if language == "fr":
            voices.append(VoiceConfig(
                engine=TTSEngine.XTTS,
                voice_id="fr_default",
                language="fr",
                name="French Default",
                gender="female",
                speaker_wav="voices/xtts/fr_female_reference.wav"
            ))
        elif language == "en":
            voices.append(VoiceConfig(
                engine=TTSEngine.XTTS,
                voice_id="en_default",
                language="en",
                name="English Default",
                gender="female",
                speaker_wav="voices/xtts/en_female_reference.wav"
            ))
        # Haitian Creole not natively supported by XTTS
        return voices

    def synthesize(self, text: str, voice_config: VoiceConfig, output_path: str) -> TTSResult:
        try:
            # XTTS inference via Python API or CLI
            # This is a placeholder - actual implementation would use TTS library
            text = self.preprocess_text(text, voice_config)

            # Ensure output directory exists
            os.makedirs(os.path.dirname(output_path), exist_ok=True)

            # Placeholder: would call XTTS model
            # from TTS.api import TTS
            # tts = TTS("tts_models/multilingual/multi-dataset/xtts_v2")
            # tts.tts_to_file(text=text, speaker_wav=voice_config.speaker_wav,
            #                 language=voice_config.language, file_path=output_path)

            # For now, create a dummy file for testing
            with open(output_path, 'wb') as f:
                f.write(b'RIFF')  # WAV header placeholder

            return TTSResult(
                success=True,
                output_path=output_path,
                engine_used=TTSEngine.XTTS,
                voice_used=voice_config.voice_id,
            )
        except Exception as e:
            return TTSResult(
                success=False,
                error=str(e),
                engine_used=TTSEngine.XTTS,
            )


class EdgeTTSProvider(TTSProvider):
    """Microsoft Edge TTS provider - high quality, many languages"""

    @property
    def engine(self) -> TTSEngine:
        return TTSEngine.EDGE

    def get_engine_name(self) -> str:
        return "Microsoft Edge TTS"

    def supports_language(self, language: str) -> bool:
        # Edge TTS supports 100+ languages
        # Haitian Creole not directly supported but can use French voices
        supported = {"fr", "en", "es", "pt", "it", "de", "zh", "ja", "ko", "ar", "hi", "ru", "tr", "pl", "nl", "sv", "da", "no", "fi", "cs", "hu", "ro", "sk", "bg", "hr", "sl", "et", "lv", "lt", "mt", "ga", "cy", "eu", "ca", "gl"}
        return language in supported or language == "ht"  # ht falls back to fr

    def get_available_voices(self, language: str) -> List[VoiceConfig]:
        # Edge TTS voice mapping
        voice_map = {
            "fr": [
                ("fr-FR-DeniseNeural", "Denise", "female"),
                ("fr-FR-HenriNeural", "Henri", "male"),
                ("fr-CA-SylvieNeural", "Sylvie (CA)", "female"),
                ("fr-CA-JeanNeural", "Jean (CA)", "male"),
            ],
            "en": [
                ("en-US-AriaNeural", "Aria (US)", "female"),
                ("en-US-GuyNeural", "Guy (US)", "male"),
                ("en-GB-SoniaNeural", "Sonia (UK)", "female"),
                ("en-GB-RyanNeural", "Ryan (UK)", "male"),
                ("en-AU-NatashaNeural", "Natasha (AU)", "female"),
            ],
            "ht": [  # Haitian Creole - use French voices
                ("fr-FR-DeniseNeural", "Denise (FR for HT)", "female"),
                ("fr-FR-HenriNeural", "Henri (FR for HT)", "male"),
            ],
        }

        voices = []
        for voice_name, display_name, gender in voice_map.get(language, []):
            voices.append(VoiceConfig(
                engine=TTSEngine.EDGE,
                voice_id=voice_name,
                language=language,
                name=display_name,
                gender=gender,
                voice_name=voice_name,
            ))
        return voices

    def synthesize(self, text: str, voice_config: VoiceConfig, output_path: str) -> TTSResult:
        try:
            import edge_tts
            import asyncio

            text = self.preprocess_text(text, voice_config)
            os.makedirs(os.path.dirname(output_path), exist_ok=True)

            async def _synthesize():
                communicate = edge_tts.Communicate(
                    text=text,
                    voice=voice_config.voice_name or voice_config.voice_id,
                    rate=f"{int((voice_config.speed - 1) * 100)}%",
                    volume=f"{int((voice_config.volume - 1) * 100)}%",
                )
                await communicate.save(output_path)

            asyncio.run(_synthesize())

            return TTSResult(
                success=True,
                output_path=output_path,
                engine_used=TTSEngine.EDGE,
                voice_used=voice_config.voice_id,
            )
        except ImportError:
            return TTSResult(
                success=False,
                error="edge-tts not installed. Run: pip install edge-tts",
                engine_used=TTSEngine.EDGE,
            )
        except Exception as e:
            return TTSResult(
                success=False,
                error=str(e),
                engine_used=TTSEngine.EDGE,
            )


class PiperTTSProvider(TTSProvider):
    """Piper TTS provider - fast, local, good quality"""

    @property
    def engine(self) -> TTSEngine:
        return TTSEngine.PIPER

    def get_engine_name(self) -> str:
        return "Piper TTS"

    def supports_language(self, language: str) -> bool:
        # Piper has models for many languages
        supported = {"fr", "en", "es", "de", "it", "pt", "pl", "ru", "nl", "cs", "uk", "hr", "sl", "et", "lv", "lt"}
        return language in supported

    def get_available_voices(self, language: str) -> List[VoiceConfig]:
        # Piper voices are model files
        model_map = {
            "fr": ["fr_FR-siwis-medium", "fr_FR-upmc-medium"],
            "en": ["en_US-lessac-medium", "en_US-libritts_r-medium", "en_GB-northern_english_male-medium"],
        }

        voices = []
        for model in model_map.get(language, []):
            voices.append(VoiceConfig(
                engine=TTSEngine.PIPER,
                voice_id=model,
                language=language,
                name=model.replace("_", " ").replace("-", " ").title(),
                gender="neutral",
                model_path=f"models/piper/{model}.onnx",
            ))
        return voices

    def synthesize(self, text: str, voice_config: VoiceConfig, output_path: str) -> TTSResult:
        try:
            text = self.preprocess_text(text, voice_config)
            os.makedirs(os.path.dirname(output_path), exist_ok=True)

            # Piper CLI
            model_path = voice_config.model_path or f"models/piper/{voice_config.voice_id}.onnx"
            if not os.path.exists(model_path):
                return TTSResult(
                    success=False,
                    error=f"Piper model not found: {model_path}",
                    engine_used=TTSEngine.PIPER,
                )

            cmd = [
                "piper",
                "--model", model_path,
                "--output_file", output_path,
            ]

            # Add speaker ID if multi-speaker model
            if voice_config.extra_args.get("speaker_id") is not None:
                cmd.extend(["--speaker", str(voice_config.extra_args["speaker_id"])])

            # Add length scale (speed)
            if voice_config.speed != 1.0:
                cmd.extend(["--length_scale", str(1.0 / voice_config.speed)])

            # Run with text input
            proc = subprocess.run(
                cmd,
                input=text.encode('utf-8'),
                capture_output=True,
                timeout=60,
            )

            if proc.returncode != 0:
                return TTSResult(
                    success=False,
                    error=f"Piper failed: {proc.stderr.decode()}",
                    engine_used=TTSEngine.PIPER,
                )

            return TTSResult(
                success=True,
                output_path=output_path,
                engine_used=TTSEngine.PIPER,
                voice_used=voice_config.voice_id,
            )
        except FileNotFoundError:
            return TTSResult(
                success=False,
                error="Piper not installed. See: https://github.com/rhasspy/piper",
                engine_used=TTSEngine.PIPER,
            )
        except subprocess.TimeoutExpired:
            return TTSResult(
                success=False,
                error="Piper synthesis timeout",
                engine_used=TTSEngine.PIPER,
            )
        except Exception as e:
            return TTSResult(
                success=False,
                error=str(e),
                engine_used=TTSEngine.PIPER,
            )


class F5TTSProvider(TTSProvider):
    """F5-TTS provider - Haitian Creole voices (IDs 15-19)"""

    @property
    def engine(self) -> TTSEngine:
        return TTSEngine.F5_TTS

    def get_engine_name(self) -> str:
        return "F5-TTS"

    def supports_language(self, language: str) -> bool:
        # F5-TTS with Haitian Creole voices
        return language in {"ht", "fr", "en"}

    def get_available_voices(self, language: str) -> List[VoiceConfig]:
        # F5-TTS Haitian Creole voices (IDs 15-19 from voix_config)
        ht_voices = [
            ("ht_f5_1", "Haitian Creole Voice 1", "female"),
            ("ht_f5_2", "Haitian Creole Voice 2", "male"),
            ("ht_f5_3", "Haitian Creole Voice 3", "female"),
            ("ht_f5_4", "Haitian Creole Voice 4", "male"),
            ("ht_f5_5", "Haitian Creole Voice 5", "female"),
        ]

        voices = []
        if language == "ht":
            for vid, name, gender in ht_voices:
                voices.append(VoiceConfig(
                    engine=TTSEngine.F5_TTS,
                    voice_id=vid,
                    language="ht",
                    name=name,
                    gender=gender,
                    ref_audio=f"voices/f5_tts/{vid}_ref.wav",
                    ref_text=f"voices/f5_tts/{vid}_ref.txt",
                ))
        elif language == "fr":
            voices.append(VoiceConfig(
                engine=TTSEngine.F5_TTS,
                voice_id="fr_f5_1",
                language="fr",
                name="French F5-TTS",
                gender="female",
                ref_audio="voices/f5_tts/fr_ref.wav",
            ))
        elif language == "en":
            voices.append(VoiceConfig(
                engine=TTSEngine.F5_TTS,
                voice_id="en_f5_1",
                language="en",
                name="English F5-TTS",
                gender="male",
                ref_audio="voices/f5_tts/en_ref.wav",
            ))
        return voices

    def synthesize(self, text: str, voice_config: VoiceConfig, output_path: str) -> TTSResult:
        try:
            text = self.preprocess_text(text, voice_config)
            os.makedirs(os.path.dirname(output_path), exist_ok=True)

            # F5-TTS inference script
            # This would call the F5-TTS inference with reference audio/text
            ref_audio = voice_config.ref_audio
            ref_text = voice_config.ref_text

            if not ref_audio or not os.path.exists(ref_audio):
                # Try to find default reference
                default_ref = f"voices/f5_tts/{voice_config.voice_id}_ref.wav"
                if os.path.exists(default_ref):
                    ref_audio = default_ref

            if not ref_audio or not os.path.exists(ref_audio):
                return TTSResult(
                    success=False,
                    error=f"F5-TTS reference audio not found for {voice_config.voice_id}",
                    engine_used=TTSEngine.F5_TTS,
                )

            # Call F5-TTS inference (placeholder - actual implementation varies)
            cmd = [
                "python", "-m", "f5_tts.infer",
                "--text", text,
                "--ref_audio", ref_audio,
                "--output", output_path,
            ]

            if ref_text and os.path.exists(ref_text):
                with open(ref_text, 'r', encoding='utf-8') as f:
                    ref_text_content = f.read().strip()
                cmd.extend(["--ref_text", ref_text_content])

            # Set environment for UTF-8
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"

            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=120,
                env=env,
            )

            if proc.returncode != 0:
                return TTSResult(
                    success=False,
                    error=f"F5-TTS failed: {proc.stderr.decode('utf-8', errors='ignore')}",
                    engine_used=TTSEngine.F5_TTS,
                )

            return TTSResult(
                success=True,
                output_path=output_path,
                engine_used=TTSEngine.F5_TTS,
                voice_used=voice_config.voice_id,
            )
        except FileNotFoundError:
            return TTSResult(
                success=False,
                error="F5-TTS not installed. Check installation.",
                engine_used=TTSEngine.F5_TTS,
            )
        except subprocess.TimeoutExpired:
            return TTSResult(
                success=False,
                error="F5-TTS synthesis timeout",
                engine_used=TTSEngine.F5_TTS,
            )
        except Exception as e:
            return TTSResult(
                success=False,
                error=str(e),
                engine_used=TTSEngine.F5_TTS,
            )


class TTSProviderFactory:
    """Factory for creating TTS providers"""

    _providers: Dict[TTSEngine, TTSProvider] = {}

    @classmethod
    def get_provider(cls, engine: TTSEngine) -> TTSProvider:
        """Get or create provider instance"""
        if engine not in cls._providers:
            if engine == TTSEngine.XTTS:
                cls._providers[engine] = XTTSProvider()
            elif engine == TTSEngine.EDGE:
                cls._providers[engine] = EdgeTTSProvider()
            elif engine == TTSEngine.PIPER:
                cls._providers[engine] = PiperTTSProvider()
            elif engine == TTSEngine.F5_TTS:
                cls._providers[engine] = F5TTSProvider()
            else:
                raise ValueError(f"Unknown TTS engine: {engine}")
        return cls._providers[engine]

    @classmethod
    def get_best_provider(cls, language: str, preferred_engines: List[TTSEngine] = None) -> TTSProvider:
        """Get best available provider for a language"""
        if preferred_engines is None:
            # Default preference order: F5-TTS for Haitian, Edge for others, then Piper, then XTTS
            if language == "ht":
                preferred_engines = [TTSEngine.F5_TTS, TTSEngine.EDGE, TTSEngine.PIPER, TTSEngine.XTTS]
            else:
                preferred_engines = [TTSEngine.EDGE, TTSEngine.PIPER, TTSEngine.XTTS, TTSEngine.F5_TTS]

        for engine in preferred_engines:
            provider = cls.get_provider(engine)
            if provider.supports_language(language):
                return provider

        # Fallback to any provider that supports the language
        for engine in TTSEngine:
            provider = cls.get_provider(engine)
            if provider.supports_language(language):
                return provider

        raise ValueError(f"No TTS provider supports language: {language}")

    @classmethod
    def synthesize_with_fallback(cls, text: str, voice_config: VoiceConfig,
                                  output_path: str,
                                  fallback_engines: List[TTSEngine] = None) -> TTSResult:
        """
        Synthesize with automatic fallback to other engines.
        """
        # Try primary engine
        provider = cls.get_provider(voice_config.engine)
        result = provider.synthesize(text, voice_config, output_path)

        if result.success:
            return result

        # Try fallbacks
        if fallback_engines is None:
            fallback_engines = [e for e in TTSEngine if e != voice_config.engine]

        for engine in fallback_engines:
            provider = cls.get_provider(engine)
            if not provider.supports_language(voice_config.language):
                continue

            # Create compatible voice config for fallback
            fallback_config = cls._adapt_voice_config(voice_config, engine)
            result = provider.synthesize(text, fallback_config, output_path)
            if result.success:
                result.error = f"Primary failed, used fallback: {result.error}"
                return result

        return result  # Return last failure

    @classmethod
    def _adapt_voice_config(cls, config: VoiceConfig, target_engine: TTSEngine) -> VoiceConfig:
        """Adapt voice config for different engine"""
        # Get a default voice for the target engine
        provider = cls.get_provider(target_engine)
        voices = provider.get_available_voices(config.language)
        if voices:
            new_config = voices[0]
            # Preserve some settings
            new_config.speed = config.speed
            new_config.pitch = config.pitch
            new_config.volume = config.volume
            return new_config
        return config


def get_voice_config_from_legacy(voice_id: str, language: str) -> VoiceConfig:
    """Convert legacy voice ID to VoiceConfig"""
    # Map legacy voice IDs to new system
    # This integrates with existing voix_config.py
    from modules.tts.voix_config import VOIX_DISPONIBLES, get_voix_config

    voix = get_voix_config(voice_id)
    if not voix:
        # Default fallback
        return VoiceConfig(
            engine=TTSEngine.EDGE,
            voice_id=voice_id,
            language=language,
            name=voice_id,
        )

    # Determine engine from voice config
    engine_str = voix.get("engine", "edge").lower()
    engine_map = {
        "xtts": TTSEngine.XTTS,
        "edge": TTSEngine.EDGE,
        "piper": TTSEngine.PIPER,
        "f5": TTSEngine.F5_TTS,
        "f5-tts": TTSEngine.F5_TTS,
    }
    engine = engine_map.get(engine_str, TTSEngine.EDGE)

    return VoiceConfig(
        engine=engine,
        voice_id=voice_id,
        language=language,
        name=voix.get("nom", voice_id),
        gender=voix.get("genre", "neutral"),
        speed=voix.get("vitesse", 1.0),
        pitch=voix.get("pitch", 1.0),
        volume=voix.get("volume", 1.0),
        voice_name=voix.get("voice_name"),
        model_path=voix.get("model_path"),
        ref_audio=voix.get("ref_audio"),
        ref_text=voix.get("ref_text"),
    )