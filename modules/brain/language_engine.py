"""
Intelligent Linguistic Engine - Core Module
Supports French, English, and Haitian Creole with modular per-language processors.
Three generation modes: GENERATE_NATIVE, TRANSLATE_ADAPT, USE_AS_IS
NARRATION_ORAL style optimized for TTS.
"""

from enum import Enum
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional, Dict, List, Any
import json


class LanguageMode(Enum):
    """Generation modes for multilingual content"""
    GENERATE_NATIVE = "generate_native"       # Direct generation in target language
    TRANSLATE_ADAPT = "translate_adapt"       # Translate → adapt → naturalize
    USE_AS_IS = "use_as_is"                   # Preserve user text exactly


class LanguageStyle(Enum):
    """Style variants for different use cases"""
    NARRATION_ORAL = "narration_orale"        # Optimized for TTS (short sentences, natural pauses)
    ECRIT = "ecrit"                           # Standard written style
    FORMEL = "formel"                         # Formal/academic
    CONVERSATIONNEL = "conversationnel"       # Casual spoken


class SupportedLanguage(Enum):
    """Supported languages with their codes"""
    FRENCH = "fr"
    ENGLISH = "en"
    HAITIAN_CREOLE = "ht"


@dataclass
class TTSRules:
    """TTS-specific rules for a language"""
    max_sentence_length: int = 20          # Words per sentence for TTS
    pause_markers: List[str] = field(default_factory=lambda: [".", "?", "!", "..."])
    emphasis_markers: List[str] = field(default_factory=lambda: ["*", "_", "**"])
    pronunciation_dict: Dict[str, str] = field(default_factory=dict)  # word -> phonetic
    prosody_rules: Dict[str, Any] = field(default_factory=dict)       # SSML-like rules
    abbreviation_expansions: Dict[str, str] = field(default_factory=dict)


@dataclass
class PronunciationRules:
    """Pronunciation rules for a language"""
    grapheme_to_phoneme: Dict[str, str] = field(default_factory=dict)
    stress_patterns: List[str] = field(default_factory=list)
    liaison_rules: List[str] = field(default_factory=list)
    elision_rules: List[str] = field(default_factory=list)
    nasal_vowels: List[str] = field(default_factory=list)


@dataclass
class GrammarRules:
    """Grammar rules for a language"""
    word_order: str = "SVO"  # Subject-Verb-Object default
    verb_conjugation: Dict[str, Any] = field(default_factory=dict)
    noun_classes: Dict[str, Any] = field(default_factory=dict)
    agreement_rules: List[str] = field(default_factory=list)
    negation_patterns: List[str] = field(default_factory=list)
    question_formation: List[str] = field(default_factory=list)


@dataclass
class VocabularyRules:
    """Vocabulary rules for a language"""
    preferred_terms: Dict[str, str] = field(default_factory=dict)      # canonical -> alternatives
    avoid_terms: List[str] = field(default_factory=list)               # terms to avoid
    false_friends: Dict[str, str] = field(default_factory=dict)        # word -> actual meaning
    register_variants: Dict[str, List[str]] = field(default_factory=dict)  # formal/informal variants
    idioms: Dict[str, str] = field(default_factory=dict)               # idiom -> meaning


@dataclass
class LanguageProcessor(ABC):
    """Abstract base class for per-language processors"""
    LANG_CODE: str = ""

    @abstractmethod
    def generate(self, prompt: str, mode: LanguageMode, style: LanguageStyle, **kwargs) -> str:
        """Generate content in target language"""
        pass

    @abstractmethod
    def translate_adapt(self, source_text: str, source_lang: str, style: LanguageStyle) -> str:
        """Translate and adapt source text to target language naturally"""
        pass

    @abstractmethod
    def naturalize(self, text: str, style: LanguageStyle) -> str:
        """Make text sound natural in target language (remove translation artifacts)"""
        pass

    @abstractmethod
    def get_tts_rules(self) -> TTSRules:
        """Get TTS-specific rules for this language"""
        pass

    @abstractmethod
    def get_pronunciation_rules(self) -> PronunciationRules:
        """Get pronunciation rules for this language"""
        pass

    @abstractmethod
    def get_grammar_rules(self) -> GrammarRules:
        """Get grammar rules for this language"""
        pass

    @abstractmethod
    def get_vocabulary_rules(self) -> VocabularyRules:
        """Get vocabulary rules for this language"""
        pass


