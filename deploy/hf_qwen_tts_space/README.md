---
title: Studio IA Qwen French Voice
emoji: 🎙️
colorFrom: indigo
colorTo: blue
sdk: gradio
sdk_version: 5.24.0
app_file: app.py
pinned: false
license: apache-2.0
---

# Studio IA — voix Qwen à timbre fixe

Service privé de synthèse vocale Qwen pour Studio IA.

Il utilise les locuteurs prédéfinis de Qwen CustomVoice ainsi que le modèle Base
pour les six références vocales choisies dans Studio IA. Les références se
trouvent dans `voice_refs/` et doivent rester dans ce Space privé. Le modèle Base
utilise uniquement l'empreinte vocale des références (mode x-vector), sans
transcription de référence.

Le Space est destiné à l'API privée de Studio IA. Ne le rendre pas public : les
fichiers de références y sont conservés pour reproduire les voix sélectionnées.
