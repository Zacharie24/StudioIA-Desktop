import os
import time
import requests
import logging
from pathlib import Path

logger = logging.getLogger("studioia.runpod")

class RunPodManager:
    """
    Gère le cycle de vie des Pods et Endpoints RunPod pour Studio IA.
    But : Automatiser la génération de contenu via Pods interactifs et Endpoints Serverless.
    """
    
    def __init__(self, api_key=None):
        self.api_key = api_key or os.environ.get("RUNPOD_API_KEY")
        self.base_url = "https://api.runpod.io/v2"
        if not self.api_key:
            logger.error("RUNPOD_API_KEY manquante dans l'environnement")
            raise RuntimeError("Clé API RunPod manquante")
            
    def _request(self, method, endpoint, data=None):
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        url = f"{self.base_url}{endpoint}"
        try:
            response = requests.request(method, url, json=data, headers=headers, timeout=60)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Erreur API RunPod {endpoint}: {e}")
            return None

    # --- SECTION PODS INTERACTIFS ---

    def create_temp_pod(self, template_id="SOMETIME_TEMPLATE_ID", gpu_type="3090"):
        """Lance un Pod temporaire pour une session de travail."""
        logger.info(f"Lancement d'un Pod RunPod ({gpu_type})...")
        data = {
            "templateId": template_id,
            "gpuTypeId": gpu_type,
            "count": 1,
            "name": "studioia-temp-worker"
        }
        res = self._request("POST", "/pods", data)
        if res and "id" in res:
            pod_id = res["id"]
            while True:
                status = self._request("GET", f"/pod/{pod_id}")
                if status and status.get("status") == "RUNNING":
                    logger.info(f"Pod {pod_id} opérationnel.")
                    return pod_id
                time.sleep(10)
        return None

    def send_task(self, pod_id, endpoint, payload):
        """Envoie une requête au Pod actif."""
        pod_info = self._request("GET", f"/pod/{pod_id}")
        if not pod_info or "pod_ip" not in pod_info:
            return None
            
        pod_url = f"http://{pod_info['pod_ip']}:{pod_info['pod_port']}{endpoint}"
        try:
            resp = requests.post(pod_url, json=payload, timeout=300)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            logger.error(f"Erreur lors de l'envoi de la tâche au Pod: {e}")
            return None

    def terminate_pod(self, pod_id):
        """Éteint et supprime le Pod pour arrêter la facturation."""
        logger.info(f"Extinction du Pod {pod_id} pour réduire les coûts...")
        res = self._request("DELETE", f"/pod/{pod_id}")
        return res is not None

    # --- SECTION SERVERLESS ENDPOINTS ---

    def generate_serverless(self, endpoint_id, payload, output_path):
        """
        Génère un contenu via un Endpoint Serverless (ex: Vidéo Wan Animate).
        Gère l'envoi, le polling du statut et le téléchargement final.
        """
        logger.info(f"Lancement d'une tâche serverless sur l'endpoint {endpoint_id}...")
        
        endpoint_url = f"/run/async/{endpoint_id}"
        res = self._request("POST", endpoint_url, data=payload)
        
        if not res or "id" not in res:
            logger.error("Échec du lancement du job serverless.")
            return None
            
        job_id = res["id"]
        logger.info(f"Job créé : {job_id}. Attente du résultat...")
        
        while True:
            status_res = self._request("GET", f"/job/{job_id}")
            if not status_res:
                time.sleep(5)
                continue
                
            status = status_res.get("status")
            if status == "COMPLETED":
                logger.info("Job terminé avec succès !")
                output = status_res.get("output")
                if isinstance(output, str) and output.startswith("http"):
                    return self._download_file(output, output_path)
                return output
            elif status == "FAILED":
                logger.error(f"Le job serverless a échoué : {status_res.get('error')}")
                return None
            
            time.sleep(10)

    def _download_file(self, url, destination):
        """Télécharge le résultat final sur le disque local."""
        try:
            resp = requests.get(url, timeout=60)
            resp.raise_for_status()
            with open(destination, "wb") as f:
                f.write(resp.content)
            logger.info(f"Fichier téléchargé avec succès vers {destination}")
            return destination
        except Exception as e:
            logger.error(f"Erreur lors du téléchargement du fichier : {e}")
            return None

    def run_and_clean(self, template_id, endpoint, payload):
        """Cycle complet : Créer -> Exécuter -> Détruire."""
        pod_id = self.create_temp_pod(template_id=template_id)
        if not pod_id:
            return None
            
        try:
            result = self.send_task(pod_id, endpoint, payload)
            return result
        finally:
            self.terminate_pod(pod_id)
