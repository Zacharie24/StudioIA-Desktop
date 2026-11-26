"""
CreoleQualityChecker - 10 Criteria Quality Assessment for Haitian Creole
Evaluates naturalness, grammar, syntax, vocabulary, oral fluidity, coherence,
French/English influence detection, repetitions, and artificial phrases.
"""

from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import re
from modules.brain.language_engine import HaitianCreoleProcessor


class QualityLevel(Enum):
    EXCELLENT = "excellent"      # 90-100
    GOOD = "good"                # 75-89
    ACCEPTABLE = "acceptable"    # 60-74
    POOR = "poor"                # 40-59
    CRITICAL = "critical"        # 0-39


@dataclass
class CriterionResult:
    """Result for a single quality criterion"""
    name: str
    score: int                    # 0-100
    level: QualityLevel
    details: str
    suggestions: List[str] = field(default_factory=list)
    examples_found: List[str] = field(default_factory=list)


@dataclass
class QualityReport:
    """Complete quality assessment report"""
    overall_score: int
    overall_level: QualityLevel
    criteria: Dict[str, CriterionResult]
    passed_threshold: bool
    summary: str
    recommendations: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "overall_score": self.overall_score,
            "overall_level": self.overall_level.value,
            "criteria": {k: {
                "name": v.name,
                "score": v.score,
                "level": v.level.value,
                "details": v.details,
                "suggestions": v.suggestions,
                "examples_found": v.examples_found,
            } for k, v in self.criteria.items()},
            "passed_threshold": self.passed_threshold,
            "summary": self.summary,
            "recommendations": self.recommendations,
        }


