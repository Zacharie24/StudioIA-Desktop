"""
Smart Revision System - Interactive revision proposals for LanguageEngine
Shows ORIGINAL vs PROPOSITION, user actions: ACCEPT / REFUSE / MODIFY
Persists user preferences for learning.
"""

from enum import Enum
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Any, Callable, Tuple
import json
import os
from pathlib import Path
from datetime import datetime
from modules.brain.creole_quality import CreoleQualityChecker, QualityReport, CriterionResult


class RevisionAction(Enum):
    ACCEPT = "accept"
    REFUSE = "refuse"
    MODIFY = "modify"


@dataclass
class RevisionProposal:
    """A revision proposal with original and suggested text"""
    id: str
    original_text: str
    proposed_text: str
    language: str
    criteria_scores: Dict[str, int]  # criterion -> score
    criterion_details: Dict[str, str]  # criterion -> detail message
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    context: str = ""  # e.g., "script_generation", "tts_optimization"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> 'RevisionProposal':
        return cls(**data)


@dataclass
class RevisionDecision:
    """User's decision on a revision proposal"""
    proposal_id: str
    action: RevisionAction
    modified_text: Optional[str] = None  # Only if action == MODIFY
    decided_at: str = field(default_factory=lambda: datetime.now().isoformat())
    user_feedback: str = ""  # Optional user comment

    def to_dict(self) -> dict:
        data = asdict(self)
        data['action'] = self.action.value
        return data

    @classmethod
    def from_dict(cls, data: dict) -> 'RevisionDecision':
        """Create from dict, converting action string to enum"""
        if isinstance(data.get('action'), str):
            data['action'] = RevisionAction(data['action'])
        return cls(**data)


@dataclass
class UserPreference:
    """Learned user preference from revision decisions"""
    pattern: str  # e.g., "avoid_french_calque:priere->lapriye"
    language: str
    action: RevisionAction
    count: int = 1
    last_updated: str = field(default_factory=lambda: datetime.now().isoformat())
    example_original: str = ""
    example_proposed: str = ""

    def to_dict(self) -> dict:
        data = asdict(self)
        data['action'] = self.action.value
        return data

    @classmethod
    def from_dict(cls, data: dict) -> 'UserPreference':
        """Create from dict, converting action string to enum"""
        if isinstance(data.get('action'), str):
            data['action'] = RevisionAction(data['action'])
        return cls(**data)