@dataclass
class FrenchProcessor(LanguageProcessor):
    """French language processor"""
    LANG_CODE: str = "fr"

    def generate(self, prompt: str, mode: LanguageMode, style: LanguageStyle, **kwargs) -> str:
        # This would call an LLM with French-specific prompts
        # For now, return a placeholder - actual implementation uses LLM
        return f"[GÉNÉRÉ EN FRANÇAIS] {prompt}"

    def translate_adapt(self, source_text: str, source_lang: str, style: LanguageStyle) -> str:
        # French adaptation from other languages
        if source_lang == "en":
            # English -> French adaptation
            return self._adapt_from_english(source_text, style)
        elif source_lang == "ht":
            # Creole -> French adaptation
            return self._adapt_from_creole(source_text, style)
        return source_text

    def naturalize(self, text: str, style: LanguageStyle) -> str:
        # Apply French naturalization rules
        text = self._apply_french_typography(text)
        if style == LanguageStyle.NARRATION_ORAL:
            text = self._optimize_for_tts(text)
        return text

    def get_tts_rules(self) -> TTSRules:
        return TTSRules(
            max_sentence_length=18,
            pause_markers=[".", "?", "!", "...", ";"],
            pronunciation_dict={
                "etc.": "et cetera",
                "M.": "Monsieur",
                "Mme": "Madame",
                "Dr": "Docteur",
                "St": "Saint",
            },
            abbreviation_expansions={
                "p.ex.": "par exemple",
                "c.-à-d.": "c'est-à-dire",
                "n°": "numéro",
            }
        )

    def get_pronunciation_rules(self) -> PronunciationRules:
        return PronunciationRules(
            grapheme_to_phoneme={
                "ou": "u",
                "au": "o",
                "eau": "o",
                "eu": "ø",
                "oi": "wa",
                "ain": "ɛ̃",
                "ein": "ɛ̃",
                "oin": "wɛ̃",
            },
            liaison_rules=["les amis", "des arbres", "vous avez"],
            elision_rules=["l'homme", "j'aime", "c'est"],
            nasal_vowels=["an", "en", "in", "on", "un"],
        )

    def get_grammar_rules(self) -> GrammarRules:
        return GrammarRules(
            word_order="SVO",
            negation_patterns=["ne ... pas", "ne ... plus", "ne ... jamais", "ne ... rien"],
            question_formation=["est-ce que", "inversion", "intonation"],
        )

    def get_vocabulary_rules(self) -> VocabularyRules:
        return VocabularyRules(
            preferred_terms={
                "téléphone": ["portable", "mobile", "smartphone"],
                "ordinateur": ["PC", "mac", "machine"],
            },
            avoid_terms=["truc", "machin", "bidule"],  # too informal
        )

    def _adapt_from_english(self, text: str, style: LanguageStyle) -> str:
        # Placeholder - would use LLM for actual translation+adaptation
        return f"[ADAPTÉ DE L'ANGLAIS] {text}"

    def _adapt_from_creole(self, text: str, style: LanguageStyle) -> str:
        # Placeholder - would use LLM for actual translation+adaptation
        return f"[ADAPTÉ DU CRÉOLE] {text}"

    def _apply_french_typography(self, text: str) -> str:
        # French typography: spaces before punctuation
        import re
        text = re.sub(r'\s+([:;!?])', r' \1', text)
        text = re.sub(r'([«])(\s*)', r'\1', text)
        text = re.sub(r'(\s*)([»])', r'\2', text)
        return text

    def _optimize_for_tts(self, text: str) -> str:
        # Shorten sentences, add pauses for TTS
        import re
        # Split long sentences
        sentences = re.split(r'(?<=[.!?])\s+', text)
        optimized = []
        for sent in sentences:
            words = sent.split()
            if len(words) > 18:
                # Split at commas or conjunctions
                parts = re.split(r'(?<=,)\s+|\s+(et|mais|donc|car|or)\s+', sent)
                optimized.extend([p.strip() for p in parts if p.strip()])
            else:
                optimized.append(sent)
        return " ".join(optimized)


