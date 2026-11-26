"""Enveloppe d'erreur pour l'exécution du batch GIMP."""
import os
import traceback

try:
    script = os.environ["STUDIOIA_XCF_BATCH"]
    exec(open(script, encoding="utf-8").read())
except BaseException:
    with open(os.environ["STUDIOIA_XCF_ERROR"], "w", encoding="utf-8") as f:
        f.write(traceback.format_exc())
