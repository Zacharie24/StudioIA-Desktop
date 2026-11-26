# -*- coding: utf-8 -*-
"""
architectures.py — Les 15 architectures de prière de la Prayer Generation Engine.

Chaque architecture définit la « forme » que va prendre une prière longue :
son objectif spirituel, les aspects distincts que les chapitres doivent couvrir
(pour que le planner génère des titres UNIQUES et ordonnés), et des styles
d'ouverture / de clôture adaptés.

Pourquoi 15 ? Parce qu'une prière « générique » répète toujours les mêmes
thèmes. Choisir UNE architecture par vidéo (déterministiquement selon le sujet)
garantit que deux prières sur des sujets différents ont des formes différentes,
et que les chapitres d'une même prière avancent dans une logique (ex : du besoin
vers la bénédiction).

Contrat :
    ARCHITECTURES : liste[dict] — ordre stable (l'index sert de graine).
    choisir_architecture(cle) -> dict  (déterministe par hash du sujet)
    architectures_compatibles(type_contenu) -> liste
"""

# Références bibliques volontairement exprimées en THÈMES (et non versets
# précis), pour ne jamais faire fabriquer une référence fausse à l'IA. Les
# thèmes servent de mots-clés à la couche recherche (Wikipedia).

ARCHITECTURES = [
    {
        "id": "adoration",
        "nom": "Adoration et louange",
        "objectif": "Élever Dieu pour ce qu'Il est : sa grandeur, sa sainteté, son amour.",
        "aspects": [
            "la grandeur de Dieu dans la création",
            "la sainteté et la fidélité de Dieu",
            "l'amour et la bonté de Dieu envers nous",
            "le nom de Dieu et sa gloire",
            "l'adoration de tout notre être",
        ],
        "style_ouverture": "une déclaration d'adoration directe adressée à Dieu",
        "style_cloture": "un chant de louange et une bénédiction posée sur l'auditeur",
        "thematique": "louange",
    },
    {
        "id": "confession",
        "nom": "Confession et repentir",
        "objectif": "Reconnaître ses fautes, recevoir le pardon et la purification.",
        "aspects": [
            "la reconnaissance honnête de nos fautes",
            "la demande de pardon et de purification",
            "la miséricorde et la grâce de Dieu",
            "l'humilité et le changement de cœur",
            "la joie du pardon reçu",
        ],
        "style_ouverture": "une confession sincère et directe à Dieu",
        "style_cloture": "une déclaration de pardon reçu et une bénédiction de paix",
        "thematique": "repentir",
    },
    {
        "id": "intercession",
        "nom": "Intercession pour les autres",
        "objectif": "Porter devant Dieu les besoins des autres : familles, proches, monde.",
        "aspects": [
            "les familles et les proches",
            "les malades et les affligés",
            "les perdus et ceux qui ne connaissent pas Dieu",
            "les dirigeants et la société",
            "les églises et la mission",
        ],
        "style_ouverture": "se présenter devant Dieu comme porte-parole de ceux qui souffrent",
        "style_cloture": "une bénédiction déposée sur tous ceux pour qui l'on a prié",
        "thematique": "intercession",
    },
    {
        "id": "petition",
        "nom": "Pétition personnelle",
        "objectif": "Demander à Dieu ce dont nous avons besoin : secours, sagesse, force.",
        "aspects": [
            "le secours dans nos difficultés",
            "la sagesse pour nos décisions",
            "la force pour nos combats",
            "les besoins matériels et spirituels",
            "la persévérance dans la demande",
        ],
        "style_ouverture": "une demande humble et confiante adressée à Dieu",
        "style_cloture": "une remise de toutes choses entre les mains de Dieu",
        "thematique": "demande",
    },
    {
        "id": "action_de_grace",
        "nom": "Action de grâce",
        "objectif": "Rendre grâce à Dieu pour ses bienfaits passés et présents.",
        "aspects": [
            "la gratitude pour la vie et la création",
            "la gratitude pour la protection reçue",
            "la gratitude pour les relations et les bienfaits",
            "la gratitude dans les épreuves",
            "la gratitude qui devient louange",
        ],
        "style_ouverture": "un merci sincère et spontané montant du cœur",
        "style_cloture": "une bénédiction de gratitude et de joie",
        "thematique": "remerciement",
    },
    {
        "id": "combat_spirituel",
        "nom": "Combat spirituel",
        "objectif": "Se tenir dans la force de Dieu contre le mal, la peur, le doute.",
        "aspects": [
            "la peur et l'angoisse",
            "les pensées négatives et le doute",
            "les liens et les oppressions",
            "l'armure de Dieu et sa puissance",
            "la victoire et la délivrance",
        ],
        "style_ouverture": "une déclaration d'autorité spirituelle ferme et confiante",
        "style_cloture": "une proclamation de victoire et une bénédiction de paix",
        "thematique": "combat",
    },
    {
        "id": "abandon",
        "nom": "Abandon et confiance",
        "objectif": "Se remettre entièrement entre les mains de Dieu, dans la confiance.",
        "aspects": [
            "la remise de notre volonté à Dieu",
            "la confiance en son plan même sans comprendre",
            "lâcher prise sur nos inquiétudes",
            "la paix qui naît de la confiance",
            "l'attente active de sa réponse",
        ],
        "style_ouverture": "un acte de remise totale entre les mains de Dieu",
        "style_cloture": "une bénédiction de paix et de confiance renouvelée",
        "thematique": "confiance",
    },
    {
        "id": "consolation",
        "nom": "Consolation dans la souffrance",
        "objectif": "Porter la douleur et le deuil devant Dieu, recevoir sa consolation.",
        "aspects": [
            "la douleur et la perte",
            "la solitude et l'abandon ressenti",
            "la présence de Dieu dans la nuit",
            "l'espérance qui relève",
            "la consolation à transmettre aux autres",
        ],
        "style_ouverture": "une parole douce et compatissante pour les cœurs brisés",
        "style_cloture": "une bénédiction de consolation et d'espérance",
        "thematique": "souffrance",
    },
    {
        "id": "protection",
        "nom": "Protection et abri",
        "objectif": "Demander la protection de Dieu pour soi et pour les siens, jour et nuit.",
        "aspects": [
            "la protection pendant le jour",
            "la protection pendant la nuit",
            "la protection contre les dangers et les mauvaises rencontres",
            "la protection du foyer et de la famille",
            "la protection de l'esprit et du cœur",
        ],
        "style_ouverture": "une invocation d'abri sous les ailes de Dieu",
        "style_cloture": "une bénédiction de protection déposée sur le foyer",
        "thematique": "protection",
    },
    {
        "id": "restauration",
        "nom": "Restauration et guérison",
        "objectif": "Demander la restauration du cœur, du corps et des relations.",
        "aspects": [
            "la restauration du cœur blessé",
            "la guérison du corps et de l'âme",
            "la restauration des relations brisées",
            "la restauration de la joie et de l'espérance",
            "la reconstruction de la foi ébranlée",
        ],
        "style_ouverture": "une demande de restauration douce et persévérante",
        "style_cloture": "une bénédiction de guérison et de vie nouvelle",
        "thematique": "guérison",
    },
    {
        "id": "foi",
        "nom": "Croissance de la foi",
        "objectif": "Demander une foi plus grande, plus ferme, plus vivante.",
        "aspects": [
            "une foi qui voit l'invisible",
            "une foi qui tient dans l'épreuve",
            "une foi qui obéit",
            "une foi qui grandit par la Parole",
            "une foi qui porte du fruit",
        ],
        "style_ouverture": "un acte de foi déclaré devant Dieu",
        "style_cloture": "une bénédiction de foi affermie",
        "thematique": "foi",
    },
    {
        "id": "esperance",
        "nom": "Espérance et renouveau",
        "objectif": "Recevoir de Dieu une espérance vivante qui fait relever la tête.",
        "aspects": [
            "l'espérance quand tout semble perdu",
            "l'espérance en un avenir nouveau",
            "l'espérance qui change le regard",
            "l'espérance fondée sur les promesses de Dieu",
            "l'espérance qui se transmet",
        ],
        "style_ouverture": "une déclaration d'espérance levée vers Dieu",
        "style_cloture": "une bénédiction d'espérance et d'avenir",
        "thematique": "espérance",
    },
    {
        "id": "consecration",
        "nom": "Consécration et sainteté",
        "objectif": "Se consacrer à Dieu, vivre une vie qui Lui plaît.",
        "aspects": [
            "la consécration de notre vie à Dieu",
            "la pureté du cœur et des pensées",
            "la mise à l'écart de ce qui souille",
            "marcher dans ses voies chaque jour",
            "porter du fruit de justice",
        ],
        "style_ouverture": "un acte de consécration solennelle devant Dieu",
        "style_cloture": "une bénédiction de sainteté et de grâce",
        "thematique": "sainteté",
    },
    {
        "id": "communion",
        "nom": "Intimité avec Dieu",
        "objectif": "Désirer et cultiver la présence intime de Dieu, sa proximité.",
        "aspects": [
            "le désir de sa présence",
            "écouter sa voix dans le silence",
            "se reposer dans sa présence",
            "le feu de son amour dans le cœur",
            "marcher avec lui chaque jour",
        ],
        "style_ouverture": "une invitation à la présence de Dieu, douce et recueillie",
        "style_cloture": "une bénédiction de présence et d'intimité renouvelée",
        "thematique": "présence",
    },
    {
        "id": "celebration",
        "nom": "Célébration des œuvres de Dieu",
        "objectif": "Se réjouir et célébrer ce que Dieu a fait, fait et fera.",
        "aspects": [
            "la joie de la délivrance vécue",
            "la célébration des bienfaits reçus",
            "la joie d'être enfant de Dieu",
            "la fête de sa fidélité à travers les âges",
            "la célébration de l'espérance de son retour",
        ],
        "style_ouverture": "une exclamation de joie qui éclate vers Dieu",
        "style_cloture": "une bénédiction de joie et de fête",
        "thematique": "joie",
    },
]