@dataclass
class EnglishProcessor(LanguageProcessor):
    """English language processor"""
    LANG_CODE: str = "en"

    def generate(self, prompt: str, mode: LanguageMode, style: LanguageStyle, **kwargs) -> str:
        return f"[GENERATED IN ENGLISH] {prompt}"

    def translate_adapt(self, source_text: str, source_lang: str, style: LanguageStyle) -> str:
        if source_lang == "fr":
            return self._adapt_from_french(source_text, style)
        elif source_lang == "ht":
            return self._adapt_from_creole(source_text, style)
        return source_text

    def naturalize(self, text: str, style: LanguageStyle) -> str:
        if style == LanguageStyle.NARRATION_ORAL:
            text = self._optimize_for_tts(text)
        return text

    def get_tts_rules(self) -> TTSRules:
        return TTSRules(
            max_sentence_length=20,
            pause_markers=[".", "?", "!", "...", ";", ":"],
            pronunciation_dict={
                "Dr.": "Doctor",
                "Mr.": "Mister",
                "Mrs.": "Missus",
                "etc.": "et cetera",
                "e.g.": "for example",
                "i.e.": "that is",
            },
            abbreviation_expansions={
                "vs.": "versus",
                "approx.": "approximately",
            }
        )

    def get_pronunciation_rules(self) -> PronunciationRules:
        return PronunciationRules(
            grapheme_to_phoneme={
                "th": "θ/ð",
                "sh": "ʃ",
                "ch": "tʃ",
                "ph": "f",
                "gh": "f/∅",
            },
            stress_patterns=["trochaic", "iambic"],
        )

    def get_grammar_rules(self) -> GrammarRules:
        return GrammarRules(
            word_order="SVO",
            negation_patterns=["not", "don't", "doesn't", "didn't", "won't", "can't"],
            question_formation=["do/does/did", "inversion", "wh-questions"],
        )

    def get_vocabulary_rules(self) -> VocabularyRules:
        return VocabularyRules(
            preferred_terms={
                "phone": ["mobile", "cell", "smartphone"],
                "computer": ["PC", "Mac", "laptop"],
            },
            avoid_terms=["stuff", "thingy", "gadget"],
        )

    def _adapt_from_french(self, text: str, style: LanguageStyle) -> str:
        return f"[ADAPTED FROM FRENCH] {text}"

    def _adapt_from_creole(self, text: str, style: LanguageStyle) -> str:
        return f"[ADAPTED FROM CREOLE] {text}"

    def _optimize_for_tts(self, text: str) -> str:
        import re
        sentences = re.split(r'(?<=[.!?])\s+', text)
        optimized = []
        for sent in sentences:
            words = sent.split()
            if len(words) > 20:
                parts = re.split(r'(?<=,)\s+|\s+(and|but|so|because)\s+', sent)
                optimized.extend([p.strip() for p in parts if p.strip()])
            else:
                optimized.append(sent)
        return " ".join(optimized)


