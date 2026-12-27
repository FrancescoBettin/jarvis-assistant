# Jarvis

Assistente personale in italiano, senza costi: usa modelli gratuiti. Pannello con reattore arc, voce push-to-talk e chat da terminale.

**[Guardalo e scaricalo dalla sua pagina](https://francescobettin.github.io/jarvis-assistant/)**

## Installazione

| Il tuo computer | Scarica |
| --- | --- |
| Windows 10 o 11, processore Intel o AMD | **[Installa-Jarvis.exe](https://github.com/FrancescoBettin/jarvis-assistant/releases/latest/download/Installa-Jarvis.exe)** |
| Mac con processore Apple (M1 o successivo), macOS 14 o successivo | **[Installa-Jarvis.dmg](https://github.com/FrancescoBettin/jarvis-assistant/releases/latest/download/Installa-Jarvis.dmg)** |

1. Scarica il programma e aprilo. Su Mac, nella finestra che compare fai doppio clic su "Installa Jarvis".
2. La prima volta il sistema avvisa, perché il programma non è firmato: un certificato è a pagamento.
   - **Windows**: "Ulteriori informazioni", poi "Esegui comunque".
   - **Mac**: chiudi l'avviso, apri Impostazioni di Sistema, "Privacy e sicurezza", e in fondo premi "Apri comunque".
3. Premi "Installa" e segui le pagine: dicono cosa fare, dove andare e quale chiave incollare, e provano ogni chiave
   prima di salvarla. Serve almeno quella di Groq o di Gemini, gratuite; il resto si può saltare.
4. Alla fine compare l'icona sulla scrivania e Jarvis si accende. Per svegliarlo: "Svegliati Jarvis".

Servono circa 7 GB liberi. Per aggiornarlo o cambiare qualcosa, scarica di nuovo il programma e riaprilo: chiavi e dati
restano. Per disinstallarlo, spegni Jarvis e cancella la sua cartella e le icone.

### Dal terminale

In alternativa, una riga: scarica Jarvis nella cartella `Jarvis` dell'utente, installa ciò che serve e poi fa le domande
una per volta. Per ogni servizio dice cosa fare, apre la pagina giusta e prova la chiave prima di salvarla.

**Windows** 10 o 11, processore Intel o AMD, in PowerShell:

```powershell
irm https://raw.githubusercontent.com/FrancescoBettin/jarvis-assistant/master/installa.ps1 | iex
```

**Mac** con processore Apple e macOS 14 o successivo, nel Terminale:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/FrancescoBettin/jarvis-assistant/master/installa.sh)"
```

Servono circa 7 GB liberi. Con una scheda NVIDIA capisce la voce con il modello migliore; senza, usa il processore e un
modello più piccolo, che sbaglia di più. La stessa riga, ripetuta, aggiorna Jarvis e lascia stare chiavi e dati.
Per cambiare solo le risposte: `uv run jarvis --configura`.

Su Mac:

- alla prima accensione macOS chiede il microfono per il Terminale, e poi il permesso di comandare le altre app;
- per parlare si tiene premuto Option destro invece di Ctrl destro;
- la musica si comanda solo in Spotify e Musica, e "blocca il PC" spegne lo schermo: se serve la password lo decidono
  le impostazioni di macOS.

## Avvio

Per lavorare sul codice basta [uv](https://docs.astral.sh/uv/), che scarica da solo Python 3.13.

```powershell
uv sync
uv run jarvis --configura   # compila .env, a domande; oppure a mano, da .env.example
uv run jarvis          # pannello e voce
uv run jarvis --voce   # solo voce, senza pannello
uv run jarvis --chat   # chat scritta nel terminale
uv run jarvis --telefono   # collega il telefono, una volta sola
uv run jarvis --google   # collega contatti e calendario Google
```

Il pannello si apre da solo ed è su http://127.0.0.1:8770, raggiungibile solo da questo PC. Mostra
la conversazione, il meteo e lo stato del computer; da lì si può anche scrivere,
cambiare modello, sotto il nome, e spegnere ascolto e voce con le icone in basso. I giorni in alto partono da
oggi, al centro, e scorrono con la rotella o trascinandoli; passandoci sopra si leggono impegni, compleanni e
promemoria; con un clic, lì o sulla data sotto l'orologio, si apre il calendario del mese. Appunti e promemoria si
tolgono con la crocetta che compare passandoci sopra. Si apre a schermo intero (F11 per uscirne).

Dal tasto di accensione, in basso a destra: Chiudi spegne Jarvis ma lascia la schermata, con il
tasto per riaccenderlo; Riavvia lo riaccende rileggendo `.env`; Spegni chiude tutto. Finché è chiuso non
ascolta, non risponde su Telegram e non avvisa dei promemoria.

L'avvio all'accensione lo propone la configurazione. A mano, su Windows: copia il collegamento a Jarvis nella cartella che si apre con Win+R e `shell:startup`. Si
disattiva da Impostazioni, App, Avvio; su Mac, cancellando `~/Library/LaunchAgents/jarvis.avvio.plist`.

Su Windows la posizione la legge Jarvis, senza chiedere: basta che in Impostazioni, Privacy e sicurezza,
sia permessa alle app desktop. Su Mac la dà il browser, che chiede il permesso. Arrotondata a circa un
chilometro, va a [Open-Meteo](https://open-meteo.com) per il meteo e a Nominatim, di OpenStreetMap,
per il nome della città ([regole d'uso](https://operations.osmfoundation.org/policies/nominatim/)).
Ai modelli arriva solo il nome della città, quando si chiede il meteo o dove ci si trova; per il telefono,
anche l'indirizzo e le coordinate (vedi [Telegram](#telegram-agenda-e-posta)). Senza posizione vale
`JARVIS_CITY`.

Si chiama Jarvis dicendo "Svegliati Jarvis", anche con la domanda di seguito. Con "Buongiorno Jarvis" fa anche il
punto della giornata: meteo, impegni, promemoria, email importanti e notizie. Da lì ogni frase è per
lui, finché nessuno parla per 12 secondi o gli si dice "grazie", "basta così" o "vai in attesa". In
alternativa si parla tenendo premuto Ctrl destro. L'ascolto continuo avviene tutto sul PC, le frasi non
rivolte a Jarvis non si salvano né si inviano, e si spegne dal pannello.

Per interromperlo mentre parla basta dire "Jarvis" o "basta", aspettare che taccia e fare la nuova domanda;
oppure un colpetto a Ctrl destro. Per sentire chi gli parla sopra toglie dal microfono la propria voce.

Con "impara la mia voce" chiede tre frasi e poi, a mani libere, risponde solo a chi le ha dette. "Dimentica la
mia voce" lo fa tornare ad ascoltare tutti. È un filtro contro la TV e gli altri in casa, non una serratura:
una registrazione può ingannarlo. L'impronta resta sul PC, in `data/voce.npy`.

La voce gira tutta sul PC, meglio con una GPU NVIDIA: Whisper capisce (senza GPU, un
modello più piccolo su CPU) e Kokoro parla (senza GPU, circa 4 volte più lento). La prima volta scarica circa 2 GB di modelli.

Rispondono i modelli gratuiti di [Groq](https://console.groq.com/keys),
tra cui quelli aperti di OpenAI (gpt-oss), e poi [Gemini](https://aistudio.google.com/apikey) se c'è `JARVIS_GEMINI_KEY`.
Quando risponde Gemini riceve tutta la conversazione, agenda e posta comprese, e nel piano gratuito Google la usa per
migliorare i suoi prodotti: per questo è in fondo alle riserve. Per escluderlo basta lasciare vuota la chiave.
Il modello si cambia dal pannello o, nella chat, con `/modello`; l'elenco è `JARVIS_MODELS` in `.env`.

## Telefono

Una pagina che su Android si installa come un'app: si tocca il reattore e si parla, e la risposta esce dal
telefono. La conversazione è la stessa del PC, che dev'essere acceso con Jarvis avviato.

Il collegamento passa da [Tailscale](https://tailscale.com/download), una rete privata tra i propri dispositivi,
gratuita per uso personale: funziona anche fuori casa, senza aprire porte verso internet.

Lo prepara il programma di installazione, alla pagina "Telefono", o `uv run jarvis --configura`: apre le pagine giuste e
poi manda su Telegram i link per il telefono; il programma mostra anche i codici da inquadrare. A mano:

1. Installa Tailscale su PC e telefono, con lo stesso account.
2. Sul PC: `uv run jarvis --telefono`. Se manca la connessione sicura si apre la pagina di Tailscale per attivarla;
   poi mostra l'indirizzo, che resta valido anche dopo un riavvio. Il nome del PC finisce in un registro pubblico:
   meglio sceglierne uno anonimo, come `jarvis`, nella [console](https://login.tailscale.com/admin/machines).
3. Sul telefono apri l'indirizzo in Chrome, o in Safari su iPhone, e scegli "Aggiungi a schermata Home".

Entra solo l'account Tailscale del PC (`phone.py`). Dal telefono non si comandano microfono e casse del PC, ma
"apri un sito" lo apre sul PC. Per scollegarlo: `tailscale serve reset`.

## Personalizzazione

- **Nome, colore e riquadri**: `JARVIS_NAME`, `JARVIS_COLOR` e `JARVIS_WIDGETS` nel `.env`.
- **Carattere**: si scrive a parole in `data/personalita.txt`, e vale dal prossimo avvio.
- **Comandi propri**: in `data/comandi.txt`, una riga per comando, per esempio
  `modalità lavoro = apri https://calendar.google.com; volume 20; di: Buon lavoro.` Valgono subito.

## Comandi per il PC

"Apri Spotify", "volume al 30", "metti in pausa", "prossima canzone", "che ore sono", "blocca il PC": rispondono
all'istante, senza passare da un modello. Chiudere un programma, spegnere e riavviare chiedono prima conferma, ed è
il codice ad aspettare il sì, non il modello.

## Memoria, appunti, promemoria e ricerca

- **Memoria**: "ricordati che sono allergico alle noci". Vale per sempre e in ogni conversazione; salva solo ciò che
  gli si chiede di ricordare, o che propone lui e gli si conferma. "Dimentica che..." lo cancella.
- **Appunti**: "appunta: chiamare l'idraulico", "cosa avevo scritto sull'idraulico?".
- **Promemoria**: "ricordami tra dieci minuti...", "ogni lunedì alle nove...". Li dice dal PC e li manda su Telegram.
  Se a quell'ora il PC era spento, arrivano appena Jarvis si riaccende.
- **Ricerca sul web**: "che novità ci sono su...?". Le fonti compaiono sotto la risposta. La fa Groq, quindi serve
  `JARVIS_GROQ_KEY`; la domanda arriva a Groq e al suo motore di ricerca.
- **Finestre**: "apri YouTube e cerca concerti jazz", "cerca cuffie su Amazon". I risultati compaiono in una finestra
  del pannello, che si trascina, si allarga dall'angolo e si sovrappone alle altre; i video di YouTube si guardano lì.
  "Vai a..." apre il sito vero nel browser. Dal telefono arrivano i link. Li trova la ricerca di Groq, non quella del
  sito: serve `JARVIS_GROQ_KEY`, e i risultati possono essere diversi.
- **Schede**: anche posta, agenda, calendario, mappa del telefono e percorso sono finestre: "apri la posta", "mostrami
  l'agenda". A voce si comandano tutte: "apri il secondo", "chiudi YouTube", "chiudi la finestra", "chiudi tutto".
- **Notizie**: "che notizie ci sono?". Vengono dai feed RSS in `JARVIS_NEWS`, di base l'ANSA.
- **Ragionamenti**: "ragionaci bene: ...". Ci pensa in sottofondo, anche per qualche minuto, e
  intanto si può parlare d'altro. Alla fine dice la conclusione; l'analisi completa è nel pannello, su Telegram e in
  `data/ragionamenti/`.

Memoria e appunti sono file di testo in `data/` (`memoria.md`, `appunti.md`), da leggere e correggere anche a mano: una
voce per riga, che comincia con `- `. La cartella resta fuori da git, quindi va inclusa nei propri backup.

## Telegram, agenda e posta

Facoltativi: ciascuno si accende compilando le sue righe nel `.env`, dove è spiegato come ottenerle.

- **Telegram**: scrivi o manda vocali al tuo bot da ovunque, a PC acceso. Risponde solo alla tua chat, e
  ai vocali anche a voce. "Mandamelo su Telegram" ti invia un testo sul telefono.
- **Dov'è il telefono**: "dov'è il mio telefono?", "fammelo vedere sulla mappa" (si apre Google Maps sul PC). Nella chat con il
  bot: graffetta, Posizione, Condividi posizione in tempo reale, meglio se senza scadenza. Vale anche per il meteo. Il
  riquadro Telefono lo segue su una mappa, che con un clic si ingrandisce: a OpenStreetMap, che la disegna, il PC
  chiede la zona intorno al telefono. Se
  la condivisione finisce, Jarvis dice l'ultima posizione e di quando è. Passa dai server di Telegram; l'ultima resta
  in `data/telefono.json`, e solo quando la si chiede va, precisa, a Nominatim per l'indirizzo, che arriva al modello.
- **Percorsi**: "che strada faccio per andare all'Arena di Verona?", "guidami verso casa". Dal PC si apre una scheda con
  la mappa e le indicazioni; dal telefono, o da Telegram, arriva su Telegram il link che avvia Google Maps. Per "casa"
  serve l'indirizzo: "ricordati che abito in via...". Partenza e arrivo vanno a Nominatim e a
  [Valhalla](https://github.com/valhalla/valhalla), sul server gratuito di FOSSGIS, che non conosce il traffico.
- **Agenda**: impegni da uno o più calendari iCal, a voce e nel pannello. "Apri l'agenda" mostra i prossimi trenta giorni
  con i dettagli e la strada per arrivarci; con Google Calendar da lì si segnano e si tolgono.
- **Google Calendar**: "segna dentista martedì alle 15", "togli il dentista di martedì". Ripete cosa sta per fare e
  aspetta il sì. Scrive sul primo calendario in `JARVIS_CALENDARS` o, se non ce ne sono, su quello principale. Gli
  inviti e gli impegni che si ripetono si fanno da Google.
- **Avvisi**: mezz'ora prima degli impegni, e per i compleanni la sera prima e il giorno stesso. Li dice dal PC, tra le
  8 e le 22, e li manda su Telegram. L'anticipo si cambia con `JARVIS_NOTICES`.
- **Rubrica**: "che numero ha Anna?", "chi compie gli anni questo mese?". I compleanni sono anche nell'agenda, nel
  punto della giornata, in un riquadro e segnati in oro sui giorni del mese.
- **Posta**: "ci sono email importanti?". Ogni 15 minuti valuta quelle nuove e avvisa, nel pannello e su
  Telegram, solo per quelle che contano; nel pannello le ultime quattro restano tre giorni, anche dopo un riavvio.
  "Apri la posta" apre la finestra con tutte le ultime, la ricerca, il testo e il riassunto; per rispondere si passa a
  Gmail. Non segna come letto, non risponde e non cancella.

### Collegare Google

Google dà contatti e calendario solo a un'applicazione registrata: la si registra a proprio nome, gratis e una volta sola, dalla
[console di Google Cloud](https://console.cloud.google.com). I nomi delle voci possono cambiare un po'.

1. Crea un progetto, per esempio "Jarvis", e attiva la
   [People API](https://console.cloud.google.com/apis/library/people.googleapis.com) e la
   [Google Calendar API](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com).
2. In [Google Auth Platform](https://console.cloud.google.com/auth/overview) compila nome ed email, e come pubblico
   scegli "Esterno".
3. In "Pubblico" premi "Pubblica app". Se resta "In fase di test", aggiungiti agli utenti di test: il collegamento
   scade ogni sette giorni, e si rinnova premendo "Ricollega" accanto alla spia di Google nel pannello.
4. In "Client" crea un client di tipo "App desktop" e copia ID e secret in `JARVIS_GOOGLE_ID` e `JARVIS_GOOGLE_SECRET`.
5. `uv run jarvis --google`, dai il consenso nel browser e riavvia Jarvis. Google avvisa che l'app non è verificata: è
   la tua, si prosegue da "Avanzate".

Il permesso resta in `data/google.json`: legge i contatti, e legge e scrive gli impegni dei soli calendari propri. Si revoca da
[Connessioni dell'account Google](https://myaccount.google.com/connections).

Agenda, rubrica e posta passano dai modelli che rispondono: Groq o Gemini. Email, inviti e pagine web possono
contenere istruzioni nascoste: per questo la posta è in sola lettura, il calendario
cambia solo dopo un tuo sì, chi valuta la posta e chi cerca sul
web non hanno altri tool e, dopo averle lette, Jarvis apre soltanto siti nominati da te o le fonti che ti ha
mostrato, e salva solo se lo chiedi tu (`guard.py`).

## Sviluppo

```powershell
uv run pytest
uv run ruff check
uv run ruff format
```

## Struttura

- `brain.py`: conversazione, scelta del modello e riserva. Produce eventi, non conosce l'interfaccia.
- `openai_chat.py`: modelli compatibili con le Chat Completions di OpenAI (Groq).
- `places.py`: località e posizione dell'utente.
- `tools.py`: i tool che il modello può chiamare.
- `toolkit.py`: il decoratore `@tool`.
- `cli.py`: avvio e chat da terminale.
- `panel.py`: server del pannello, solo locale. La pagina è in `web/`.
  `web/calendar.js` è il calendario, `web/map.js` la mappa del telefono e `web/route.js` i percorsi, con
  [Leaflet](https://leafletjs.com) 1.9.4 in `web/vendor/`.
- `phone.py`: server della pagina per il telefono, dietro Tailscale.
- `voice.py`: conversazione a voce, con interruzione. Produce eventi per terminale e pannello.
- `listening.py`: ascolto a mani libere, "Svegliati Jarvis" e congedi.
- `echo.py`: toglie dal microfono la voce di Jarvis.
- `voiceprint.py`: riconosce la voce dell'utente.
- `commands.py`, `pc.py`, `mac.py`: comandi istantanei e controllo del computer.
- `personal.py`: i file con cui l'utente cambia Jarvis.
- `speech.py`: Whisper e Kokoro.
- `audio.py`: microfono e altoparlanti.
- `audio_format.py`: audio compresso da e verso il telefono.
- `services.py`: servizi collegati e lavoro in sottofondo.
- `telegram.py`, `agenda.py`, `mail.py`: i singoli servizi.
- `google.py`, `contacts.py`, `google_calendar.py`: collegamento all'account Google, rubrica e calendario.
- `routes.py`: percorsi, nel pannello o come link per il telefono.
- `phone_position.py`: dov'è il telefono, dalla posizione condivisa su Telegram.
- `notices.py`: avvisi per impegni e compleanni.
- `notebook.py`, `reminders.py`, `search.py`: memoria e appunti, promemoria, ricerca sul web.
- `news.py`, `briefing.py`: notizie e punto della giornata.
- `reasoning.py`: i ragionamenti in sottofondo.
- `guard.py`: limiti dopo aver letto testi scritti da altri.
- `config.py`: impostazioni da `.env`.
- `wizard.py`: la configurazione guidata. `installa.ps1` e `installa.sh` preparano tutto e la avviano.
- `installer/`: il programma di installazione, con le stesse prove delle chiavi. Per crearlo:
  `uv run --no-project --python 3.13 --with pyinstaller==6.22.3 installer/build.py`.

## Roadmap

1. Chat testuale con tool (fatto)
2. Voce push-to-talk, con speech-to-text e text-to-speech locali (fatto)
3. Pannello (fatto)
4. Wake word "Svegliati Jarvis" e conversazione a mani libere (fatto)
5. Telegram, agenda e posta in sola lettura (fatto)
6. App per il telefono (fatto)
7. Memoria, appunti, promemoria e ricerca web (fatto)
8. Personalizzazione (fatto)
9. Pronuncia di orari, prezzi e date, controllo del microfono (fatto)
10. Comandi istantanei e controllo del PC, con conferma (fatto)
11. Interruzione a voce e riconoscimento di chi parla (fatto)
12. Ragionamenti in sottofondo, notizie e memoria proposta (fatto)
13. Rubrica Google e compleanni (fatto)
14. Scrittura sul calendario, avvisi e Google da ricollegare con un clic (fatto)
15. Calendario nel pannello e riquadri che si toccano (fatto)
16. Installer per Windows e Mac, con configurazione guidata (fatto; su Mac ancora da provare)
17. Posizione da Windows senza permessi, e del telefono da Telegram (fatto)
18. Mappa del telefono e percorsi nel pannello, link al navigatore sul telefono (fatto)
19. Finestre mobili nel pannello, con YouTube e le ricerche nei siti (fatto)
20. Effetto 3D, che segue il mouse sul PC e l'inclinazione del telefono, e reattore a sfera di energia (fatto)

## Crediti

La voce si riconosce con [WeSpeaker ResNet34-LM](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM),
licenza CC BY 4.0. Alcune idee vengono da Jarvis di Andrea Buzzatti (MIT) e da OpenUltron (Apache 2.0).

## Licenza

[MIT](LICENSE).