class CreoleQualityChecker:
    """
    10-Criteria Quality Checker for Haitian Creole content.

    Criteria:
    1. naturalness          - Son naturel, pas traduit
    2. grammar              - Grammaire créole correcte
    3. syntax               - Syntaxe créole (pas calque français)
    4. vocabulary           - Vocabulaire créole authentique
    5. oral_fluidity        - Fluidité à l'oral (pour TTS)
    6. coherence            - Cohérence globale
    7. french_influence     - Détection influence française excessive
    8. english_influence    - Détection influence anglaise
    9. repetitions          - Répétitions artificielles
    10. artificial_phrases  - Phrases toutes faites / artificielles
    """

    CRITERIA_NAMES = [
        "naturalness",
        "grammar",
        "syntax",
        "vocabulary",
        "oral_fluidity",
        "coherence",
        "french_influence",
        "english_influence",
        "repetitions",
        "artificial_phrases",
    ]

    # Threshold for auto-accept (configurable)
    DEFAULT_THRESHOLD = 75

    # French patterns that indicate literal translation (calques)
    FRENCH_CALQUES = [
        (r"\bfaire\s+(?:une?\s+)?prière\b", "fè lapriyè"),
        (r"\bdonner\s+(?:une?\s+)?grâce\b", "bay gras"),
        (r"\bavoir\s+(?:une?\s+)?foi\b", "gen fwa"),
        (r"\bfaire\s+(?:une?\s+)?protection\b", "fè pwoteksyon"),
        (r"\bdonner\s+(?:une?\s+)?amour\b", "bay lanmou"),
        (r"\bavoir\s+(?:une?\s+)?espérance\b", "gen lespwa"),
        (r"\bêtre\s+sauvé\b", "sove"),
        (r"\bpar\s+la\s+grâce\s+de\b", "paske gras"),
        (r"\ben\s+nom\s+de\b", "non"),
        (r"\bgrâce\s+à\b", "gras a"),
        (r"\bà\s+cause\s+de\b", "pou kouza"),
        (r"\ben\s+raison\s+de\b", "pou rezon"),
        (r"\bsans\s+doute\b", "san dout"),
        (r"\b bien\s+sûr\b", "byen sur"),
        (r"\bc'est\s+à\s+dire\b", "se a di"),
        (r"\bpar\s+exemple\b", "pou egzanp"),
        (r"\bqui\s+est\b", "ki ye"),
        (r"\bce\s+qui\b", "sa ki"),
        (r"\bce\s+que\b", "sa ke"),
    ]

    # English patterns that indicate literal translation
    ENGLISH_CALQUES = [
        (r"\bmake\s+prayer\b", "fè lapriyè"),
        (r"\bgive\s+grace\b", "bay gras"),
        (r"\bhave\s+faith\b", "gen fwa"),
        (r"\bmake\s+protection\b", "fè pwoteksyon"),
        (r"\bgive\s+love\b", "bay lanmou"),
        (r"\bhave\s+hope\b", "gen lespwa"),
        (r"\bbe\s+saved\b", "sove"),
        (r"\bin\s+the\s+name\s+of\b", "non"),
        (r"\bby\s+grace\b", "paske gras"),
        (r"\bfor\s+example\b", "pou egzanp"),
        (r"\bthat\s+is\b", "se sa"),
        (r"\bwithout\s+doubt\b", "san dout"),
        (r"\bof\s+course\b", "byen sur"),
    ]

    # Authentic Creole vocabulary (sample - would be expanded)
    AUTHENTIC_CREOLE_VOCAB = {
        "Bondye", "Seyè", "lapriyè", "benediksyon", "pwoteje", "pwoteksyon",
        "lanmou", "renmen", "fwa", "kwè", "lespwa", "atann", "lapè", "gras",
        "merisi", "padon", "peche", "sove", "lasante", "sen", "sent", "zanj",
        "dyab", "lanfè", "paradi", "syel", "tè", "monn", "lavi", "lamò",
        "viv", "mouri", "nesans", "fèt", "manman", "papa", "timoun", "fanmi",
        "frè", "sè", "zanmi", "kay", "pòt", "fenèt", "kabann", "tab", "chèz",
        "manje", "bwè", "dòmi", "reveye", "travay", "lajan", "achte", "vann",
        "bay", "pran", "mete", "ouvri", "fèmen", "antre", "soti", "ale",
        "vini", "rete", "pati", "arive", "tann", "ekoute", "gade", "pale",
        "di", "tande", "konprann", "konnen", "aprann", "anseye", "ekri",
        "li", "liv", "lekòl", "met", "eleve", "klas", "leçon", "devwa",
        "gzamen", "reisi", "echek", "ganye", "pèdi", "jwe", "chante",
        "danse", "mizik", "chanson", "enstriman", "tanbou", "gitan", "piano",
        "vwa", "fèt", "seremoni", "maryaj", "antèman", "batèm", "kominyon",
        "konesans", "mes", "prèt", "pastè", "legliz", "tanp", "otel",
        "kwa", "bib", "evangjil", "psalm", "pvèb", "sajès", "konsèy",
    }

    # Creole grammar markers that should be present
    CREOLE_GRAMMAR_MARKERS = [
        r"\bap\b",        # progressive
        r"\bte\b",        # past
        r"\bpral\b",      # future
        r"\bkonn\b",      # habitual
        r"\bpa\b",        # negation
        r"\beske\b",      # question
        r"\bla\b",        # definite article (post-nominal)
        r"\byon\b",       # indefinite article
    ]

    # Artificial/repetitive phrase patterns
    ARTIFICIAL_PHRASES = [
        r"\b(?:jour\s+après\s+jour|chaque\s+jour|tous\s+les\s+jours)\b",
        r"\b(?:nuit\s+après\s+nuit|chaque\s+nuit|toutes\s+les\s+nuits)\b",
        r"\b(?:sans\s+arrêt|sans\s+cesse|continuellement|perpétuellement)\b",
        r"\b(?:pour\s+toujours|à\s+jamais|éternellement)\b",
        r"\b(?:très\s+très|trop\s+trop|beaucoup\s+beaucoup)\b",
        r"\b(?:petit\s+à\s+petit|peu\s+à\s+peu|graduellement)\b",
        r"\b(?:maintenant\s+et\s+toujours|désormais\s+et\s+à\s+jamais)\b",
    ]

    def __init__(self, threshold: int = DEFAULT_THRESHOLD):
        self.threshold = threshold
        self.processor = HaitianCreoleProcessor()

    def check(self, text: str) -> QualityReport:
        """Run all 10 criteria checks and return comprehensive report"""
        if not text or not text.strip():
            return QualityReport(
                overall_score=0,
                overall_level=QualityLevel.CRITICAL,
                criteria={},
                passed_threshold=False,
                summary="Texte vide",
                recommendations=["Fournir du texte à analyser"],
            )

        criteria_results = {}

        # Run all 10 criteria
        criteria_results["naturalness"] = self._check_naturalness(text)
        criteria_results["grammar"] = self._check_grammar(text)
        criteria_results["syntax"] = self._check_syntax(text)
        criteria_results["vocabulary"] = self._check_vocabulary(text)
        criteria_results["oral_fluidity"] = self._check_oral_fluidity(text)
        criteria_results["coherence"] = self._check_coherence(text)
        criteria_results["french_influence"] = self._check_french_influence(text)
        criteria_results["english_influence"] = self._check_english_influence(text)
        criteria_results["repetitions"] = self._check_repetitions(text)
        criteria_results["artificial_phrases"] = self._check_artificial_phrases(text)

        # Calculate overall score (weighted average)
        weights = {
            "naturalness": 1.5,
            "grammar": 1.2,
            "syntax": 1.2,
            "vocabulary": 1.3,
            "oral_fluidity": 1.2,
            "coherence": 1.0,
            "french_influence": 1.0,
            "english_influence": 0.8,
            "repetitions": 0.8,
            "artificial_phrases": 0.8,
        }

        total_weight = sum(weights.values())
        weighted_sum = sum(
            criteria_results[k].score * weights.get(k, 1.0)
            for k in criteria_results
        )
        overall_score = int(weighted_sum / total_weight)

        overall_level = self._score_to_level(overall_score)
        passed = overall_score >= self.threshold

        # Generate summary and recommendations
        summary = self._generate_summary(overall_score, overall_level, criteria_results)
        recommendations = self._generate_recommendations(criteria_results)

        return QualityReport(
            overall_score=overall_score,
            overall_level=overall_level,
            criteria=criteria_results,
            passed_threshold=passed,
            summary=summary,
            recommendations=recommendations,
        )

    def _score_to_level(self, score: int) -> QualityLevel:
        if score >= 90:
            return QualityLevel.EXCELLENT
        elif score >= 75:
            return QualityLevel.GOOD
        elif score >= 60:
            return QualityLevel.ACCEPTABLE
        elif score >= 40:
            return QualityLevel.POOR
        else:
            return QualityLevel.CRITICAL

    def _check_naturalness(self, text: str) -> CriterionResult:
        """
        1. NATURALNESS - Does it sound like natural spoken Creole?
        Checks for: flow, idiomatic expressions, natural word order
        """
        score = 100
        details = []
        suggestions = []
        examples = []

        # Check for French-like word order (SVO but with French prepositions)
        french_prepositions = ["de la", "du", "des", "au", "aux", "dans le", "sur le", "pour le"]
        for prep in french_prepositions:
            if prep in text.lower():
                score -= 5
                examples.append(f"Préposition française: '{prep}'")
                suggestions.append(f"Remplacer '{prep}' par équivalent créole")

        # Check for natural Creole connectors
        creole_connectors = ["e", "men", "konsa", "poutèt", "si", "lè", "pendan"]
        found_connectors = sum(1 for c in creole_connectors if f" {c} " in f" {text} ")
        if found_connectors < 2:
            score -= 10
            details.append("Peu de connecteurs créoles naturels trouvés")
            suggestions.append("Utiliser plus de connecteurs: e, men, konsa, poutèt...")

        # Check sentence variety
        sentences = re.split(r'[.!?]+', text)
        sentences = [s.strip() for s in sentences if s.strip()]
        if len(sentences) > 1:
            lengths = [len(s.split()) for s in sentences]
            avg_len = sum(lengths) / len(lengths)
            if avg_len > 25:
                score -= 10
                details.append(f"Phrases trop longues (moyenne: {avg_len:.1f} mots)")
                suggestions.append("Raccourcir les phrases pour fluidité orale")

        score = max(0, score)
        return CriterionResult(
            name="naturalness",
            score=score,
            level=self._score_to_level(score),
            details="; ".join(details) if details else "Texte sonne naturel",
            suggestions=suggestions,
            examples_found=examples,
        )

    def _check_grammar(self, text: str) -> CriterionResult:
        """
        2. GRAMMAR - Correct Creole grammar?
        Checks for: tense markers, negation, articles, agreement
        """
        score = 100
        details = []
        suggestions = []
        examples = []

        # Check for tense markers (at least some should be present in longer texts)
        words = text.split()
        if len(words) > 20:
            tense_found = sum(1 for m in self.CREOLE_GRAMMAR_MARKERS if re.search(m, text))
            if tense_found == 0:
                score -= 20
                details.append("Aucun marqueur de temps créole détecté (ap, te, pral, konn)")
                suggestions.append("Ajouter marqueurs temporels: ap (présent), te (passé), pral (futur)")

        # Check negation pattern (pa before verb)
        negations_fr = ["ne pas", "n'est pas", "n'ont pas", "ne sont pas"]
        for neg in negations_fr:
            if neg in text.lower():
                score -= 15
                examples.append(f"Négation française: '{neg}'")
                suggestions.append("Utiliser 'pa' avant le verbe: 'm pa konnen' pas 'je ne sais pas'")

        # Check for post-nominal definite article 'la'
        # Pattern: noun + 'la' (e.g., "liv la", "kay la")
        noun_la_pattern = r'\b\w+\s+la\b'
        if not re.search(noun_la_pattern, text) and len(words) > 30:
            score -= 5
            details.append("Article défini post-nominal 'la' peu utilisé")
            suggestions.append("Utiliser 'la' après le nom: 'liv la', 'kay la'")

        score = max(0, score)
        return CriterionResult(
            name="grammar",
            score=score,
            level=self._score_to_level(score),
            details="; ".join(details) if details else "Grammaire créole correcte",
            suggestions=suggestions,
            examples_found=examples,
        )

    def _check_syntax(self, text: str) -> CriterionResult:
        """
        3. SYNTAX - Creole syntax (not French calque)?
        Checks for: word order, question formation, relative clauses
        """
        score = 100
        details = []
        suggestions = []
        examples = []

        # Check for French question patterns
        fr_questions = ["est-ce que", "qu'est-ce que", "qui est-ce qui", "où est-ce que"]
        for q in fr_questions:
            if q in text.lower():
                score -= 15
                examples.append(f"Structure question française: '{q}'")
                suggestions.append("Utiliser 'eske' ou intonation: 'eske ou ale?'")

        # Check for French relative pronouns
        fr_relatives = ["qui ", "que ", "dont ", "où ", "lequel ", "laquelle "]
        for rel in fr_relatives:
            if rel in text.lower():
                score -= 10
                examples.append(f"Relatif français: '{rel.strip()}'")
                suggestions.append("Utiliser 'ki' ou structure créole")

        # Check for French "ce qui/ce que"
        if "ce qui" in text.lower() or "ce que" in text.lower():
            score -= 10
            examples.append("'ce qui/ce que' détecté")
            suggestions.append("Remplacer par 'sa ki' / 'sa ke'")

        # Check for passive voice (rare in Creole)
        passive_patterns = ["est été", "a été", "sont été", "été fait", "été donné"]
        for pat in passive_patterns:
            if pat in text.lower():
                score -= 10
                examples.append(f"Voix passive française: '{pat}'")
                suggestions.append("Utiliser voix active créole")

        score = max(0, score)
        return CriterionResult(
            name="syntax",
            score=score,
            level=self._score_to_level(score),
            details="; ".join(details) if details else "Syntaxe créole correcte",
            suggestions=suggestions,
            examples_found=examples,
        )

    def _check_vocabulary(self, text: str) -> CriterionResult:
        """
        4. VOCABULARY - Authentic Creole vocabulary?
        Checks for: Creole words vs French/English loanwords
        """
        score = 100
        details = []
        suggestions = []
        examples = []

        words = set(re.findall(r'\b\w+\b', text.lower()))
        creole_words = words & self.AUTHENTIC_CREOLE_VOCAB
        french_loanwords = words - self.AUTHENTIC_CREOLE_VOCAB - {"e", "men", "konsa", "poutèt", "si", "lè", "pendan", "paske", "pou", "ak", "oswa", "menm", "tou", "anko", "fòk", "dwe", "kapab", "bezwen", "vle", "gen", "pa", "te", "ap", "pral", "konn", "la", "yon", "sa", "ki", "ke", "mwen", "ou", "li", "nou", "yo"}

        # Filter out very short words and common particles
        french_loanwords = {w for w in french_loanwords if len(w) > 3}

        if len(words) > 0:
            creole_ratio = len(creole_words) / len(words)
            if creole_ratio < 0.3:
                score -= 30
                details.append(f"Ratio vocabulaire créole faible: {creole_ratio:.1%}")
                suggestions.append("Utiliser plus de mots créoles authentiques")
            elif creole_ratio < 0.5:
                score -= 15
                details.append(f"Ratio vocabulaire créole moyen: {creole_ratio:.1%}")
                suggestions.append("Remplacer emprunts français par termes créoles")

        # Check for specific French words that should be Creole
        fr_to_check = {
            "prière": "lapriyè", "bénédiction": "benediksyon", "protection": "pwoteksyon",
            "amour": "lanmou", "foi": "fwa", "espérance": "lespwa", "paix": "lapè",
            "grâce": "gras", "miséricorde": "merisi", "pardon": "padon",
        }
        for fr, ht in fr_to_check.items():
            if fr in text.lower():
                score -= 8
                examples.append(f"Mot français '{fr}' → créole '{ht}'")
                suggestions.append(f"Remplacer '{fr}' par '{ht}'")

        score = max(0, score)
        return CriterionResult(
            name="vocabulary",
            score=score,
            level=self._score_to_level(score),
            details="; ".join(details) if details else "Vocabulaire créole authentique",
            suggestions=suggestions,
            examples_found=examples,
        )

    def _check_oral_fluidity(self, text: str) -> CriterionResult:
        """
        5. ORAL FLUIDITY - Optimized for TTS?
        Checks for: sentence length, pause markers, pronunciation ease
        """
        score = 100
        details = []
        suggestions = []
        examples = []

        sentences = re.split(r'[.!?]+', text)
        sentences = [s.strip() for s in sentences if s.strip()]

        if not sentences:
            return CriterionResult("oral_fluidity", 0, QualityLevel.CRITICAL,
                                   "Aucune phrase", ["Ajouter du contenu"])

        # Check sentence lengths
        long_sentences = [s for s in sentences if len(s.split()) > 20]
        if long_sentences:
            score -= min(20, len(long_sentences) * 5)
            details.append(f"{len(long_sentences)} phrases > 20 mots")
            suggestions.append("Couper phrases longues pour TTS")

        # Check for difficult consonant clusters for TTS
        difficult_clusters = ["tch", "dj", "str", "spl", "scr", "phth", "gn", "mph"]
        for cluster in difficult_clusters:
            if cluster in text.lower():
                score -= 3
                examples.append(f"Cluster difficile: '{cluster}'")
                suggestions.append("Éviter clusters consonantiques complexes")

        # Check for natural pause markers
        pause_count = text.count(",") + text.count(";") + text.count("...")
        if len(sentences) > 5 and pause_count < len(sentences):
            score -= 10
            details.append("Peu de marqueurs de pause pour TTS")
            suggestions.append("Ajouter virgules, points-virgules pour guider TTS")

        score = max(0, score)
        return CriterionResult(
            name="oral_fluidity",
            score=score,
            level=self._score_to_level(score),
            details="; ".join(details) if details else "Bonne fluidité orale",
            suggestions=suggestions,
            examples_found=examples,
        )

    def _check_coherence(self, text: str) -> CriterionResult:
        """
        6. COHERENCE - Global coherence and logical flow?
        Checks for: topic consistency, logical connectors, repetition of key terms
        """
        score = 100
        details = []
        suggestions = []
        examples = []

        sentences = re.split(r'[.!?]+', text)
        sentences = [s.strip() for s in sentences if s.strip()]

        if len(sentences) < 2:
            return CriterionResult("coherence", 80, QualityLevel.GOOD,
                                   "Texte court - cohérence présumée", [])

        # Check for logical connectors between sentences
        connectors = ["men", "konsa", "poutèt", "si", "lè", "pendan", "anvan", "apre"]
        connector_usage = 0
        for i in range(1, len(sentences)):
            for conn in connectors:
                if sentences[i].lower().startswith(conn + " "):
                    connector_usage += 1
                    break

        if connector_usage < len(sentences) * 0.3:
            score -= 15
            details.append("Peu de connecteurs logiques entre phrases")
            suggestions.append("Ajouter connecteurs: men, konsa, poutèt...")

        # Check topic consistency (key terms repeated)
        all_words = []
        for s in sentences:
            all_words.extend(re.findall(r'\b\w{4,}\b', s.lower()))

        from collections import Counter
        word_freq = Counter(all_words)
        key_terms = [w for w, c in word_freq.items() if c >= 2]

        if len(key_terms) == 0 and len(sentences) > 3:
            score -= 10
            details.append("Aucun terme clé répété - possible manque de cohérence")
            suggestions.append("Réutiliser termes principaux pour cohérence")

        score = max(0, score)
        return CriterionResult(
            name="coherence",
            score=score,
            level=self._score_to_level(score),
            details="; ".join(details) if details else "Cohérence globale bonne",
            suggestions=suggestions,
            examples_found=examples,
        )

    def _check_french_influence(self, text: str) -> CriterionResult:
        """
        7. FRENCH INFLUENCE - Excessive French influence (calques)?
        Lower score = MORE French influence detected (bad)
        """
        score = 100
        details = []
        suggestions = []
        examples = []

        text_lower = text.lower()
        french_count = 0

        for pattern, replacement in self.FRENCH_CALQUES:
            matches = list(re.finditer(pattern, text_lower))
            if matches:
                french_count += len(matches)
                for m in matches[:3]:  # Show first 3
                    examples.append(f"Calque français: '{m.group()}' → '{replacement}'")
                suggestions.append(f"Remplacer par '{replacement}'")

        # Check for French words that have Creole equivalents
        fr_words = ["prière", "bénédiction", "protection", "amour", "foi", "espérance",
                    "paix", "grâce", "miséricorde", "pardon", "sauver", "salut",
                    "saint", "ange", "diable", "enfer", "paradis", "ciel", "terre",
                    "monde", "vie", "mort", "naissance", "mère", "père", "enfant",
                    "famille", "frère", "sœur", "ami", "maison", "porte", "fenêtre",
                    "manger", "boire", "dormir", "travailler", "argent", "acheter",
                    "vendre", "donner", "prendre", "ouvrir", "fermer", "aller",
                    "venir", "rester", "partir", "arriver", "attendre", "écouter",
                    "regarder", "parler", "dire", "entendre", "comprendre", "savoir",
                    "apprendre", "écrire", "lire", "livre", "école", "maître", "classe"]
        found_fr = [w for w in fr_words if w in text_lower]
        if found_fr:
            french_count += len(found_fr)
            for w in found_fr[:5]:
                examples.append(f"Mot français: '{w}'")

        # Score based on French influence density
        words_count = len(text.split())
        if words_count > 0:
            french_density = french_count / words_count
            if french_density > 0.15:
                score -= 40
                details.append(f"Forte influence française: {french_density:.1%}")
            elif french_density > 0.08:
                score -= 20
                details.append(f"Influence française modérée: {french_density:.1%}")
            elif french_density > 0.03:
                score -= 10
                details.append(f"Légère influence française: {french_density:.1%}")

        score = max(0, score)
        return CriterionResult(
            name="french_influence",
            score=score,
            level=self._score_to_level(score),
            details="; ".join(details) if details else "Peu d'influence française",
            suggestions=suggestions,
            examples_found=examples,
        )

    def _check_english_influence(self, text: str) -> CriterionResult:
        """
        8. ENGLISH INFLUENCE - Excessive English influence?
        """
        score = 100
        details = []
        suggestions = []
        examples = []

        text_lower = text.lower()
        english_count = 0

        for pattern, replacement in self.ENGLISH_CALQUES:
            matches = list(re.finditer(pattern, text_lower))
            if matches:
                english_count += len(matches)
                for m in matches[:3]:
                    examples.append(f"Calque anglais: '{m.group()}' → '{replacement}'")
                suggestions.append(f"Remplacer par '{replacement}'")

        # Common English words in Creole context
        en_words = ["prayer", "blessing", "protection", "love", "faith", "hope",
                    "peace", "grace", "mercy", "forgiveness", "save", "salvation",
                    "holy", "angel", "devil", "hell", "heaven", "sky", "earth",
                    "world", "life", "death", "birth", "mother", "father", "child",
                    "family", "brother", "sister", "friend", "house", "door",
                    "window", "eat", "drink", "sleep", "work", "money", "buy",
                    "sell", "give", "take", "open", "close", "go", "come", "stay",
                    "leave", "arrive", "wait", "listen", "look", "speak", "say",
                    "hear", "understand", "know", "learn", "teach", "write", "read",
                    "book", "school", "teacher", "class", "exam", "pass", "fail"]
        found_en = [w for w in en_words if w in text_lower]
        if found_en:
            english_count += len(found_en)
            for w in found_en[:5]:
                examples.append(f"Mot anglais: '{w}'")

        words_count = len(text.split())
        if words_count > 0:
            english_density = english_count / words_count
            if english_density > 0.1:
                score -= 30
                details.append(f"Influence anglaise détectée: {english_density:.1%}")
            elif english_density > 0.05:
                score -= 15
                details.append(f"Légère influence anglaise: {english_density:.1%}")

        score = max(0, score)
        return CriterionResult(
            name="english_influence",
            score=score,
            level=self._score_to_level(score),
            details="; ".join(details) if details else "Peu d'influence anglaise",
            suggestions=suggestions,
            examples_found=examples,
        )

    def _check_repetitions(self, text: str) -> CriterionResult:
        """
        9. REPETITIONS - Artificial repetitions?
        Checks for: repeated phrases, words, structures
        """
        score = 100
        details = []
        suggestions = []
        examples = []

        words = text.split()
        if len(words) < 10:
            return CriterionResult("repetitions", 85, QualityLevel.GOOD,
                                   "Texte court", [])

        # Check for repeated n-grams (3-grams)
        trigrams = []
        for i in range(len(words) - 2):
            trigram = " ".join(words[i:i+3]).lower()
            trigrams.append(trigram)

        from collections import Counter
        trigram_counts = Counter(trigrams)
        repeated = {k: v for k, v in trigram_counts.items() if v > 1}

        if repeated:
            score -= min(30, len(repeated) * 5)
            for trigram, count in list(repeated.items())[:5]:
                examples.append(f"Répétition ({count}x): '{trigram}'")
            suggestions.append("Varier les formulations, éviter répétitions de 3+ mots")

        # Check for repeated sentence starters
        sentences = re.split(r'[.!?]+', text)
        sentences = [s.strip() for s in sentences if s.strip()]
        starters = [s.split()[0].lower() if s.split() else "" for s in sentences]
        starter_counts = Counter(starters)
        repeated_starters = {k: v for k, v in starter_counts.items() if v > 2 and k}

        if repeated_starters:
            score -= min(20, len(repeated_starters) * 5)
            for starter, count in repeated_starters.items():
                examples.append(f"Début de phrase répété ({count}x): '{starter}'")
            suggestions.append("Varier les débuts de phrase")

        score = max(0, score)
        return CriterionResult(
            name="repetitions",
            score=score,
            level=self._score_to_level(score),
            details="; ".join(details) if details else "Peu de répétitions artificielles",
            suggestions=suggestions,
            examples_found=examples,
        )

    def _check_artificial_phrases(self, text: str) -> CriterionResult:
        """
        10. ARTIFICIAL PHRASES - Clichés, template phrases, filler?
        """
        score = 100
        details = []
        suggestions = []
        examples = []

        text_lower = text.lower()
        artificial_count = 0

        for pattern in self.ARTIFICIAL_PHRASES:
            matches = list(re.finditer(pattern, text_lower))
            if matches:
                artificial_count += len(matches)
                for m in matches[:3]:
                    examples.append(f"Phrase artificielle: '{m.group()}'")
                suggestions.append("Remplacer par formulation naturelle créole")

        # Check for "template-like" patterns
        template_patterns = [
            r"cher\s+\w+,\s*je\s+vous\s+écris",
            r"en\s+conclusion,?\s*",
            r"pour\s+résumer,?\s*",
            r"il\s+est\s+important\s+de\s+noter\s+que",
            r"il\s+faut\s+noter\s+que",
            r"comme\s+mentionné\s+précédemment",
            r"comme\s+dit\s+plus\s+haut",
        ]
        for pat in template_patterns:
            if re.search(pat, text_lower):
                score -= 10
                examples.append(f"Pattern type template: '{pat}'")
                suggestions.append("Éviter formulations toutes faites")

        if artificial_count > 3:
            score -= 20
            details.append(f"{artificial_count} phrases artificielles détectées")
        elif artificial_count > 0:
            score -= 10
            details.append(f"{artificial_count} phrase(s) artificielle(s) détectée(s)")

        score = max(0, score)
        return CriterionResult(
            name="artificial_phrases",
            score=score,
            level=self._score_to_level(score),
            details="; ".join(details) if details else "Pas de phrases artificielles",
            suggestions=suggestions,
            examples_found=examples,
        )

    def _generate_summary(self, score: int, level: QualityLevel,
                          criteria: Dict[str, CriterionResult]) -> str:
        """Generate human-readable summary"""
        weak_criteria = [k for k, v in criteria.items() if v.score < 60]
        strong_criteria = [k for k, v in criteria.items() if v.score >= 80]

        parts = [f"Score global: {score}/100 ({level.value})"]
        if strong_criteria:
            parts.append(f"Points forts: {', '.join(strong_criteria)}")
        if weak_criteria:
            parts.append(f"À améliorer: {', '.join(weak_criteria)}")

        return " | ".join(parts)

    def _generate_recommendations(self, criteria: Dict[str, CriterionResult]) -> List[str]:
        """Generate prioritized recommendations"""
        recommendations = []
        # Sort criteria by score (worst first)
        sorted_criteria = sorted(criteria.items(), key=lambda x: x[1].score)
        for name, result in sorted_criteria[:3]:  # Top 3 worst
            if result.suggestions:
                recommendations.extend(result.suggestions[:2])
        return list(dict.fromkeys(recommendations))[:5]  # Unique, max 5


def quick_check(text: str, threshold: int = 75) -> Tuple[bool, int, str]:
    """
    Quick quality check - returns (passed, score, summary)
    """
    checker = CreoleQualityChecker(threshold)
    report = checker.check(text)
    return report.passed_threshold, report.overall_score, report.summary