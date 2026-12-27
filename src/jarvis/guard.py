"""Protezione dalle istruzioni nascoste nei testi scritti da altri: email, inviti, pagine web.

Un modello può farsi convincere da ciò che legge: qui si limita nel codice quello che può fare
dopo averlo letto.
"""

import re
from collections import deque

from jarvis.listening import plain

# Come si chiede di salvare o cancellare qualcosa
SAVING = re.compile(
    r"\b(ricord|memorizz|tieni a mente|appunt|annot|segna|scriv|salva|aggiungi|not[ae]\b"
    r"|dimentic|cancell|elimin|togli|rimuov)",
    re.IGNORECASE,
)


class Guard:
    def __init__(self) -> None:
        self.request = ""  # ultima richiesta dell'utente
        self.from_phone = False  # e se l'ha fatta dal telefono
        self._recent: deque[str] = deque(maxlen=3)
        self.read_outside_text = False  # la conversazione contiene testi scritti da altri
        self.sources: list[dict[str, str]] = []  # pagine trovate per la domanda in corso
        self._links: set[str] = set()  # quelle delle domande precedenti

    def new_request(self, text: str, from_phone: bool = False) -> None:
        self.request, self.from_phone = text, from_phone
        self._recent.append(text)
        self._links |= {source["url"] for source in self.sources}
        self.sources = []

    def forget(self) -> None:
        """La conversazione ricomincia da zero."""
        self.new_request("")
        self._recent.clear()
        self.read_outside_text = False
        self._links.clear()

    def allows_url(self, url: str, host: str) -> bool:
        """Oltre ai siti nominati, le pagine già mostrate come fonti di una ricerca."""
        return url in self._links or self.allows_site(host)

    def allows_saving(self) -> bool:
        """Un testo altrui non deve lasciare istruzioni nella memoria: lo deve chiedere l'utente."""
        return not self.read_outside_text or bool(SAVING.search(self.request))

    def just_asked(self, pattern: str) -> bool:
        """Un testo altrui non deve far agire Jarvis: dev'essere una richiesta recente dell'utente.

        Vale anche nei due messaggi dopo: "a che ora?", "alle tre".
        """
        return not self.read_outside_text or any(
            re.search(pattern, plain(request)) for request in (self.request, *self._recent)
        )

    def allows_site(self, host: str) -> bool:
        """Un indirizzo può portare fuori dei dati: dopo quei testi, solo siti nominati dall'utente.

        Senza sottodomini, che su molti servizi chiunque può registrare.
        """
        if not self.read_outside_text:
            return True
        labels = host.lower().removeprefix("www.").split(".")
        said = re.sub(r"[^a-z0-9]", "", self.request.lower())
        return len(labels) == 2 and len(labels[0]) > 3 and labels[0].replace("-", "") in said