class SmartRevision:
    """
    Smart Revision Engine - proposes revisions based on quality criteria,
    learns from user decisions, and applies preferences automatically.
    """

    def __init__(self, preferences_path: Optional[str] = None):
        self.checker = CreoleQualityChecker()
        self.preferences_path = preferences_path or self._default_preferences_path()
        self.preferences: Dict[str, UserPreference] = {}
        self.pending_proposals: Dict[str, RevisionProposal] = {}
        self.decision_history: List[RevisionDecision] = []
        self._load_preferences()

    def _default_preferences_path(self) -> str:
        """Get default path for preferences storage"""
        # Use project directory or temp
        base = Path.cwd()
        prefs_dir = base / "data" / "preferences"
        prefs_dir.mkdir(parents=True, exist_ok=True)
        return str(prefs_dir / "revision_preferences.json")

    def _load_preferences(self):
        """Load user preferences from disk"""
        try:
            if os.path.exists(self.preferences_path):
                with open(self.preferences_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    prefs = {}
                    for k, v in data.get("preferences", {}).items():
                        prefs[k] = UserPreference.from_dict(v)
                    self.preferences = prefs
                    self.decision_history = [
                        RevisionDecision.from_dict(d) for d in data.get("history", [])
                    ]
        except Exception as e:
            print(f"[SmartRevision] Warning: Could not load preferences: {e}")

    def _save_preferences(self):
        """Save user preferences to disk"""
        try:
            data = {
                "preferences": {k: v.to_dict() for k, v in self.preferences.items()},
                "history": [d.to_dict() for d in self.decision_history],
            }
            with open(self.preferences_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[SmartRevision] Warning: Could not save preferences: {e}")

    def propose_revision(self, original: str, language: str = "ht",
                         context: str = "script_generation",
                         quality_report: Optional[QualityReport] = None) -> RevisionProposal:
        """
        Analyze text and propose revision based on quality criteria.
        Returns a RevisionProposal with original vs proposed text.
        """
        if quality_report is None:
            quality_report = self.checker.check(original)

        # Generate proposed text by applying fixes for low-scoring criteria
        proposed = self._generate_proposal(original, language, quality_report)

        # Extract criteria scores and details
        criteria_scores = {}
        criterion_details = {}
        for name, result in quality_report.criteria.items():
            criteria_scores[name] = result.score
            criterion_details[name] = result.details

        proposal = RevisionProposal(
            id=f"rev_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}",
            original_text=original,
            proposed_text=proposed,
            language=language,
            criteria_scores=criteria_scores,
            criterion_details=criterion_details,
            context=context,
        )

        self.pending_proposals[proposal.id] = proposal
        return proposal

    def _generate_proposal(self, original: str, language: str,
                           report: QualityReport) -> str:
        """Generate proposed revision by fixing identified issues"""
        text = original

        # Apply fixes based on criteria that scored poorly
        for name, result in report.criteria.items():
            if result.score < 70:  # Only fix criteria below threshold
                text = self._apply_criterion_fix(text, name, result, language)

        # Apply learned preferences
        text = self._apply_learned_preferences(text, language)

        return text

    def _apply_criterion_fix(self, text: str, criterion: str,
                             result: CriterionResult, language: str) -> str:
        """Apply specific fix for a criterion"""
        if criterion == "french_influence":
            return self._fix_french_calques(text)
        elif criterion == "vocabulary":
            return self._fix_vocabulary(text, language)
        elif criterion == "syntax":
            return self._fix_syntax(text, language)
        elif criterion == "grammar":
            return self._fix_grammar(text, language)
        elif criterion == "oral_fluidity":
            return self._fix_oral_fluidity(text)
        elif criterion == "repetitions":
            return self._fix_repetitions(text)
        elif criterion == "artificial_phrases":
            return self._fix_artificial_phrases(text)
        return text

    def _fix_french_calques(self, text: str) -> str:
        """Fix French calques using checker's patterns"""
        from modules.brain.creole_quality import CreoleQualityChecker
        checker = CreoleQualityChecker()
        result = text
        for pattern, replacement in checker.FRENCH_CALQUES:
            import re
            result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)
        return result

    def _fix_vocabulary(self, text: str, language: str) -> str:
        """Replace French words with Creole equivalents"""
        if language != "ht":
            return text

        from modules.brain.language_engine import HaitianCreoleProcessor
        processor = HaitianCreoleProcessor()
        result = text
        for fr, ht in processor.CREOLE_VOCAB.items():
            import re
            result = re.sub(rf'\b{re.escape(fr)}\b', ht, result, flags=re.IGNORECASE)
        return result

    def _fix_syntax(self, text: str, language: str) -> str:
        """Fix syntax issues (French-style questions, relatives, passives)"""
        if language != "ht":
            return text

        result = text
        import re

        # Fix French questions
        result = re.sub(r'\best-ce que\b', 'eske', result, flags=re.IGNORECASE)
        result = re.sub(r'\bqu\'est-ce que\b', 'ki sa', result, flags=re.IGNORECASE)
        result = re.sub(r'\bqui est-ce qui\b', 'ki moun', result, flags=re.IGNORECASE)

        # Fix French relatives
        result = re.sub(r'\bce qui\b', 'sa ki', result, flags=re.IGNORECASE)
        result = re.sub(r'\bce que\b', 'sa ke', result, flags=re.IGNORECASE)

        # Fix passive voice (simple cases)
        result = re.sub(r'\ba été\b', 'te', result, flags=re.IGNORECASE)
        result = re.sub(r'\best été\b', 'te ye', result, flags=re.IGNORECASE)

        return result

    def _fix_grammar(self, text: str, language: str) -> str:
        """Fix grammar issues (negation, articles)"""
        if language != "ht":
            return text

        result = text
        import re

        # Fix French negation
        result = re.sub(r'\bne\s+pas\b', 'pa', result, flags=re.IGNORECASE)
        result = re.sub(r"\bn'est\s+pas\b", 'pa', result, flags=re.IGNORECASE)

        return result

    def _fix_oral_fluidity(self, text: str) -> str:
        """Optimize for TTS - shorter sentences, add pauses"""
        import re
        sentences = re.split(r'(?<=[.!?])\s+', text)
        optimized = []

        for sent in sentences:
            words = sent.split()
            if len(words) > 20:
                # Split at conjunctions and commas
                parts = re.split(r'(?<=,)\s+|\s+(e|men|konsa|poutèt|si)\s+', sent)
                optimized.extend([p.strip() for p in parts if p.strip()])
            else:
                optimized.append(sent)

        return " ".join(optimized)

    def _fix_repetitions(self, text: str) -> str:
        """Reduce artificial repetitions"""
        # This is complex - for now just flag it
        # A full implementation would use synonyms and restructuring
        return text

    def _fix_artificial_phrases(self, text: str) -> str:
        """Replace artificial/template phrases with natural ones"""
        from modules.brain.creole_quality import CreoleQualityChecker
        checker = CreoleQualityChecker()

        result = text
        import re

        replacements = {
            r"jour après jour": "chak jou",
            r"nuit après nuit": "chak nwit",
            r"sans arrêt": "san repo",
            r"pour toujours": "pou toujou",
            r"très très": "trè",
            r"petit à petit": "ptit a ptit",
        }

        for pattern, replacement in replacements.items():
            result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)

        return result

    def _apply_learned_preferences(self, text: str, language: str) -> str:
        """Apply user's learned preferences"""
        result = text
        for pref in self.preferences.values():
            if pref.language == language and pref.action == RevisionAction.ACCEPT:
                # Apply the pattern (simplified - would use regex in reality)
                if pref.example_original and pref.example_proposed:
                    result = result.replace(pref.example_original, pref.example_proposed)
        return result

    def decide(self, proposal_id: str, action: RevisionAction,
               modified_text: Optional[str] = None,
               user_feedback: str = "") -> RevisionDecision:
        """
        Record user's decision on a proposal.
        Updates preferences based on decision.
        """
        if proposal_id not in self.pending_proposals:
            raise ValueError(f"Proposal {proposal_id} not found")

        proposal = self.pending_proposals[proposal_id]

        if action == RevisionAction.MODIFY and not modified_text:
            raise ValueError("Modified text required for MODIFY action")

        final_text = modified_text if action == RevisionAction.MODIFY else (
            proposal.proposed_text if action == RevisionAction.ACCEPT else proposal.original_text
        )

        decision = RevisionDecision(
            proposal_id=proposal_id,
            action=action,
            modified_text=modified_text,
            user_feedback=user_feedback,
        )

        self.decision_history.append(decision)
        del self.pending_proposals[proposal_id]

        # Learn from decision
        self._learn_from_decision(proposal, decision, final_text)
        self._save_preferences()

        return decision

    def _learn_from_decision(self, proposal: RevisionProposal,
                             decision: RevisionDecision, final_text: str):
        """Extract and store user preference from decision"""
        if decision.action == RevisionAction.ACCEPT:
            # User liked the proposal - learn the changes
            self._extract_preferences(proposal.original_text, proposal.proposed_text,
                                      proposal.language, RevisionAction.ACCEPT)
        elif decision.action == RevisionAction.MODIFY:
            # User made their own version - learn that
            self._extract_preferences(proposal.original_text, decision.modified_text,
                                      proposal.language, RevisionAction.MODIFY)
        elif decision.action == RevisionAction.REFUSE:
            # User rejected proposal - learn to avoid this type of change
            self._extract_preferences(proposal.original_text, proposal.proposed_text,
                                      proposal.language, RevisionAction.REFUSE)

    def _extract_preferences(self, original: str, proposed: str,
                             language: str, action: RevisionAction):
        """Extract specific preferences from text differences"""
        import difflib

        diff = list(difflib.unified_diff(
            original.splitlines(), proposed.splitlines(), lineterm=''
        ))

        # Simple approach: find word-level changes
        orig_words = original.split()
        prop_words = proposed.split()

        matcher = difflib.SequenceMatcher(None, orig_words, prop_words)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag in ('replace', 'delete', 'insert'):
                orig_segment = " ".join(orig_words[i1:i2])
                prop_segment = " ".join(prop_words[j1:j2])

                if orig_segment and prop_segment and len(orig_segment) > 2:
                    pattern = f"replace:{orig_segment.lower()}->{prop_segment.lower()}"
                    key = f"{language}:{pattern}"

                    if key in self.preferences:
                        self.preferences[key].count += 1
                        self.preferences[key].last_updated = datetime.now().isoformat()
                    else:
                        self.preferences[key] = UserPreference(
                            pattern=pattern,
                            language=language,
                            action=action,
                            example_original=orig_segment,
                            example_proposed=prop_segment,
                        )

    def get_preferences_summary(self) -> Dict[str, Any]:
        """Get summary of learned preferences"""
        by_language = {}
        for pref in self.preferences.values():
            if pref.language not in by_language:
                by_language[pref.language] = {"accept": 0, "refuse": 0, "modify": 0}
            # Handle both enum and string (from JSON serialization)
            action_val = pref.action.value if isinstance(pref.action, RevisionAction) else pref.action
            by_language[pref.language][action_val] += 1

        return {
            "total_preferences": len(self.preferences),
            "by_language": by_language,
            "total_decisions": len(self.decision_history),
            "recent_decisions": len([d for d in self.decision_history
                                     if (datetime.now() - datetime.fromisoformat(d.decided_at)).days < 7]),
        }

    def apply_preferences_automatically(self, text: str, language: str) -> str:
        """Apply learned preferences automatically to new text"""
        return self._apply_learned_preferences(text, language)