def choisir_architecture(cle):
    """
    Choisit UNE architecture de façon DÉTERMINISTE selon une clé (sujet).
    Même sujet -> même architecture (cohérence entre chapitres et reprises) ;
    deux sujets différents -> presque toujours des architectures différentes.

    Returns:
        dict: l'architecture choisie
    """
    if not cle:
        return ARCHITECTURES[0]
    try:
        import hashlib
        h = int(hashlib.md5(cle.encode("utf-8")).hexdigest()[:8], 16)
        return ARCHITECTURES[h % len(ARCHITECTURES)]
    except Exception:
        return ARCHITECTURES[0]


def architecture_par_id(arch_id):
    """Retourne l'architecture par son id, ou None."""
    for a in ARCHITECTURES:
        if a["id"] == arch_id:
            return a
    return None


def architectures_compatibles(type_contenu="priere"):
    """
    Architectures pertinentes selon le type de contenu.
    (Aujourd'hui les 15 concernent la prière ; on garde la porte ouverte
    pour storytelling/general en filtrant par thematique si besoin.)
    """
    if type_contenu and type_contenu != "priere":
        return ARCHITECTURES  # réutilisation générale possible
    return ARCHITECTURES


def liste_ids():
    return [a["id"] for a in ARCHITECTURES]