@dataclass
class HaitianCreoleProcessor(LanguageProcessor):
    """
    Haitian Creole processor - Natural spoken Creole, NOT literal French translation.
    Uses F5-TTS Haitian voices (IDs 15-19).
    Key principles:
    - No French calques (word-for-word translation from French)
    - Authentic Creole grammar and syntax
    - Oral fluidity for TTS
    - Cultural authenticity
    """
    LANG_CODE: str = "ht"

    # Creole-specific vocabulary mappings (French -> Authentic Creole)
    CREOLE_VOCAB = {
        # Common French calques to avoid
        "prière": "lapriyè",
        "prier": "lapriyè",
        "dieu": "Bondye",
        "seigneur": "Seyè",
        "bénir": "beni",
        "bénédiction": "benediksyon",
        "protéger": "pwoteje",
        "protection": "pwoteksyon",
        "garder": "gade",
        "gardien": "gadyen",
        "amour": "lanmou",
        "aimer": "renmen",
        "foi": "fwa",
        "croire": "kwè",
        "espérance": "lespwa",
        "espérer": "atann",
        "paix": "lapè",
        "grâce": "gras",
        "miséricorde": "merisi",
        "pardon": "padon",
        "péchier": "peche",
        "péché": "peche",
        "sauver": "sove",
        "salut": "lasante",
        "saint": "sen",
        "sainte": "sent",
        "ange": "zanj",
        "diable": "dyab",
        "enfer": "lanfè",
        "paradis": "paradi",
        "ciel": "syel",
        "terre": "tè",
        "monde": "monn",
        "vie": "lavi",
        "mort": "lamò",
        "vivre": "viv",
        "mourir": "mouri",
        "naissance": "nesans",
        "naître": "fèt",
        "mère": "manman",
        "père": "papa",
        "enfant": "timoun",
        "famille": "fanmi",
        "frère": "frè",
        "sœur": "sè",
        "ami": "zanmi",
        "amie": "zanmi",
        "maison": "kay",
        "porte": "pòt",
        "fenêtre": "fenèt",
        "lit": "kabann",
        "table": "tab",
        "chaise": "chèz",
        "manger": "manje",
        "boire": "bwè",
        "dormir": "dòmi",
        "réveiller": "reveye",
        "travailler": "travay",
        "argent": "lajan",
        "acheter": "achte",
        "vendre": "vann",
        "donner": "bay",
        "prendre": "pran",
        "mettre": "mete",
        "ouvrir": "ouvri",
        "fermer": "fèmen",
        "entrer": "antre",
        "sortir": "soti",
        "aller": "ale",
        "venir": "vini",
        "rester": "rete",
        "partir": "pati",
        "arriver": "arive",
        "attendre": "tann",
        "écouter": "ekoute",
        "regarder": "gade",
        "parler": "pale",
        "dire": "di",
        "entendre": "tande",
        "comprendre": "konprann",
        "savoir": "konnen",
        "connaître": "konnen",
        "apprendre": "aprann",
        "enseigner": "anseye",
        "écrire": "ekri",
        "lire": "li",
        "livre": "liv",
        "école": "lekòl",
        "maître": "met",
        "élève": "eleve",
        "classe": "klas",
        "leçon": "leçon",
        "devoir": "devwa",
        "examen": "gzamen",
        "réussir": "reisi",
        "échouer": "echek",
        "gagner": "ganye",
        "perdre": "pèdi",
        "jouer": "jwe",
        "chanter": "chante",
        "danser": "danse",
        "musique": "mizik",
        "chanson": "chanson",
        "instrument": "enstriman",
        "tambour": "tanbou",
        "guitare": "gitan",
        "piano": "piano",
        "voix": "vwa",
        "chanter": "chante",
        "danse": "danse",
        "fête": "fèt",
        "cérémonie": "seremoni",
        "mariage": "maryaj",
        "enterrement": "antèman",
        "baptême": "batèm",
        "communion": "kominyon",
        "confession": "konesans",
        "messe": "mes",
        "prêtre": "prèt",
        "pasteur": "pastè",
        "église": "legliz",
        "temple": "tanp",
        "autel": "otel",
        "croix": "kwa",
        "bible": "bib",
        "évangile": "evanjil",
        "psaume": "psalm",
        "proverbe": "pvèb",
        "sagesse": "sajès",
        "conseil": "konsèy",
        "prière": "lapriyè",
        "bénédiction": "benediksyon",
        "grâce": "gras",
    }

    # Creole grammar patterns (subject-verb-object with specific markers)
    CREOLE_GRAMMAR = {
        "tense_markers": {
            "present": "ap",      # progressive
            "past": "te",         # past
            "future": "pral",     # future
            "habitual": "konn",   # habitual
        },
        "negation": "pa",          # placed before verb
        "question": "eske",        # question marker at start
        "definite_article": "la",  # post-nominal
        "indefinite_article": "yon",
        "possessive": "mwen, ou, li, nou, yo",
    }

    def generate(self, prompt: str, mode: LanguageMode, style: LanguageStyle, **kwargs) -> str:
        # This would call LLM with Creole-specific prompts
        # For now, placeholder - actual implementation uses LLM with Creole system prompt
        return f"[GÉNÉRÉ EN CRÉOLE] {prompt}"

    def translate_adapt(self, source_text: str, source_lang: str, style: LanguageStyle) -> str:
        """Translate and adapt to NATURAL Creole (not literal French translation)"""
        if source_lang == "fr":
            return self._french_to_natural_creole(source_text, style)
        elif source_lang == "en":
            return self._english_to_natural_creole(source_text, style)
        return source_text

    def naturalize(self, text: str, style: LanguageStyle) -> str:
        """Remove French calques and make text sound authentically Creole"""
        text = self._remove_french_calques(text)
        text = self._apply_creole_grammar(text)
        if style == LanguageStyle.NARRATION_ORAL:
            text = self._optimize_for_tts(text)
        return text

    def get_tts_rules(self) -> TTSRules:
        return TTSRules(
            max_sentence_length=15,  # Shorter for Creole TTS
            pause_markers=[".", "?", "!", "...", ",", ";"],
            emphasis_markers=["*", "_"],
            pronunciation_dict={
                # Creole-specific pronunciations for F5-TTS
                "Bondye": "Bondye",
                "Seyè": "Seyè",
                "lapriyè": "lapriyè",
                "benediksyon": "benediksyon",
                "pwoteje": "pwoteje",
                "lanmou": "lanmou",
                "lespwa": "lespwa",
                "lapè": "lapè",
                "kwa": "kwa",
                "bib": "bib",
                "evangjil": "evangjil",
            },
            prosody_rules={
                "sentence_end_pause": 500,      # ms
                "comma_pause": 200,
                "emphasis_boost": 1.2,
                "question_rise": True,
            },
            abbreviation_expansions={
                "etc.": "e tcetera",
                "p.ex.": "pou egzanp",
            }
        )

    def get_pronunciation_rules(self) -> PronunciationRules:
        return PronunciationRules(
            grapheme_to_phoneme={
                "ou": "u",
                "an": "ã",
                "en": "ɛ̃",
                "on": "õ",
                "in": "ĩ",
                "un": "ũ",
                "oi": "wa",
                "ui": "ɥi",
                "ch": "ʃ",
                "j": "ʒ",
                "r": "ɣ",  # Creole R is uvular fricative
            },
            nasal_vowels=["an", "en", "on", "in", "un"],
            stress_patterns=["penultimate"],  # Creole stress typically penultimate
        )

    def get_grammar_rules(self) -> GrammarRules:
        return GrammarRules(
            word_order="SVO",
            verb_conjugation={
                "tense_markers": self.CREOLE_GRAMMAR["tense_markers"],
                "no_person_number_agreement": True,  # Creole verbs don't conjugate for person/number
            },
            negation_patterns=[f"{self.CREOLE_GRAMMAR['negation']} VERB"],
            question_formation=[f"{self.CREOLE_GRAMMAR['question']} SUBJECT VERB"],
        )

    def get_vocabulary_rules(self) -> VocabularyRules:
        return VocabularyRules(
            preferred_terms=self.CREOLE_VOCAB,
            avoid_terms=list(self.CREOLE_VOCAB.keys()),  # Avoid French terms
            false_friends={
                "prière": "lapriyè (pas 'priyè' qui sonne français)",
                "bénédiction": "benediksyon",
                "protection": "pwoteksyon",
            },
            register_variants={
                "formal": ["Bondye", "Seyè", "lapriyè"],
                "informal": ["Bondye", "Mèt", "lapriyè"],
            },
            idioms={
                "mete men nan mains": "prier ensemble",
                "kroke kò": "se prosterner",
                "lave men": "s'en laver les mains (abandonner)",
            }
        )

    def _french_to_natural_creole(self, text: str, style: LanguageStyle) -> str:
        """Convert French text to natural Creole - NOT word-for-word translation"""
        # This would use LLM with specialized Creole prompt
        # For now, apply vocabulary substitutions as demonstration
        result = text
        for fr, ht in self.CREOLE_VOCAB.items():
            import re
            result = re.sub(rf'\b{re.escape(fr)}\b', ht, result, flags=re.IGNORECASE)
        return f"[CRÉOLE NATUREL] {result}"

    def _english_to_natural_creole(self, text: str, style: LanguageStyle) -> str:
        return f"[CRÉOLE NATUREL DEPUIS ANGLAIS] {text}"

    def _remove_french_calques(self, text: str) -> str:
        """Remove French calques (literal translations that sound wrong in Creole)"""
        calques = {
            "faire prière": "fè lapriyè",
            "donner grâce": "bay gras",
            "avoir foi": "gen fwa",
            "faire protection": "fè pwoteksyon",
            "donner amour": "bay lanmou",
            "avoir espérance": "gen lespwa",
            "être sauvé": "sove",
        }
        result = text
        for fr_calque, ht_natural in calques.items():
            import re
            result = re.sub(fr_calque, ht_natural, result, flags=re.IGNORECASE)
        return result

    def _apply_creole_grammar(self, text: str) -> str:
        """Apply Creole grammar patterns"""
        # Add tense markers where appropriate
        # This is simplified - real implementation would be more sophisticated
        return text

    def _optimize_for_tts(self, text: str) -> str:
        """Optimize Creole text for TTS (F5-TTS Haitian voices)"""
        import re
        # Shorter sentences for Creole TTS
        sentences = re.split(r'(?<=[.!?])\s+', text)
        optimized = []
        for sent in sentences:
            words = sent.split()
            if len(words) > 15:
                parts = re.split(r'(?<=,)\s+|\s+(e|men|konsa)\s+', sent)
                optimized.extend([p.strip() for p in parts if p.strip()])
            else:
                optimized.append(sent)
        return " ".join(optimized)