class RevisionUI:
    """
    UI helper for presenting revision proposals to users.
    Can be used in CLI, web, or desktop interfaces.
    """

    def __init__(self, smart_revision: SmartRevision):
        self.engine = smart_revision

    def format_proposal(self, proposal: RevisionProposal) -> str:
        """Format proposal for display"""
        lines = [
            f"\n{'='*60}",
            f"RÉVISION PROPOSÉE ({proposal.id})",
            f"{'='*60}",
            f"Langue: {proposal.language} | Contexte: {proposal.context}",
            f"Créé: {proposal.created_at}",
            f"\n--- ORIGINAL ---",
            proposal.original_text,
            f"\n--- PROPOSITION ---",
            proposal.proposed_text,
            f"\n--- CRITÈRES (scores) ---",
        ]

        for crit, score in proposal.criteria_scores.items():
            status = "✓" if score >= 75 else "⚠" if score >= 50 else "✗"
            detail = proposal.criterion_details.get(crit, "")
            lines.append(f"  {status} {crit}: {score}/100 - {detail}")

        lines.append(f"\n{'='*60}")
        lines.append("Actions: [A]ccepter | [R]efuser | [M]odifier")
        return "\n".join(lines)

    def format_diff(self, original: str, proposed: str) -> str:
        """Show word-level diff between original and proposed"""
        import difflib

        orig_words = original.split()
        prop_words = proposed.split()

        matcher = difflib.SequenceMatcher(None, orig_words, prop_words)
        result = []

        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == 'equal':
                result.append(" ".join(orig_words[i1:i2]))
            elif tag == 'replace':
                result.append(f"[-{' '.join(orig_words[i1:i2])}-]")
                result.append(f"[+{' '.join(prop_words[j1:j2])}+]")
            elif tag == 'delete':
                result.append(f"[-{' '.join(orig_words[i1:i2])}-]")
            elif tag == 'insert':
                result.append(f"[+{' '.join(prop_words[j1:j2])}+]")

        return " ".join(result)

    def interactive_cli(self, proposal: RevisionProposal) -> RevisionDecision:
        """Interactive CLI for revision decision"""
        print(self.format_proposal(proposal))
        print(self.format_diff(proposal.original_text, proposal.proposed_text))

        while True:
            choice = input("\nVotre choix (A/R/M) : ").strip().upper()
            if choice == 'A':
                return self.engine.decide(proposal.id, RevisionAction.ACCEPT)
            elif choice == 'R':
                return self.engine.decide(proposal.id, RevisionAction.REFUSE)
            elif choice == 'M':
                modified = input("Texte modifié : ").strip()
                if modified:
                    return self.engine.decide(proposal.id, RevisionAction.MODIFY, modified)
                else:
                    print("Texte vide - veuillez entrer une modification")
            else:
                print("Choix invalide - A (Accepter), R (Refuser), M (Modifier)")


def quick_revise(text: str, language: str = "ht",
                 threshold: int = 75) -> Tuple[str, QualityReport]:
    """
    Quick revision - returns (revised_text, quality_report)
    """
    engine = SmartRevision()
    report = engine.checker.check(text)
    if report.overall_score >= threshold:
        return text, report

    proposal = engine.propose_revision(text, language)
    # Auto-accept if score improved significantly
    new_report = engine.checker.check(proposal.proposed_text)
    if new_report.overall_score > report.overall_score + 10:
        return proposal.proposed_text, new_report

    return text, report


# Need to import Tuple for type hint
from typing import Tuple