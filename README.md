# Punti su mappa e Catasto – web app (versione 2.0.2)

Web app che riceve un file **CSV o Excel** con il nome dei punti e le coordinate (latitudine e longitudine WGS84, oppure x e y in metri: UTM, Gauss-Boaga), mostra i punti su una mappa OpenStreetMap con i fogli e le particelle catastali e, per ogni punto, ricava **comune (codice Belfiore), foglio e particella**. I risultati si scaricano come Excel, CSV o mappa HTML.

L'app ha **due schede**, in alto, ognuna con il suo file:

- **Siti candidati** (es. l'elenco Iliad delle proprietà comunali): comune, foglio e particella di ogni candidato, colori per codice sito, particelle in un cerchio intorno a un punto. I candidati sono in ordine alfabetico del nome del punto («Codice Sito»).
- **Impianti esistenti** (es. i pareri ARPAC, una riga per antenna): in più il riepilogo per gestore e per sito, i filtri per gestore, sistema e frequenza, i siti condivisi da più gestori e la segnalazione dei valori anomali. Le righe e i siti sono in ordine alfabetico di indirizzo (la colonna il cui nome contiene «indirizzo», «address» o «ubicazione»; se non c'è, il nome del punto).

L'ordine vale per la tabella dei risultati, i file scaricati, l'elenco dei centri del cerchio e la legenda della mappa. È un ordine «naturale», che non distingue maiuscole e accenti e confronta i numeri per valore (VIA NAPOLI 3 prima di VIA NAPOLI 10); nella tabella si può ordinare diversamente facendo clic sull'intestazione di una colonna.

Passando dall'una all'altra, file, scelte, filtri, cerchio e risultati del Catasto restano come li si è lasciati, senza rielaborare. Sullo smartphone le schede si trovano nel menu laterale; sotto il titolo di ogni scheda c'è anche un collegamento all'altra.

Usa la stessa logica di `mappa_punti_v1.9.ipynb`. Chi la usa ha bisogno solo di un browser.

## Contenuto

| file | a cosa serve |
|---|---|
| `app.py` | interfaccia web (Streamlit) |
| `catasto_punti.py` | lettura dei punti, interrogazione del Catasto, mappa, esportazione |
| `requirements.txt` | librerie Python da installare sul server |
| `.streamlit/config.toml` | impostazioni di Streamlit (dimensione massima dei file, niente statistiche d'uso) |
| `punti_esempio.csv` | file di prova (6 punti a Torre del Greco) |
| `GUIDA_PUBBLICAZIONE.md` | guida alla pubblicazione (Community Cloud e server del dipartimento) |
| `deploy/` | modelli per il server: servizio systemd, configurazioni nginx e Apache |

## Perché serve un server

I servizi del Catasto non autorizzano le chiamate dirette da pagine web di altri siti (non inviano gli header CORS). Una pagina HTML statica potrebbe mostrare la mappa, ma non leggere foglio e particella. Per questo l'app gira su un server Python, che interroga il Catasto al posto del browser.

## Provarla sul proprio computer (serve Python 3.11 o successivo)

```bash
pip install -r requirements.txt
```

```bash
streamlit run app.py
```

Si apre il browser su `http://localhost:8501`.

## Pubblicarla per chi non ha Python

Le istruzioni passo passo sono in **`GUIDA_PUBBLICAZIONE.md`**, per due modalità:

- **Streamlit Community Cloud**: gratuito, con un account GitHub, senza server.
- **Server del dipartimento**: Linux con systemd e nginx o Apache, usando i modelli nella cartella `deploy/`.

## File di ingresso

- CSV con separatore `;`, `,` o tabulazione; la virgola decimale è accettata (`40,7869`). Va bene il CSV salvato da Excel in italiano.
- Oppure Excel (`.xlsx`).
- **Righe di descrizione in testa**: se sopra l'intestazione delle colonne ci sono righe di titolo o di descrizione del file (es. «PARERI POSITIVI ARPAC …», «COMUNE: …»), l'app le salta da sola: cerca, tra le prime 30 righe, la prima in cui riconosce le colonne delle coordinate. Nel riquadro **Colonne usate** si vede quale riga è stata scelta e quali righe sono state ignorate, e la si può cambiare a mano.
- Colonne: una per il nome del punto e due per le coordinate. Vengono riconosciute ignorando maiuscole, accenti, spazi e punteggiatura: per il nome `nome`, `name`, `Codice Sito`, `codice`, `id`, …; per le coordinate `lat`/`Latitudine`, `lon`/`lng`/`Longitudine` e nomi che iniziano così (es. `Latitudine WGS84`), oppure `x`/`Est`/`Easting`/`X UTM` e `y`/`Nord`/`Northing`/`Y UTM`. Nel riquadro **Colonne usate** si possono scegliere a mano. Senza colonna del nome i punti vengono numerati P1, P2, …
- Il file può contenere altre colonne: restano con il loro nome e finiscono nei file scaricati.
- Riquadro **Colonne usate**: il titolo riassume le scelte anche da chiuso e il riquadro resta aperto mentre si cambiano; sotto ogni scelta c'è una verifica (un valore di esempio e quante coordinate sono leggibili); si apre da solo quando c'è qualcosa da controllare (colonne mancanti, coordinate illeggibili, latitudine e longitudine invertite, con un pulsante per scambiarle). Per gli Excel con più fogli si sceglie il foglio, proposto quello in cui si riconoscono le coordinate. Si scelgono anche la riga di intestazione, il tipo di coordinate e, per x e y, il sistema di riferimento, con la posizione del primo punto convertito e quanti punti cadono in Italia. Cambiare nome, colori o descrizione non richiede una nuova elaborazione né nuove interrogazioni al Catasto.
- Latitudine e longitudine in gradi decimali, anche con la virgola o il simbolo ° (`40,7869`, `40.791516°`), oppure in gradi, primi e secondi (`40°47'29.5"N`).
- **Coordinate piane x, y** in metri, anche con la virgola decimale o i punti delle migliaia (`446951,99`, `4.515.028,17`): l'app le converte in latitudine e longitudine WGS84 con la libreria `pyproj`. Sistemi disponibili: UTM fusi 32, 33 e 34 in WGS84/ETRS89 o in ED50, Gauss-Boaga (Monte Mario) fusi Ovest ed Est. Il sistema viene proposto in base ai valori (Gauss-Boaga dalla falsa origine della x, altrimenti il fuso UTM che porta i punti in Italia, in WGS84/ETRS89); il **datum** (WGS84/ETRS89 o ED50) non si può dedurre dai numeri e va controllato: con quello sbagliato i punti si spostano di circa 200 m. Le coordinate convertite compaiono nei file scaricati come «latitudine (WGS84)» e «longitudine (WGS84)»; le colonne x e y restano com'erano.
- Se il file ha sia latitudine e longitudine sia x e y, vengono usate latitudine e longitudine; nel riquadro si può scegliere l'altro tipo.
- L'app avvisa se lat e lon (o x e y) sembrano invertite, con un pulsante per scambiarle, o se ci sono punti fuori dall'Italia.
- **Righe nella stessa posizione** (es. più antenne dello stesso impianto): hanno un solo segnaposto sulla mappa, il Catasto viene interrogato una volta per posizione e il risultato vale per tutte le righe, che restano tutte nei file scaricati.
- Massimo 1000 posizioni diverse per file (`MAX_PUNTI` in `catasto_punti.py`) e 20.000 righe (`MAX_RIGHE`).

## Scheda «Impianti esistenti» (file come quelli ARPAC)

Nella scheda degli impianti esistenti, quando il file ha una colonna del **gestore** (riconosciuta da sola: `Gestore`, `Operatore`, …, oppure scelta nel riquadro **Colonne usate**), l'app tratta ogni riga come un'antenna e ogni posizione come un sito. Nel riquadro compaiono anche le colonne di sistema, frequenza (MHz), altezza (m) e azimut (°), riconosciute da sole e modificabili, con una verifica sotto ciascuna.

- **Filtri** per gestore, sistema e frequenza, sopra i risultati: valgono per la tabella, il riepilogo, il cerchio, la mappa e i file scaricati (che hanno «_filtrato» nel nome).
- **Per gestore**: siti, di cui condivisi con altri gestori, antenne, sistemi, frequenze e altezza mediana; in fondo il totale, in cui ogni sito conta una volta.
- **Per sito**: nomi, descrizione, gestori, antenne, sistemi, frequenze, altezza massima, azimut, comune, foglio e particella e coordinate; prima i siti con più gestori.
- **Valori anomali**: frequenze fuori da 1–100000 MHz, altezze fuori da 0–200 m, azimut fuori da 0–360° o testi non numerici vengono mostrati ed esclusi dai calcoli; restano nel file. Nel file ARPAC di Torre del Greco del 4 dicembre, per esempio, tre righe avevano un'altezza di 14403 m, poi corretta a 14,403 nella versione del 9 dicembre.
- **Download**: riepilogo in Excel (fogli «Gestori» e «Siti») e elenco dei siti in CSV.
- **Mappa**: senza nomi ripetuti i colori seguono il gestore; un sito con antenne di più gestori ha un segnaposto proprio (viola, con l'icona di più persone) nel livello «Condivisi», e il popup elenca i gestori con il numero di righe. Il numero tra parentesi nella legenda è il numero di segnaposti del livello. Filtrando, ogni gestore mantiene il suo colore.

Le scelte di queste colonne e i filtri non richiedono una nuova elaborazione né nuove interrogazioni al Catasto.

**File nella scheda sbagliata.** Se nella scheda dei candidati si carica un file con la colonna del gestore, l'app lo segnala e propone il pulsante «Sposta in «Impianti esistenti»»; se nella scheda degli impianti si carica un file senza colonna del gestore, propone di spostarlo nei «Siti candidati». Il file spostato prende il posto di quello che c'era nell'altra scheda.

## File di uscita

I pulsanti di Excel e CSV sono subito sotto la tabella dei risultati, quello della mappa subito sotto la mappa, quelli delle particelle nel cerchio sotto la loro tabella, che sta sotto la mappa.

- **Excel** e **CSV** (separatore `;`, virgola decimale, per Excel in italiano) con le colonne aggiunte `comune_belfiore`, `foglio`, `allegato`, `sviluppo`, `particella`, `rif_catastale`, `note`.
- **Mappa HTML** interattiva: si apre con qualsiasi browser, senza installare nulla.
- **Particelle nel cerchio** (facoltativo): Excel e CSV con, per ogni particella, area, area nel cerchio, percentuale nel cerchio, se è interamente dentro e distanza dal centro; in testa centro e raggio del cerchio.

Il pannello dei layer, che fa da legenda, è compatto (caratteri piccoli e righe fitte) per coprire poca mappa. Le denominazioni dei gruppi sono accorciate: senza le parole iniziali uguali nella maggior parte di esse (di solito il nome del comune, es. «Torre del Greco Balke» → «Balke») e al massimo 24 caratteri; il nome completo compare passando il mouse sulla voce e nel popup.

Nella mappa i fogli compaiono da zoom 12, le particelle da zoom 17 e i numeri di particella da zoom 18. Dal pannello dei layer si possono accendere anche i fabbricati (da zoom 17) e le strade e acque (da zoom 14) del Catasto, spenti all'apertura.

## Cose da sapere

- **Più file nella stessa sessione**: in ogni scheda si carica un file alla volta, e ogni scheda ha la sua memoria. Tornando a una scheda, il file caricato prima resta in uso (lo dice un riquadro azzurro, con il pulsante «Togli il file»). Le scelte fatte a mano nel riquadro «Colonne usate» vengono ricordate e riapplicate ai file con le stesse colonne (pulsante «Torna alle scelte automatiche» per dimenticarle); i risultati del Catasto degli ultimi 5 file elaborati restano in memoria, quindi ricaricando un file già elaborato ricompaiono subito (pulsante «Rielabora» per interrogare di nuovo il Catasto). Tutto vale finché la pagina resta aperta: chiudendola o ricaricandola si riparte da zero.
- **Colori per gruppo e descrizione**: se i nomi dei punti si ripetono (es. più candidati per lo stesso codice sito) e i gruppi non sono più di 12 (i colori disponibili), i punti dello stesso gruppo hanno lo stesso colore; altrimenti, per i file degli impianti, i colori seguono il gestore. Si può colorare per qualsiasi colonna. Il pannello dei layer della mappa fa da legenda, con la denominazione del gruppo e il numero di posizioni, e permette di spegnere ogni gruppo. Una posizione con righe di più gruppi (es. un impianto condiviso da più gestori) ha un solo segnaposto, nel livello «Condivisi». Una colonna di descrizione (es. «Indirizzo / Descrizione») compare nel popup, passando sopra il segnaposto e nell'elenco dei centri del cerchio. Entrambe si scelgono nel riquadro **Colonne usate**.
- **Cerchio intorno a un punto**: sotto i risultati si sceglie uno dei punti come centro (una voce per posizione) e il raggio in metri (fino a 50 km). Con raggio fino a 500 m si possono includere le particelle che cadono nel cerchio, scaricate dal servizio WFS del Catasto (strade e acque escluse), ed esportarne l'elenco. Aree e distanze sono calcolate sulla mappa catastale e non sono le superfici catastali ufficiali.
- **Errori del server catastale**: circa metà delle connessioni riceve sempre un errore. L'app lo riconosce e riprova fino a 10 volte per richiesta. Se un punto resta in errore, compare il pulsante **Riprova questi punti**.
- **Tempi**: nelle prove, 6 punti hanno richiesto 12–25 secondi e il file ARPAC di prova (1272 righe in 55 posizioni) circa un minuto (4 richieste in parallelo).
- **Precisione**: il risultato dipende dalla precisione delle coordinate (con 4 decimali circa ±5 m) e dalla cartografia catastale. È indicativo e non sostituisce una visura.
- **Smartphone e tablet**: la pagina si adatta allo schermo. Sulla mappa un dito scorre la pagina e due dita spostano la mappa; a schermo intero un dito sposta la mappa. Nella tabella nome, foglio e particella sono le prime colonne.
- **Riservatezza**: le coordinate vengono inviate al servizio dell'Agenzia delle Entrate e passano per il server che ospita l'app.
- **Codice condiviso con il notebook**: le funzioni di `catasto_punti.py` sono copiate identiche in `mappa_punti_v1.9.ipynb`. Ogni modifica va riportata in entrambi, aggiornando le versioni. Le schede sono solo interfaccia: il notebook resta uno solo.
- **Aggiornamenti**: all'avvio l'app controlla che `catasto_punti.py` sia della versione giusta. Se il server ne ha in memoria uno vecchio prova a ricaricarlo; se il file su GitHub non è aggiornato mostra un messaggio che dice quale file caricare, invece di un errore di Python.
- Il servizio non copre le province di Trento e Bolzano (catasto tavolare).

Dati catastali: © Agenzia delle Entrate – licenza CC BY 4.0.

## Storico revisioni

- **2.0.2** – Legenda della mappa più compatta: caratteri più piccoli e righe più fitte nel pannello dei layer, denominazioni dei gruppi accorciate (senza il nome del comune ripetuto in testa, al massimo 24 caratteri) con il nome completo passando il mouse. Con il file Iliad di 11 codici sito il pannello passa da 589 × 469 a 293 × 271 pixel. Cambia anche `catasto_punti.py`, quindi va allineato il notebook (1.9.1).

- **2.0.1** – Righe in ordine alfabetico: nella scheda «Siti candidati» per nome del punto («Codice Sito»), nella scheda «Impianti esistenti» per indirizzo, anche nella tabella per sito; l'ordine vale anche per i file scaricati, i centri del cerchio e la legenda. Nella scheda degli impianti la colonna dell'indirizzo è la prima della tabella. Nomi dei file scaricati senza lettere accentate («proprietà» → «proprieta»), perché alcuni browser salvano i file con nomi non ASCII come «download». Solo interfaccia: `catasto_punti.py` e il notebook restano alla 1.9.

- **2.0.0** – Due schede in alto, «Siti candidati» e «Impianti esistenti», ognuna con il suo file, le sue scelte e i suoi risultati, che restano passando dall'una all'altra: file caricato, colonne, riga di intestazione, scelta del Catasto, filtri, cerchio (centro, raggio, particelle) e risultati del Catasto, senza rielaborare. Il riepilogo per gestore e per sito, i filtri e le colonne degli impianti sono nella scheda degli impianti esistenti. Un file caricato nella scheda sbagliata viene riconosciuto (dalla colonna del gestore) e si sposta nell'altra con un pulsante. Collegamento all'altra scheda sotto il titolo, utile sullo smartphone, dove le schede finiscono nel menu laterale. Controllo all'avvio che `catasto_punti.py` sia aggiornato, con un messaggio chiaro al posto dell'errore di Python. Provata con pandas 3, folium 1.0 e Streamlit 1.68. Solo interfaccia: `catasto_punti.py` e il notebook restano alla 1.9.

- **1.9.0** – Riepilogo degli impianti per i file con la colonna del gestore (es. ARPAC): tabelle per gestore e per sito, filtri per gestore, sistema e frequenza (validi per tabella, riepilogo, cerchio, mappa e download), segnalazione dei valori anomali esclusi dai calcoli, download del riepilogo in Excel (due fogli) e dei siti in CSV. Colonne di gestore, sistema, frequenza, altezza e azimut riconosciute da sole e modificabili nel riquadro «Colonne usate». Sulla mappa i siti condivisi da più gruppi hanno un segnaposto proprio al posto di segnaposti sovrapposti; senza nomi ripetuti i colori seguono il gestore, e restano gli stessi anche filtrando. Le colonne con numeri e testi insieme vengono mostrate come testo, senza conversioni automatiche di Streamlit. Allineata al notebook 1.9.

- **1.8.0** – File con righe di titolo o di descrizione sopra l'intestazione delle colonne: l'intestazione viene trovata da sola (tra le prime 30 righe, la prima con le colonne delle coordinate) e si può cambiare nel riquadro «Colonne usate», che mostra le righe ignorate. Coordinate piane x, y in metri (UTM WGS84/ETRS89 ed ED50 fusi 32–34, Gauss-Boaga), convertite in WGS84 con `pyproj` (nuova libreria in `requirements.txt`), con sistema proposto in base ai valori e verifica della posizione dei punti. Le righe nella stessa posizione (es. più antenne di un impianto) hanno un solo segnaposto, una sola interrogazione al Catasto e una sola voce tra i centri del cerchio; il limite di 1000 vale per le posizioni. Colori automatici per nome solo con al massimo 12 gruppi; il popup indica gli altri gruppi nello stesso punto. Il riquadro «Colonne usate» resta aperto quando una scelta ne cambia il titolo. Coordinate esportate con 7 decimali. Allineata al notebook 1.8.

- **1.7.0** – Memoria della sessione: le scelte fatte a mano nel riquadro «Colonne usate» valgono anche per gli altri file con le stesse colonne, con il pulsante «Torna alle scelte automatiche»; i risultati del Catasto degli ultimi 5 file elaborati restano in memoria e ricaricando un file non serve rielaborarlo, con l'ora dei risultati e il pulsante «Rielabora». Le scelte sono conservate dall'app e non più nello stato dei selettori di Streamlit, che cambiando file poteva mostrare valori sbagliati. Solo interfaccia: il notebook resta alla 1.7.1.
- **1.6.0** – Riquadro «Colonne usate» migliorato: riepilogo delle scelte nel titolo; verifica sotto ogni scelta (esempio e numero di coordinate leggibili); apertura automatica con avvisi ed errori al suo interno quando c'è qualcosa da controllare, con il pulsante «Scambia latitudine e longitudine»; scelta del foglio per gli Excel con più fogli. Cambiare nome, colori o descrizione non richiede più di rielaborare né di interrogare di nuovo il Catasto. Corretto un errore di lettura quando latitudine e longitudine venivano scambiate tra le colonne «lat» e «lon». Allineata al notebook 1.7.1.
- **1.5.2** – Elenco delle particelle nel cerchio spostato sotto la mappa, con i pulsanti di download subito sotto; sopra la mappa restano i comandi del cerchio e una riga di riepilogo. Tolta la casella «Esporta l'elenco delle particelle»: i pulsanti di download compaiono direttamente. Solo interfaccia: il notebook resta alla 1.7.
- **1.5.1** – Pulsanti «Scarica Excel» e «Scarica CSV» spostati subito sotto la tabella dei risultati; «Scarica mappa (HTML)» resta sotto la mappa. Nascosto il «Download as CSV» della barra delle tabelle di Streamlit, che produceva un CSV con la virgola come separatore. Solo interfaccia: il notebook resta alla 1.7.
- **1.5.0** – Punti colorati per gruppo con legenda nel pannello dei layer (gruppi accendibili e spegnibili); descrizione del punto nel popup, nell'etichetta del segnaposto e nell'elenco dei centri del cerchio; scelta di entrambe nel riquadro «Colonne usate». Lettura dei file Excel molto più veloce con la libreria `python-calamine` (un file di 2,8 MB passa da circa 6 secondi a meno di uno). Allineata al notebook 1.7.
- **1.4.0** – File con più colonne: riconoscimento automatico di nome, latitudine e longitudine anche con intestazioni come «Codice Sito», «Latitudine», «Longitudine», con possibilità di sceglierle a mano; coordinate anche con il simbolo ° e in gradi, primi e secondi; le colonne del file mantengono il loro nome nella tabella e nei file scaricati; nell'elenco dei centri del cerchio i punti sono numerati, per distinguere quelli con lo stesso nome. Allineata al notebook 1.6.
- **1.3.0** – Cerchio intorno a un punto: centro scelto tra i punti del file, raggio in metri, particelle che cadono nel cerchio (facoltative, raggio fino a 500 m) ed esportazione del loro elenco (facoltativa). Nuova libreria richiesta: `shapely`. Corretto un difetto dei pulsanti di download, che ricaricavano la pagina e a volte facevano perdere il nome della mappa HTML scaricata. Allineata al notebook 1.5.
- **1.2.0** – Nel pannello dei layer anche i fabbricati (da zoom 17) e le strade e acque (da zoom 14) del Catasto, spenti all'apertura e semitrasparenti. Allineata al notebook 1.4.
- **1.1.0** – Uso da smartphone e tablet: un dito scorre la pagina e due dita spostano la mappa (a schermo intero un dito sposta la mappa), la scala grafica non viene più coperta dalle attribuzioni, nella tabella nome, foglio e particella sono le prime colonne. Sul computer la mappa non cambia. Allineata al notebook 1.3.
- **1.0.2** – `leggi_punti` accetta il parametro facoltativo `foglio_excel`, per avere funzioni identiche al notebook 1.2. Nessun cambiamento visibile nell'app.
- **1.0.1** – Aggiunti la guida alla pubblicazione e i modelli per il server (`deploy/`).
- **1.0** – Versione iniziale.
