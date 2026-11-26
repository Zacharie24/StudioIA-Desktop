from modules.shorts.batch_script_parser import parse_short_batch


def test_parse_tagged_short_batch_preserves_pairs():
    result = parse_short_batch("""
[SHORT 1]
TITRE: Prière pour dormir en paix
SCRIPT:
Seigneur, je dépose devant toi les inquiétudes de cette journée et je reçois ta paix.

[SHORT 2]
TITRE: Prière contre l'angoisse
TEXTE:
Père céleste, calme mon cœur et conduis mes pensées dans ta lumière et dans ton repos.
""")
    assert result["ok"]
    assert result["count"] == 2
    assert result["items"][1]["title"] == "Prière contre l'angoisse"
    assert result["items"][1]["script"].startswith("Père céleste")


def test_person_tag_is_metadata_and_not_part_of_spoken_script():
    result = parse_short_batch("""
[SHORT 1]
PERSONNE: @paix_dans_mon_coeur
TITRE: Prière pour retrouver le calme
SCRIPT:
Seigneur, accompagne chaque personne qui cherche le calme et donne-lui la force d'avancer avec confiance.
""")
    assert result["ok"]
    assert result["items"][0]["person"] == "@paix_dans_mon_coeur"
    assert "PERSONNE" not in result["items"][0]["script"]


def test_person_tag_rejects_a_display_name_that_is_not_a_handle():
    result = parse_short_batch("""
[SHORT 1]
PERSONNE: Jean Marie
TITRE: Prière du soir
SCRIPT:
Seigneur, accompagne chaque personne qui cherche le calme et donne-lui la force d'avancer avec confiance.
""")
    assert not result["ok"]
    assert "cible PERSONNE invalide" in result["error"]


def test_parse_numbered_short_batch():
    result = parse_short_batch("""
1. Un matin rempli d'espérance
Voici un texte suffisamment long pour constituer le premier script de notre Short.

2. Retrouver la paix intérieure
Voici un deuxième texte suffisamment long pour être reconnu comme un véritable script.
""")
    assert result["ok"]
    assert result["format"] == "liste numérotée"


def test_rejects_ambiguous_or_incomplete_batch():
    assert not parse_short_batch("Un titre puis quelques mots sans aucune balise.")["ok"]
    result = parse_short_batch("[SHORT 1]\nTITRE: Exemple\nSCRIPT:\ncourt")
    assert not result["ok"]
    assert "trop court" in result["error"]
