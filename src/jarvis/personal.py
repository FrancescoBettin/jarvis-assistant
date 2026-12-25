"""I file con cui l'utente cambia Jarvis senza toccare il codice.

Al primo avvio nascono già pronti, con le istruzioni dentro e nessun effetto.
"""

from pathlib import Path

from jarvis.config import DATA_DIR

FILES = {
    "personalita.txt": """\
# Il carattere di Jarvis. Scrivi qui sotto come vuoi che sia: vale dal prossimo avvio.
# Le righe che iniziano con # non contano. Per esempio:
#
# Dammi del lei e chiamami "signore" ogni tanto, non a ogni frase.
# Sii ironico, come un maggiordomo inglese che ne ha viste tante.
""",
    "comandi.txt": """\
# I tuoi comandi: frase = cosa fare. Più cose si separano con un punto e virgola.
# Le righe che iniziano con # non contano. Le modifiche valgono subito.
#
# Si può scrivere:
#   di: una risposta            apri https://un.sito            apri Nome programma
#   apri C:\\una\\cartella        volume 30                       metti in pausa la musica
#   blocca il pc                spegni il pc (chiede conferma)
#
# Per esempio:
# modalità lavoro = apri https://calendar.google.com; apri Outlook; volume 20; di: Buon lavoro.
# buonanotte = metti in pausa la musica; blocca il pc; di: Buonanotte, a domani.
""",
}


def create_personal_files(folder: Path = DATA_DIR) -> None:
    folder.mkdir(exist_ok=True)
    for name, content in FILES.items():
        if not (folder / name).exists():
            (folder / name).write_text(content, encoding="utf-8")