class LanguageEngine:
    """
    Main Language Engine - coordinates language processors and generation modes.
    Entry point for all multilingual text generation.
    """

    def __init__(self, config: Optional[Dict] = None):
        self.config = config or {}
        self.processors: Dict[str, LanguageProcessor] = {
            "fr": FrenchProcessor(),
            "en": EnglishProcessor(),
            "ht": HaitianCreoleProcessor(),
        }
        self.default_mode = LanguageMode(self.config.get("default_mode", "generate_native"))
        self.default_style = LanguageStyle(self.config.get("default_style", "narration_orale"))

    def get_processor(self, lang_code: str) -> LanguageProcessor:
        """Get processor for a language code"""
        if lang_code not in self.processors:
            raise ValueError(f"Unsupported language: {lang_code}. Supported: {list(self.processors.keys())}")
        return self.processors[lang_code]

    def generate(self, prompt: str, language: str,
                 mode: Optional[LanguageMode] = None,
                 style: Optional[LanguageStyle] = None,
                 **kwargs) -> str:
        """Generate content in target language using specified mode and style"""
        processor = self.get_processor(language)
        mode = mode or self.default_mode
        style = style or self.default_style
        return processor.generate(prompt, mode, style, **kwargs)

    def translate_adapt(self, source_text: str, source_lang: str,
                        target_lang: str,
                        style: Optional[LanguageStyle] = None) -> str:
        """Translate and adapt from source to target language"""
        target_processor = self.get_processor(target_lang)
        style = style or self.default_style
        return target_processor.translate_adapt(source_text, source_lang, style)

    def naturalize(self, text: str, language: str,
                   style: Optional[LanguageStyle] = None) -> str:
        """Naturalize text for target language"""
        processor = self.get_processor(language)
        style = style or self.default_style
        return processor.naturalize(text, style)

    def get_tts_rules(self, language: str) -> TTSRules:
        """Get TTS rules for a language"""
        return self.get_processor(language).get_tts_rules()

    def get_all_tts_rules(self) -> Dict[str, TTSRules]:
        """Get TTS rules for all supported languages"""
        return {lang: proc.get_tts_rules() for lang, proc in self.processors.items()}

    def process_text(self, text: str, language: SupportedLanguage,
                     mode: LanguageMode, style: LanguageStyle) -> str:
        """
        Process text through the language pipeline based on mode and style.

        This applies:
        - Mode: GENERATE_NATIVE (generate directly), TRANSLATE_ADAPT (translate+adapt), USE_AS_IS (preserve)
        - Style: NARRATION_ORAL (TTS-optimized), ECRIT, FORMAL, CONVERSATIONNEL

        Args:
            text: Input text to process
            language: Target language
            mode: Generation mode
            style: Output style

        Returns:
            Processed text
        """
        lang_code = language.value
        processor = self.get_processor(lang_code)

        if mode == LanguageMode.USE_AS_IS:
            # Preserve text exactly, only apply style naturalization
            return processor.naturalize(text, style)
        elif mode == LanguageMode.TRANSLATE_ADAPT:
            # Detect source language and translate+adapt
            source_lang = self._detect_language(text)
            return processor.translate_adapt(text, source_lang, style)
        else:  # GENERATE_NATIVE
            # Text is already in target language, apply naturalization
            return processor.naturalize(text, style)

    def naturalize_for_tts(self, text: str, language: SupportedLanguage) -> str:
        """
        Optimize text for TTS synthesis.

        Applies language-specific TTS optimizations:
        - Shorter sentences for natural pauses
        - Pronunciation guides for special terms
        - Break markers for long segments

        Args:
            text: Text to optimize
            language: Target language

        Returns:
            TTS-optimized text
        """
        lang_code = language.value
        processor = self.get_processor(lang_code)

        # Get processor-specific TTS optimization
        if hasattr(processor, '_optimize_for_tts'):
            return processor._optimize_for_tts(text)

        # Default: basic sentence splitting for all languages
        import re
        sentences = re.split(r'(?<=[.!?])\s+', text)
        optimized = []
        for sent in sentences:
            words = sent.split()
            if len(words) > 20:
                # Split at conjunctions and commas
                parts = re.split(r'(?<=,)\s+|\s+(et|mais|ou|car|donc|or|ni|e|men|konsa|poutèt|si)\s+', sent)
                optimized.extend([p.strip() for p in parts if p.strip()])
            else:
                optimized.append(sent)
        return " ".join(optimized)

    def _detect_language(self, text: str) -> str:
        """Simple language detection for translation mode"""
        # Basic heuristic - can be enhanced with langdetect library
        text_lower = text.lower()
        if any(w in text_lower for w in ['the', 'and', 'is', 'to', 'of', 'a', 'in', 'for', 'on', 'with']):
            return 'en'
        elif any(w in text_lower for w in ['le', 'la', 'les', 'et', 'est', 'un', 'une', 'des', 'dans', 'pour', 'avec', 'de', 'du']):
            return 'fr'
        elif any(w in text_lower for w in ['se', 'te', 'ap', 'pral', 'gen', 'yo', 'ou', 'mwen', 'nou', 'li', 'pa', 'eske']):
            return 'ht'
        return 'fr'  # Default to French


# Global engine instance (lazy initialization)
_engine_instance: Optional[LanguageEngine] = None


def get_language_engine(config: Optional[Dict] = None) -> LanguageEngine:
    """Get or create global LanguageEngine instance"""
    global _engine_instance
    if _engine_instance is None:
        _engine_instance = LanguageEngine(config)
    return _engine_instance


def reset_language_engine():
    """Reset global engine instance (for testing)"""
    global _engine_instance
    _engine_instance = None