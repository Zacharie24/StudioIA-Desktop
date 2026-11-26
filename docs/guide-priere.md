# Guide de prière — StudioIA

Ce guide définit les principes que toute prière générée doit respecter. Il est
injecté automatiquement dans les prompts de génération (vidéos longues et
shorts), et sert aussi de référence pour vérifier ce qui doit être répété ou non.

## Comment prier

- Prie **directement à Dieu**, à la première personne, comme on parle à un Père
  aimant : sincère, simple, sans phrases pompeuses.
- Prie **avec le cœur** : nomme les choses concrètes (la peine, le doute,
  l'attente, la joie, le besoin précis) plutôt que des généralités.
- Style **protestant** : personnel, biblique, **intercessoire** (on prie aussi
  pour les autres, y compris les personnes nommées).

## Ce qu'une prière doit respecter

1. Commencer par s'adresser à Dieu (Seigneur, Père, Dieu, Jésus) avec naturel,
   sans artifices.
2. **Intercéder** : porter devant Dieu les besoins des autres.
3. Apporter de l'**espérance** : celui qui écoute doit finir avec plus de foi et
   de paix.
4. Se terminer par une **bénédiction** ou une note d'espérance.

## Ce qui doit être répété (avec intention)

- L'**Amen**, dit avec conviction.
- La **bénédiction finale** sur celui qui écoute.
- Une **parole de foi ou de réconfort** que celui qui écoute peut répéter dans
  son cœur.

## Ce qui ne doit jamais être répété

- Les **mêmes phrases d'intro** d'une vidéo à l'autre.
- Les formules toutes faites et salutations artificielles :
  « mon cher ami », « chers amis », « bien-aimés »…
- Les **appels à l'action YouTube** (abonne-toi, like, partage, commente).
- Les remerciements génériques qui sonnent faux.

## Formules interdites (supprimées et bloquées)

`mon cher ami`, `chers amis`, `tres cher`, `bien-aime(s)`, `mes bien chers`,
`bonjour cher ami`, `n'oublie pas de t'abonner`, `abonne-toi`, `laisse un like`,
`si tu as aime cette video`, `je te partage une priere`, `voici une priere`,
`aujourd'hui nous allons voir`, `dans cette video`…

## Ouvertures à ne pas recommencer

Le chapitre 1 ne doit pas reprendre ces ouvertures déjà utilisées :

- « Ferme les yeux en cet instant pour recevoir cette bénédiction… »
- « Pose ta main sur ton cœur et respire doucement… Seigneur, nous voici devant toi. »
- « Mon cher ami, aujourd'hui je veux te parler de… »
- « Bonjour et bienvenue sur la chaîne, aujourd'hui nous allons voir… »
- « Bien-aimés frères et sœurs, en ce jour… »

## Prions pour les commentaires (1 vidéo sur 2-3)

Quand une vidéo intègre les commentaires (toutes les 2 à 3 vidéos) :

1. **Demandes réelles** : prier par prénom pour chaque personne et sa demande
   précise (ex. « Jean, toi qui as demandé la guérison de ton fils… »).
2. **Amen** : prier pour ceux qui ont écrit « Amen », qu'ils trouvent ce qu'ils
   cherchent.
3. **Description** : mentionner les @pseudos des commentateurs pour qu'ils
   retrouvent la vidéo, avec le crédit Pexels/Pixabay.

## Référence technique

- `modules/prayer/guide_priere.py` — principes + formules interdites + contre-exemples.
- `modules/youtube_analyzer/comment_analyzer.py` — détection demandes vs Amen.
- `modules/automation/programmation.py` — fréquence + description.
