"""Web app: punti da CSV/Excel su mappa OpenStreetMap + Catasto, con comune, foglio e particella.

Due schede, ognuna con il suo file: «Siti candidati» (es. l'elenco Iliad delle proprietà comunali) e
«Impianti esistenti» (es. i pareri ARPAC, una riga per antenna, con il riepilogo per gestore e per sito).

Avvio locale:   streamlit run app.py
"""
import hashlib
import importlib
import inspect
import io
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import catasto_punti as cp

VERSIONE = "2.0.2"

st.set_page_config(page_title="Punti e Catasto", page_icon="🗺️", layout="wide")

# Nasconde il "Download as CSV" della barra delle tabelle di Streamlit: produce un CSV con la virgola
# come separatore, che Excel in italiano apre in una sola colonna. Restano i pulsanti dell'app.
st.markdown('<style>[data-testid="stElementToolbar"] button[aria-label="Download as CSV"]{display:none !important}</style>',
            unsafe_allow_html=True)


# --- controllo del modulo comune: dopo un aggiornamento, catasto_punti.py deve essere della stessa versione ---
def _mancanti_nel_modulo() -> list:
    """Funzioni di catasto_punti.py usate dall'app che mancano (modulo non aggiornato o rimasto in memoria)."""
    necessarie = ("leggi_punti", "riconosci_colonne_impianti", "riepilogo_gestori", "riepilogo_siti",
                  "filtra_impianti", "valori_anomali", "excel_fogli_bytes", "numero_posizioni", "indovina_sistema",
                  "_denominazioni_brevi")
    mancanti = [n for n in necessarie if not hasattr(cp, n)]
    if hasattr(cp, "crea_mappa") and "ordine_gruppi" not in inspect.signature(cp.crea_mappa).parameters:
        mancanti.append("crea_mappa(ordine_gruppi)")
    return mancanti


if _mancanti_nel_modulo():   # prima prova a ricaricarlo: il server può avere in memoria quello vecchio
    cp = importlib.reload(cp)
if _mancanti_nel_modulo():
    st.error(f"Il file **catasto_punti.py** sul server non è aggiornato alla versione {VERSIONE} dell'app "
             f"(mancano: {', '.join(_mancanti_nel_modulo())}). Carica su GitHub il file catasto_punti.py "
             "dello stesso pacchetto di app.py e riavvia l'app (Manage app → ⋮ → Reboot app).")
    st.stop()


def ora_italiana() -> str:
    """Ora attuale in Italia, anche se il server usa un altro fuso orario (es. Community Cloud)."""
    try:
        return datetime.now(ZoneInfo("Europe/Rome")).strftime("%H:%M")
    except Exception:  # fuso orario non disponibile sul server
        return datetime.now().strftime("%H:%M")


@st.cache_data(show_spinner=False, max_entries=10)
def fogli_excel(dati: bytes) -> list:
    """Nomi dei fogli di lavoro di un file Excel."""
    try:
        return pd.ExcelFile(io.BytesIO(dati), engine="calamine").sheet_names
    except ImportError:  # python-calamine non installato
        return pd.ExcelFile(io.BytesIO(dati)).sheet_names


@st.cache_data(show_spinner=False, max_entries=10)
def tabella_file(dati: bytes, nome_file: str, foglio, riga_intestazione=None):
    """Il file così com'è (un foglio, dalla riga di intestazione; None = cercata da sola), per scegliere
    e verificare le colonne: letto una volta sola."""
    return cp._leggi_tabella(dati, nome_file, foglio, riga_intestazione)


@st.cache_data(show_spinner=False, max_entries=20)
def particelle_nel_cerchio(lat, lon, raggio):
    """Come cp.particelle_nel_cerchio, ma ricorda i risultati: cambiare altre opzioni non ripete il download."""
    return cp.particelle_nel_cerchio(lat, lon, raggio)


NUMERA = "(nessuna: numera i punti P1, P2, …)"
NESSUNA = "(nessuna)"
TIPI = {"latlon": "Latitudine e longitudine (gradi)", "xy": "Coordinate piane x, y (metri: UTM, Gauss-Boaga)"}


def md(testo) -> str:
    """Testo del file mostrato in un'etichetta Markdown senza che _ * [ ] ecc. lo formattino."""
    return re.sub(r"([\\`*_\[\]{}<>#|~])", r"\\\1", str(testo))


def da_mostrare_in_tabella(df: pd.DataFrame) -> pd.DataFrame:
    """Le colonne con numeri e testi insieme (es. 29 e "36,5") come testo: Streamlit non deve convertirle."""
    df = df.copy()
    for c in df.columns:
        if df[c].dtype == object and len({type(v) for v in df[c].dropna()}) > 1:
            df[c] = df[c].map(cp._testo)
    return df


def breve(sistema) -> str:
    """Nome breve di un sistema di riferimento, es. "WGS84 / ETRS89 – UTM fuso 33"."""
    return cp.SISTEMI.get(sistema, sistema).split(" (")[0]


def chiave_alfabetica(valore):
    """Ordine alfabetico «naturale»: senza distinguere maiuscole e accenti, con i numeri confrontati per valore
    (VIA NAPOLI 3 prima di VIA NAPOLI 10); le celle vuote in fondo."""
    testo = unicodedata.normalize("NFKD", cp._testo(valore)).encode("ascii", "ignore").decode().casefold().strip()
    return testo == "", [(0, int(p)) if p.isdigit() else (1, p) for p in re.split(r"(\d+)", testo) if p]


def senza_accenti(testo) -> str:
    """Nome dei file scaricati senza lettere accentate («proprietà» -> «proprieta»): alcuni browser e
    programmi non gestiscono i nomi con caratteri non ASCII e li salverebbero come «download»."""
    return unicodedata.normalize("NFKD", str(testo)).encode("ascii", "ignore").decode()


def ordina(df: pd.DataFrame, colonna: str) -> pd.DataFrame:
    """Le righe in ordine alfabetico della colonna; a parità, nell'ordine del file. Indici e attrs restano."""
    ordine = sorted(range(len(df)), key=lambda j: chiave_alfabetica(df[colonna].iloc[j]))
    out = df.iloc[ordine].copy()
    out.attrs = dict(df.attrs)
    return out


def colonna_indirizzo(colonne):
    """La colonna dell'indirizzo: la prima il cui nome contiene indirizzo, address o ubicazione (es. «Indirizzo»)."""
    return next((c for c in colonne if c not in ("nome", "lat", "lon")
                 and any(p in cp._normalizza(c) for p in ("indirizzo", "address", "ubicazione"))), None)


def ha_coordinate(colonne) -> bool:
    trovate = cp.riconosci_colonne(colonne).keys()
    return {"lat", "lon"} <= trovate or {"x", "y"} <= trovate


# --- le due schede ---
SCHEDE = {
    "candidati": {
        "titolo": "Siti candidati", "icona": ":material/add_location_alt:", "file": "File dei siti candidati",
        "intro": "Carica l'elenco dei **siti candidati** a ospitare un nuovo impianto (es. il file Iliad delle "
                 "proprietà comunali). Per ogni candidato l'app ricava dal Catasto **comune (codice Belfiore), "
                 "foglio e particella** e lo mostra sulla mappa, con i candidati dello stesso codice sito dello "
                 "stesso colore; intorno a un candidato si possono cercare le particelle in un cerchio.",
    },
    "impianti": {
        "titolo": "Impianti esistenti", "icona": ":material/cell_tower:", "file": "File degli impianti esistenti",
        "intro": "Carica l'elenco degli **impianti esistenti** su un territorio (es. i pareri ARPAC, una riga "
                 "per antenna). Oltre a mappa e Catasto, l'app prepara il **riepilogo per gestore e per sito**, "
                 "con filtri per gestore, sistema e frequenza, i siti condivisi da più gestori e la segnalazione "
                 "dei valori anomali.",
    },
}

def scheda(quale):
    """Una scheda dell'app: "candidati" (siti candidati) o "impianti" (impianti esistenti).

    Ogni scheda ha il suo file, le sue scelte e i suoi risultati, conservati in st.session_state[f"scheda_{quale}"]
    (lo «stato» della scheda): passando all'altra scheda e tornando, restano. Le chiavi dei comandi hanno il
    prefisso della scheda, così le due schede non si mescolano."""
    info = SCHEDE[quale]
    altra = "impianti" if quale == "candidati" else "candidati"
    stato = st.session_state.setdefault(f"scheda_{quale}", {})
    P = f"{quale}_"

    def ricordo(nome, predefinito):
        """Valore di un comando della scheda (es. il raggio del cerchio), ricordato anche cambiando scheda."""
        return stato.setdefault("valori", {}).get(nome, predefinito)

    def memorizza(nome, chiave):
        stato.setdefault("valori", {})[nome] = st.session_state[chiave]

    st.title(info["titolo"])
    st.markdown(info["intro"])
    # collegamento all'altra scheda: sullo smartphone le schede in alto finiscono nel menu laterale
    st.page_link(PAGINE[altra], label=f"Passa alla scheda «{SCHEDE[altra]['titolo']}»", icon=SCHEDE[altra]["icona"])

    # --- file: conservato nello stato della scheda, perché il caricatore di Streamlit si svuota cambiando scheda ---
    def nuovo_file():
        caricato = st.session_state.get(P + "file")
        if caricato is None:      # l'utente ha tolto il file dal caricatore
            stato.pop("file", None)
        else:
            stato["file"] = {"nome": caricato.name, "dati": caricato.getvalue()}

    caricato = st.file_uploader(info["file"], type=["csv", "txt", "xlsx", "xls"], key=P + "file", on_change=nuovo_file)
    if caricato is not None and "file" not in stato:
        nuovo_file()
    if caricato is None and "file" in stato:   # tornando alla scheda: il file caricato prima
        u1, u2 = st.columns([4, 1])
        u1.info(f"In uso: **{md(stato['file']['nome'])}**, caricato prima in questa sessione. "
                "Per cambiarlo, caricane un altro qui sopra.")
        u2.button("Togli il file", key=P + "togli", width="stretch", on_click=lambda: stato.pop("file", None))
    interroga = st.checkbox("Ricava comune, foglio e particella dal Catasto", value=ricordo("interroga", True),
                            key=P + "interroga", on_change=memorizza, args=("interroga", P + "interroga"))
    if "file" not in stato:
        st.stop()
    nome_file, dati = stato["file"]["nome"], stato["file"]["dati"]
    impronta = hashlib.sha1(dati).hexdigest()

    # Le scelte del riquadro sono conservate in una memoria propria (stato["scelte_file"]), non nello
    # stato dei selettori: quello di un selettore che sparisce (cambiando file) e poi ricompare non è affidabile.
    # Per lo stesso motivo lo stato dei selettori degli altri file viene eliminato e ogni selettore riceve
    # sempre la voce da mostrare.
    memoria = stato.setdefault("scelte_file", {})       # (impronta, foglio, riga) -> {ruolo: colonna}
    memoria_fogli = stato.setdefault("fogli_scelti", {})  # impronta -> foglio scelto
    memoria_righe = stato.setdefault("righe_intestazione", {})  # (impronta, foglio) -> riga scelta a mano
    firme = stato.setdefault("firme_file", {})          # (impronta, foglio, riga) -> colonne del file
    versioni = stato.setdefault("versione_selettori", {})  # cambia quando l'app reimposta le scelte
    for vecchia in [k for k in st.session_state.keys()
                    if str(k).startswith((P + "foglio_", P + "intestazione_")) and impronta not in str(k)]:
        del st.session_state[vecchia]

    # --- foglio di lavoro (per gli Excel con più fogli, il primo in cui si riconoscono le coordinate) e riga di
    #     intestazione (cercata da sola: le righe sopra, con titoli e descrizioni, vengono ignorate) ---
    avviso_riga = None
    try:
        fogli = fogli_excel(dati) if nome_file.lower().endswith((".xlsx", ".xls")) else []
        if len(fogli) > 1:
            chiave_foglio = f"{P}foglio_{impronta}"
            con_coordinate = [f for f in fogli if ha_coordinate(tabella_file(dati, nome_file, f).columns)]
            foglio = memoria_fogli.get(impronta, (con_coordinate or fogli)[0])
        else:
            foglio = 0
        trovata = tabella_file(dati, nome_file, foglio).attrs.get("riga_intestazione", 0)
        riga = memoria_righe.get((impronta, foglio), trovata)
        try:
            tabella = tabella_file(dati, nome_file, foglio, riga)
        except ValueError as e:  # una riga scelta a mano che il foglio non ha
            avviso_riga = f"{e}: uso la riga {trovata + 1}, trovata da sola."
            memoria_righe.pop((impronta, foglio), None)
            riga, tabella = trovata, tabella_file(dati, nome_file, foglio)
    except Exception as e:  # file illeggibile
        st.error(f"Impossibile leggere il file: {e}")
        st.stop()
    colonne_file = list(tabella.columns)
    auto = cp.riconosci_colonne(colonne_file)
    sorgente = (impronta, foglio, riga)

    # --- scelte attuali: quelle fatte su questo file; per un file appena caricato, quelle fatte a mano su un file
    #     con le stesse colonne in questa sessione (A); altrimenti quelle automatiche ---
    # un nuovo nome dei selettori (versione) quando l'app reimposta le scelte: la pagina li ricrea da zero
    IMPIANTI = ("gestore", "sistema_impianto", "frequenza", "altezza", "azimut")   # colonne del riepilogo degli impianti
    RUOLI = ("nome", "tipo", "lat", "lon", "x", "y", "sistema", "gruppo", "descrizione") + IMPIANTI
    K = {r: f"{P}col_{r}_{impronta}_{foglio}_{riga}_v{versioni.get(sorgente, 0)}" for r in RUOLI}
    for vecchia in [k for k in st.session_state.keys() if str(k).startswith(P + "col_") and k not in K.values()]:
        del st.session_state[vecchia]
    opzioni_nome, opzioni = [NUMERA] + colonne_file, [NESSUNA] + colonne_file
    firma = tuple(colonne_file)                                   # file con le stesse colonne = stessa firma
    firme[sorgente] = firma
    ricordate = stato.setdefault("scelte_ricordate", {}).get(firma, {})
    di_questo_file = memoria.get(sorgente, {})
    valide = {"nome": opzioni_nome, "tipo": list(TIPI), "lat": colonne_file, "lon": colonne_file,
              "x": colonne_file, "y": colonne_file, "sistema": list(cp.SISTEMI), "gruppo": opzioni, "descrizione": opzioni,
              **{r: opzioni for r in IMPIANTI}}


    def valore(ruolo, predefinito):
        for fonte in (di_questo_file, ricordate):
            if fonte.get(ruolo) in valide[ruolo]:
                return fonte[ruolo]
        return predefinito


    def imposta(ruolo, colonna):
        """Una scelta fatta dall'utente: vale per questo file e viene ricordata per i file con le stesse colonne."""
        memoria.setdefault(sorgente, {})[ruolo] = colonna
        stato["scelte_ricordate"].setdefault(firma, {})[ruolo] = colonna


    def ricorda(ruolo):
        """Chiamata quando l'utente cambia un selettore."""
        imposta(ruolo, st.session_state[K[ruolo]])


    def nuovi_selettori():
        versioni[sorgente] = versioni.get(sorgente, 0) + 1


    def scelte_automatiche():
        """Dimentica le scelte fatte a mano per tutti i file con queste colonne."""
        stato["scelte_ricordate"].pop(firma, None)
        for file_foglio in [f for f, c in firme.items() if c == firma]:
            memoria.pop(file_foglio, None)
        nuovi_selettori()


    def scegli_foglio():
        memoria_fogli[impronta] = st.session_state[chiave_foglio]


    def scegli_riga():
        memoria_righe[(impronta, foglio)] = int(st.session_state[chiave_riga]) - 1


    # tipo di coordinate: latitudine e longitudine se il file le ha, altrimenti x e y se le ha
    tipo = valore("tipo", "latlon" if {"lat", "lon"} <= auto.keys() or not {"x", "y"} <= auto.keys() else "xy")
    col_nome = valore("nome", auto.get("nome", NUMERA))
    col_lat, col_lon = valore("lat", auto.get("lat")), valore("lon", auto.get("lon"))
    col_x, col_y = valore("x", auto.get("x")), valore("y", auto.get("y"))
    sistema_auto = cp.indovina_sistema(tabella[col_x], tabella[col_y]) if col_x and col_y else "EPSG:32633"
    sistema = valore("sistema", sistema_auto)
    assi = ("lat", "lon") if tipo == "latlon" else ("x", "y")
    coordinate = ({"tipo": "latlon", "lat": col_lat, "lon": col_lon} if tipo == "latlon"
                  else {"tipo": "xy", "x": col_x, "y": col_y, "sistema": sistema})
    scelte = {"nome": None if col_nome == NUMERA else col_nome, **coordinate}

    punti, scartati, avvisi, problema = None, None, [], None
    usate = [c for c in (scelte["nome"], coordinate[assi[0]], coordinate[assi[1]]) if c]
    if coordinate[assi[0]] is None or coordinate[assi[1]] is None:
        problema = ("Indica quali colonne contengono latitudine e longitudine." if tipo == "latlon"
                    else "Indica quali colonne contengono le coordinate x (Est) e y (Nord).")
        if riga != trovata:
            problema += f" Controlla anche la riga di intestazione: da sola l'app sceglierebbe la riga {trovata + 1}."
    elif len(set(usate)) < len(usate):
        problema = "La stessa colonna è indicata per più usi: nome e coordinate devono essere colonne diverse."
    else:
        try:
            punti, scartati, avvisi = cp.leggi_punti(dati, nome_file, foglio_excel=foglio, colonne=scelte,
                                                     riga_intestazione=riga)
        except Exception as e:
            problema = f"Impossibile leggere i punti: {e}"
        if col_nome == NUMERA and "nome" in auto:  # numerazione scelta di proposito: non è un problema da segnalare
            avvisi = [a for a in avvisi if not a.startswith("Nessuna colonna con il nome")]

    gruppo = descrizione = None
    col_gruppo = col_descrizione = NESSUNA
    if punti is not None:
        gruppo_auto, descrizione_auto = cp.scegli_colonne_mappa(punti)
        originali = punti.attrs.get("colonne_originali", {})
        col_gruppo = valore("gruppo", originali.get(gruppo_auto, gruppo_auto) if gruppo_auto else NESSUNA)
        col_descrizione = valore("descrizione", originali.get(descrizione_auto, descrizione_auto) if descrizione_auto else NESSUNA)
        try:
            gruppo, descrizione = cp.scegli_colonne_mappa(punti, None if col_gruppo == NESSUNA else col_gruppo,
                                                          None if col_descrizione == NESSUNA else col_descrizione)
        except ValueError:  # es. una colonna che non è tra i punti
            gruppo, descrizione = gruppo_auto, descrizione_auto
    # colonne degli impianti (es. file ARPAC): gestore, sistema, frequenza, altezza e azimut, riconosciute da sole;
    # si scelgono solo nella scheda degli impianti esistenti
    auto_impianti = cp.riconosci_colonne_impianti(colonne_file, escluse=usate)
    scelte_impianti = ({r: valore(r, auto_impianti.get(r.replace("_impianto", ""), NESSUNA)) for r in IMPIANTI}
                       if quale == "impianti" else {r: NESSUNA for r in IMPIANTI})
    col_gestore = scelte_impianti["gestore"]
    impianti = {}    # ruolo del modulo -> colonna dei punti, solo se c'è la colonna del gestore
    if punti is not None and col_gestore != NESSUNA:
        interni = {v: k for k, v in punti.attrs.get("colonne_originali", {}).items()}
        impianti = {r.replace("_impianto", ""): interni.get(c, c) for r, c in scelte_impianti.items()
                    if c != NESSUNA and interni.get(c, c) in punti.columns}
    if punti is None or punti.empty:
        invertite = False
    elif tipo == "latlon":
        invertite = (punti["lat"].between(6, 19) & punti["lon"].between(35, 48)).mean() > 0.5
    else:
        invertite = any("x e y sembrano invertite" in a for a in avvisi)


    # --- verifiche mostrate sotto ogni scelta ---
    def esempio(serie):
        piena = serie[serie.notna() & (serie.astype(str).str.strip() != "")]
        return piena.iloc[0] if len(piena) else None


    def verifica_nome():
        n = len(tabella)
        if col_nome == NUMERA:
            return f"I punti saranno numerati P1, P2, … P{n}."
        s = tabella[col_nome]
        distinti, vuoti = s.nunique(dropna=True), int(s.isna().sum())
        testo = f"es. «{md(cp._accorcia(cp._testo(esempio(s)), 40))}» · {distinti} valori diversi su {n} righe"
        if distinti < n - vuoti:
            testo += " (si ripetono)"
        return testo + (f" · :orange[{vuoti} vuoti]" if vuoti else "")


    def verifica_coordinata(colonna, minimo, massimo):
        if not colonna:
            return ""
        s = tabella[colonna]
        gradi = s.map(cp.gradi_decimali)
        validi = gradi.notna()
        letti, n = int(validi.sum()), len(s)
        fuori = int((~gradi[validi].between(minimo, massimo)).sum())
        es = esempio(s)
        if es is None:
            testo = "colonna vuota"
        elif cp.gradi_decimali(es) is None:
            testo = f"es. «{md(cp._accorcia(str(es), 30))}»: non leggibile"
        else:
            testo = f"es. «{md(cp._accorcia(str(es), 30))}» → {cp._numero(cp.gradi_decimali(es), 6)}"
        stato = f"{letti} su {n} leggibili" + (f", {fuori} fuori dall'Italia" if fuori else "")
        colore = "green" if letti == n and not fuori else "orange" if letti else "red"
        return f"{testo} · :{colore}[{stato}]"


    def verifica_piana(colonna):
        """Verifica di una coordinata piana (x o y, in metri)."""
        if not colonna:
            return ""
        s = tabella[colonna]
        letti, n = int(s.map(cp.numero).notna().sum()), len(s)
        es = esempio(s)
        if es is None:
            testo = "colonna vuota"
        elif cp.numero(es) is None:
            testo = f"es. «{md(cp._accorcia(str(es), 30))}»: non leggibile"
        else:
            testo = f"es. «{md(cp._accorcia(str(es), 30))}» → {cp._numero(cp.numero(es), 2)} m"
        colore = "green" if letti == n else "orange" if letti else "red"
        return f"{testo} · :{colore}[{letti} su {n} leggibili]"


    def verifica_sistema():
        """Il sistema proposto e dove cadono i punti convertiti."""
        testo = ("Proposto in base ai valori di x e y." if sistema == sistema_auto
                 else f"In base ai valori di x e y sarebbe: {breve(sistema_auto)}.")
        if punti is not None and len(punti):
            n = len(punti)
            dentro = int((punti["lat"].between(35, 48) & punti["lon"].between(6, 19)).sum())
            testo += (f" Primo punto → {cp._numero(punti.at[0, 'lat'], 5)}, {cp._numero(punti.at[0, 'lon'], 5)} "
                      "(lat, lon WGS84) · ")
            if dentro == n:
                testo += ":green[" + ("il punto è in Italia" if n == 1 else f"tutti i {n} punti in Italia") + "]"
            else:
                testo += f":orange[{n - dentro} su {n} fuori dall'Italia]"
            testo += "."
        return testo + (" Il datum (WGS84/ETRS89 o ED50) non si deduce dai numeri: con quello sbagliato i punti "
                        "si spostano di circa 200 m. Controlla sulla mappa che cadano dove devono.")


    def verifica_gruppo():
        if not gruppo:
            return "Tutti i punti dello stesso colore (rosso)."
        gruppi = punti[gruppo].map(cp._testo).nunique()
        testo = f"{gruppi} gruppi, ognuno con il suo colore"
        return testo + (f" · :orange[oltre {len(cp._COLORI_GRUPPI)} i colori si ripetono]" if gruppi > len(cp._COLORI_GRUPPI) else "")


    def verifica_descrizione():
        if not descrizione:
            return "Nessuna descrizione nel popup."
        return f"es. «{md(cp._accorcia(cp._testo(esempio(punti[descrizione])), 50))}»"


    def verifica_impianto(ruolo):
        """Verifica di una colonna degli impianti: i valori, o l'intervallo e i valori anomali."""
        colonna = impianti.get(ruolo)
        if not colonna:
            return "Colonna non indicata." if ruolo != "gestore" else \
                "Indica la colonna del gestore per avere il riepilogo per gestore e per sito."
        if ruolo in cp.LIMITI_IMPIANTI:
            validi = cp._valori_validi(punti, impianti, ruolo).dropna()
            anomali = cp.valori_anomali(punti, {ruolo: colonna})
            testo = (f"da {cp._elenco_numeri([validi.min()])} a {cp._elenco_numeri([validi.max()])}" if len(validi)
                     else "nessun valore valido")
            if len(anomali):
                quanti = "1 valore anomalo" if len(anomali) == 1 else f"{len(anomali)} valori anomali"
                return testo + f" · :orange[{quanti} (es. {md(anomali['Valore'].iloc[0])}), esclusi dai calcoli]"
            return testo + f" · :green[{len(validi)} su {len(punti)} leggibili]"
        distinti = cp._distinti(punti[colonna])
        return f"{len(distinti)} valori: " + md(cp._accorcia(", ".join(distinti), 80))


    def verifica_riga():
        sopra = [r for r in tabella.attrs.get("righe_sopra", []) if r]
        testo = ("Trovata da sola." if riga == trovata else f"Scelta a mano: da sola sarebbe la riga {trovata + 1}.")
        if riga == 0:
            return testo + " È la prima riga del file."
        testo += f" Le {riga} righe sopra vengono ignorate" if riga > 1 else " La riga sopra viene ignorata"
        if sopra:
            testo += ": " + " · ".join(f"«{md(cp._accorcia(r, 60))}»" for r in sopra[:3]) + (" …" if len(sopra) > 3 else "")
        return testo + "."


    def scambia_coordinate():
        imposta(assi[0], coordinate[assi[1]])
        imposta(assi[1], coordinate[assi[0]])
        nuovi_selettori()


    def selettore(dove, etichetta, opzioni_ruolo, ruolo, attuale, **kw):
        """Selectbox che mostra sempre la scelta attuale; quando l'utente la cambia, viene ricordata
        per questo file e per i file con le stesse colonne."""
        indice = opzioni_ruolo.index(attuale) if attuale in opzioni_ruolo else None
        return dove.selectbox(etichetta, opzioni_ruolo, index=indice, key=K[ruolo], on_change=ricorda, args=(ruolo,), **kw)


    # --- file nella scheda sbagliata? La colonna del gestore distingue gli impianti esistenti dai candidati ---
    sposta = False
    if quale == "candidati" and "gestore" in auto_impianti:
        s1, s2 = st.columns([3, 1])
        s1.info(f"Questo file sembra un elenco di **impianti esistenti** (ha la colonna «{md(auto_impianti['gestore'])}»): "
                "nella scheda «Impianti esistenti» trovi anche il riepilogo per gestore e per sito.")
        sposta = s2.button("Sposta in «Impianti esistenti»", key=P + "sposta", width="stretch")
    elif quale == "impianti" and col_gestore == NESSUNA:
        s1, s2 = st.columns([3, 1])
        s1.info("Non trovo la colonna del **gestore**: se è un elenco di siti candidati, spostalo nella scheda "
                "«Siti candidati»; altrimenti indica la colonna del gestore nel riquadro «Colonne usate».")
        sposta = s2.button("Sposta in «Siti candidati»", key=P + "sposta", width="stretch")
    if sposta:   # il file passa all'altra scheda, al posto di quello che c'era, e la si apre
        st.session_state.setdefault(f"scheda_{altra}", {})["file"] = stato.pop("file")
        st.switch_page(PAGINE[altra])

    # --- riquadro: riepilogo nel titolo, aperto da solo quando c'è qualcosa da controllare ---
    da_controllare = bool(problema or avvisi or avviso_riga or (scartati is not None and len(scartati))
                          or (punti is not None and punti.empty))
    parti = ([f"foglio «{md(foglio)}»"] if len(fogli) > 1 else []) + \
        ([f"intestazione alla riga {riga + 1}"] if riga else []) + \
        ["nome = " + ("numerazione P1, P2, …" if col_nome == NUMERA else md(col_nome))]
    if tipo == "latlon":
        parti += [f"lat = {md(col_lat) if col_lat else '?'}", f"lon = {md(col_lon) if col_lon else '?'}"]
    else:
        parti += [f"x = {md(col_x) if col_x else '?'}", f"y = {md(col_y) if col_y else '?'}", breve(sistema)]
    if col_gruppo != NESSUNA:
        parti.append(f"colori per {md(col_gruppo)}")
    if col_descrizione != NESSUNA:
        parti.append(f"descrizione = {md(col_descrizione)}")
    if col_gestore != NESSUNA:
        parti.append(f"gestore = {md(col_gestore)}")
    if ricordate:
        parti.append("scelte ricordate")
    # chiave fissa: il riquadro resta aperto anche quando una scelta ne cambia il titolo (Streamlit >= 1.5x)
    stabile = {"key": f"{P}riquadro_{impronta}"} if "key" in inspect.signature(st.expander).parameters else {}
    with st.expander(("⚠️ " if da_controllare else "") + "Colonne usate: " + " · ".join(parti), expanded=da_controllare,
                     **stabile):
        st.caption("Riconosciute automaticamente: puoi sceglierne altre. Nome, colori e descrizione si aggiornano "
                   "subito; cambiare foglio, riga di intestazione o coordinate richiede una nuova elaborazione. "
                   "Le altre colonne del file restano com'erano e finiscono nei file scaricati.")
        if ricordate:
            r1, r2 = st.columns([3, 1])
            r1.info("Alcune scelte sono state fatte a mano su un file con le stesse colonne e vengono ricordate "
                    "per tutta la sessione.")
            r2.button("Torna alle scelte automatiche", on_click=scelte_automatiche, width="stretch")
        f1, f2 = st.columns([1, 2]) if len(fogli) > 1 else (None, st.container())
        if len(fogli) > 1:
            if st.session_state.get(chiave_foglio, foglio) != foglio:
                del st.session_state[chiave_foglio]
            f1.selectbox("Foglio di lavoro", fogli, index=fogli.index(foglio), key=chiave_foglio, on_change=scegli_foglio)
        chiave_riga = f"{P}intestazione_{impronta}_{foglio}"
        if st.session_state.get(chiave_riga, riga + 1) != riga + 1:
            del st.session_state[chiave_riga]
        g1, g2 = f2.columns([1, 3])
        g1.number_input("Riga di intestazione", min_value=1, value=riga + 1, step=1, key=chiave_riga,
                        on_change=scegli_riga,
                        help="La riga del file con i nomi delle colonne. Le righe sopra (titolo, descrizione del "
                             "file, …) vengono ignorate.")
        g2.caption(verifica_riga())
        if avviso_riga:
            st.warning(avviso_riga)
        st.radio("Coordinate", list(TIPI), index=list(TIPI).index(tipo), format_func=TIPI.get, key=K["tipo"],
                 on_change=ricorda, args=("tipo",), horizontal=True)
        k1, k2, k3 = st.columns(3)
        selettore(k1, "Nome del punto", opzioni_nome, "nome", col_nome)
        k1.caption(verifica_nome())
        if tipo == "latlon":
            selettore(k2, "Latitudine", colonne_file, "lat", col_lat, placeholder="scegli la colonna")
            k2.caption(verifica_coordinata(col_lat, 35, 48))
            selettore(k3, "Longitudine", colonne_file, "lon", col_lon, placeholder="scegli la colonna")
            k3.caption(verifica_coordinata(col_lon, 6, 19))
        else:
            selettore(k2, "x (Est)", colonne_file, "x", col_x, placeholder="scegli la colonna")
            k2.caption(verifica_piana(col_x))
            selettore(k3, "y (Nord)", colonne_file, "y", col_y, placeholder="scegli la colonna")
            k3.caption(verifica_piana(col_y))
            selettore(st, "Sistema di riferimento delle coordinate x, y", list(cp.SISTEMI), "sistema", sistema,
                      format_func=cp.SISTEMI.get,
                      help="Le coordinate vengono convertite in latitudine e longitudine WGS84 (le colonne "
                           "«latitudine (WGS84)» e «longitudine (WGS84)» dei file scaricati).")
            st.caption(verifica_sistema())
        if invertite:
            st.button("Scambia latitudine e longitudine" if tipo == "latlon" else "Scambia x e y",
                      on_click=scambia_coordinate)
        k4, k5 = st.columns(2)
        selettore(k4, "Colora i punti per", opzioni, "gruppo", col_gruppo, disabled=punti is None,
                  help="I punti con lo stesso valore hanno lo stesso colore; la legenda è nel pannello dei "
                       "layer della mappa. Di solito: il nome, quando si ripete (es. più candidati per sito).")
        if punti is not None:
            k4.caption(verifica_gruppo())
        selettore(k5, "Descrizione del punto", opzioni, "descrizione", col_descrizione, disabled=punti is None,
                  help="Compare nel popup, passando sopra il segnaposto e nell'elenco dei centri del cerchio.")
        if punti is not None:
            k5.caption(verifica_descrizione())
        # impianti (solo nella loro scheda): le altre colonne compaiono quando è indicata quella del gestore
        if quale == "impianti":
            i1, i2, i3, i4, i5 = st.columns(5) if col_gestore != NESSUNA else (st.columns([2, 3])[0], None, None, None, None)
            selettore(i1, "Gestore", opzioni, "gestore", col_gestore, disabled=punti is None,
                      help="Una riga per antenna: riepilogo per gestore e per sito, filtri e siti condivisi da "
                           "più gestori.")
            if punti is not None:
                i1.caption(verifica_impianto("gestore"))
            if col_gestore != NESSUNA:
                for dove, etichetta, ruolo in ((i2, "Sistema", "sistema_impianto"), (i3, "Frequenza (MHz)", "frequenza"),
                                               (i4, "Altezza (m)", "altezza"), (i5, "Azimut (°)", "azimut")):
                    selettore(dove, etichetta, opzioni, ruolo, scelte_impianti[ruolo], disabled=punti is None)
                    if punti is not None:
                        dove.caption(verifica_impianto(ruolo.replace("_impianto", "")))
        if problema:
            st.error(problema)
        for a in avvisi:
            st.warning(a)
        if scartati is not None and len(scartati):
            st.warning(f"{len(scartati)} righe senza coordinate valide sono state scartate:")
            st.dataframe(da_mostrare_in_tabella(cp.con_nomi_originali(scartati)), hide_index=True)

    if problema:
        st.stop()
    if punti.empty:
        st.error("Nessun punto con coordinate valide: controlla le colonne nel riquadro «Colonne usate».")
        st.stop()
    posizioni = cp.numero_posizioni(punti)    # le righe con le stesse coordinate contano una volta
    if len(punti) > cp.MAX_RIGHE:
        st.error(f"Il file contiene {len(punti)} righe con coordinate: il massimo è {cp.MAX_RIGHE}. Dividilo in più file.")
        st.stop()
    if posizioni > cp.MAX_PUNTI:
        st.error(f"Il file contiene {posizioni} posizioni diverse: il massimo è {cp.MAX_PUNTI}. Dividilo in più file.")
        st.stop()

    # --- elaborazione: solo per file, foglio, intestazione, coordinate o scelta del Catasto mai elaborati in questa
    # sessione (nome, colori e descrizione no: i risultati del Catasto dipendono solo dalle coordinate). I risultati
    # degli ultimi RISULTATI_RICORDATI file restano in memoria (B): ricaricando un file non si rielabora.
    RISULTATI_RICORDATI = 5
    salvati = stato.setdefault("risultati_salvati", {})
    chiave = (impronta, foglio, riga, interroga) + tuple(coordinate.values())
    rielabora = stato.pop("rielabora", None) == chiave
    if chiave not in salvati or rielabora:
        if not rielabora:
            if posizioni < len(punti):
                st.info(f"{len(punti)} righe lette, in {posizioni} posizioni diverse: le righe con le stesse "
                        "coordinate hanno un solo segnaposto"
                        + (" e il Catasto viene interrogato una volta per posizione." if interroga else "."))
            else:
                st.info(f"{len(punti)} punti letti.")
            if not st.button("Elabora", type="primary", key=P + "elabora"):
                st.stop()
        risultato = punti
        if interroga:
            barra = st.progress(0.0, text="Interrogazione del Catasto…")
            risultato = cp.arricchisci(
                punti, avanzamento=lambda i, n: barra.progress(i / n, text=f"Interrogazione del Catasto: {i} di {n}"))
            barra.empty()
        salvati.pop(chiave, None)
        salvati[chiave] = {"risultato": risultato, "ora": ora_italiana()}
        while len(salvati) > RISULTATI_RICORDATI:          # dimentica il più vecchio
            salvati.pop(next(iter(salvati)))
        st.rerun()  # ridisegna la pagina senza il pulsante Elabora

    # i punti con le scelte attuali (es. un altro nome) e i risultati del Catasto già ottenuti per le stesse righe
    salvato = salvati[chiave]["risultato"]
    risultato = punti.copy()
    if len(salvato) == len(risultato):
        for c in cp.COLONNE_CATASTO:
            if c in salvato.columns:
                risultato[c] = salvato[c].to_numpy()
    else:  # non dovrebbe accadere: stesso file, foglio e coordinate danno le stesse righe
        risultato = salvato

    errori = cp.con_errore(risultato)
    if errori.any():
        n_errori = cp.numero_posizioni(risultato[errori])
        st.warning(f"Per {n_errori} {'punto' if n_errori == 1 else 'punti'} il server del Catasto non ha risposto correttamente.")
        if st.button("Riprova questi punti", key=P + "riprova"):
            barra = st.progress(0.0, text="Nuovo tentativo…")
            risultato = cp.arricchisci(
                risultato, righe=errori,
                avanzamento=lambda i, n: barra.progress(i / n, text=f"Nuovo tentativo: {i} di {n}"))
            salvati[chiave]["risultato"] = risultato
            st.rerun()

    # --- ordine delle righe (dopo il salvataggio dei risultati, che restano nell'ordine del file): i candidati per
    #     nome del punto (es. «Codice Sito»), gli impianti per indirizzo ---
    colonna_ordine = "nome" if quale == "candidati" else (colonna_indirizzo(risultato.columns) or "nome")
    risultato = ordina(risultato, colonna_ordine)
    nome_ordine = risultato.attrs.get("colonne_originali", {}).get(colonna_ordine, colonna_ordine)

    # --- filtri degli impianti (con la colonna del gestore): valgono per tabella, riepilogo, cerchio e mappa ---
    vista, filtrato = risultato, False
    if impianti:
        st.markdown("**Filtra gli impianti**")
        scelti = {}
        colonne_filtro = st.columns(3)
        for dove, (ruolo, etichetta) in zip(colonne_filtro, (("gestore", "Gestori"), ("sistema", "Sistemi"),
                                                              ("frequenza", "Frequenze (MHz)"))):
            valori_filtro = cp.valori_per_filtro(risultato, impianti, ruolo)
            if valori_filtro:
                nome_filtro = f"filtro_{ruolo}_{impronta}_{impianti[ruolo]}"
                scelti[ruolo] = dove.multiselect(
                    etichetta, valori_filtro, default=[v for v in ricordo(nome_filtro, []) if v in valori_filtro],
                    placeholder="tutti", key=P + nome_filtro, on_change=memorizza, args=(nome_filtro, P + nome_filtro),
                    format_func=(lambda v: cp._elenco_numeri([v])) if ruolo == "frequenza" else str)
        vista = cp.filtra_impianti(risultato, impianti, scelti.get("gestore"), scelti.get("sistema"), scelti.get("frequenza"))
        filtrato = len(vista) < len(risultato)
        if vista.empty:
            st.warning("Nessuna riga corrisponde ai filtri scelti.")
            st.stop()
    posizioni_vista = cp.numero_posizioni(vista)

    # --- risultati ---
    st.subheader((f"Risultati ({len(vista)} punti)" if posizioni_vista == len(vista)
                  else f"Risultati ({len(vista)} righe in {posizioni_vista} posizioni)")
                 + (f" – filtrati, su {len(risultato)} righe" if filtrato else ""))
    t1, t2 = st.columns([3, 1])
    t1.caption(f"Righe in ordine alfabetico di «{md(nome_ordine)}»: per ordinarle diversamente, fai clic "
               "sull'intestazione di una colonna."
               + (f" Risultati del Catasto ottenuti alle {salvati[chiave]['ora']}: ricaricando questo file in "
                  "questa sessione ricompaiono subito, senza nuove interrogazioni." if interroga else ""))
    if interroga:
        t2.button("Rielabora", width="stretch", help="Interroga di nuovo il Catasto per tutti i punti",
                  key=P + "rielabora", on_click=lambda: stato.update(rielabora=chiave))
    # prima le colonne principali: sullo smartphone si vedono senza scorrere la tabella di lato;
    # le colonne del file con i loro nomi originali (es. "Codice Sito")
    da_mostrare = da_mostrare_in_tabella(cp.con_nomi_originali(vista))
    originali = vista.attrs.get("colonne_originali", {})
    prime = [originali.get(c, c) for c in dict.fromkeys((colonna_ordine, "nome", "foglio", "particella", "note"))
             if c in vista.columns]
    st.dataframe(da_mostrare, hide_index=True, width="stretch",
                 column_order=prime + [c for c in da_mostrare.columns if c not in prime])

    # download dei dati subito sotto la tabella che contengono
    base = senza_accenti(Path(nome_file).stem) + ("_filtrato" if filtrato else "")
    d1, d2, _ = st.columns(3)
    d1.download_button("Scarica Excel", cp.excel_bytes(vista), f"{base}_con_catasto.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       width="stretch", on_click="ignore")
    d2.download_button("Scarica CSV", cp.csv_bytes(vista), f"{base}_con_catasto.csv",
                       mime="text/csv", width="stretch", on_click="ignore")
    st.caption("Il CSV usa il punto e virgola come separatore e la virgola decimale: si apre direttamente con Excel in italiano.")

    # --- riepilogo degli impianti per gestore e per sito (con la colonna del gestore) ---
    if impianti:
        st.subheader("Riepilogo per gestore e per sito")
        anomali = cp.valori_anomali(vista, impianti)
        if len(anomali):
            quanti = "1 valore anomalo" if len(anomali) == 1 else f"{len(anomali)} valori anomali"
            st.warning(f"{quanti} nei dati: restano nel file, ma il riepilogo non li usa. Probabilmente sono errori "
                       "di battitura (es. una virgola mancante).")
            with st.expander(f"Valori anomali ({len(anomali)})"):
                st.dataframe(anomali, hide_index=True, width="stretch")
        per_gestore = cp.riepilogo_gestori(vista, impianti)
        per_sito = cp.riepilogo_siti(vista, impianti, descrizione)
        if nome_ordine in per_sito.columns:   # i siti in ordine di indirizzo, come le righe
            per_sito = ordina(per_sito, nome_ordine).reset_index(drop=True)
        st.markdown("**Per gestore**")
        st.dataframe(per_gestore, hide_index=True, width="stretch",
                     column_config={"Altezza mediana (m)": st.column_config.NumberColumn(format="%.1f")})
        st.markdown(f"**Per sito** ({len(per_sito)} siti, {int((per_sito['N. gestori'] > 1).sum())} condivisi da più "
                    "gestori" + (f"; in ordine di «{md(nome_ordine)}»" if nome_ordine in per_sito.columns else "") + ")")
        st.dataframe(per_sito, hide_index=True, width="stretch",
                     column_config={"Altezza max (m)": st.column_config.NumberColumn(format="%.1f"),
                                    "Latitudine": st.column_config.NumberColumn(format="%.6f"),
                                    "Longitudine": st.column_config.NumberColumn(format="%.6f")})
        r1, r2, _ = st.columns(3)
        r1.download_button("Scarica riepilogo (Excel)", cp.excel_fogli_bytes({"Gestori": per_gestore, "Siti": per_sito}),
                           f"{base}_riepilogo.xlsx", width="stretch", on_click="ignore",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        r2.download_button("Scarica siti (CSV)", cp.csv_bytes(per_sito), f"{base}_siti.csv",
                           mime="text/csv", width="stretch", on_click="ignore")
        st.caption("Antenne = righe del file. Un sito è una posizione: è condiviso se vi si trovano antenne di più "
                   "gestori. Frequenze in MHz, altezze in metri; l'Excel contiene le due tabelle in due fogli.")

    # --- cerchio intorno a uno dei punti: comandi sopra la mappa, elenco delle particelle sotto ---
    cerchio, tab_part = None, None
    st.subheader("Cerchio intorno a un punto")
    if st.toggle("Disegna sulla mappa un cerchio con centro in uno dei punti", value=ricordo("cerchio", False),
                 key=P + "cerchio", on_change=memorizza, args=("cerchio", P + "cerchio")):
        c1, c2 = st.columns([3, 1])
        # una voce per posizione (le righe con le stesse coordinate darebbero lo stesso cerchio);
        # il numero di riga distingue i punti con lo stesso nome (es. più candidati per lo stesso sito)
        righe_posizione = {}
        for j, pos in zip(vista.index, map(cp.posizione, vista["lat"], vista["lon"])):
            righe_posizione.setdefault(pos, []).append(j)
        altre_righe = {ii[0]: len(ii) - 1 for ii in righe_posizione.values()}

        def voce_centro(i):
            testo = cp._testo(vista.at[i, descrizione]) if descrizione else ""
            dettaglio = cp._accorcia(testo, 70) if testo else f"{vista.at[i, 'lat']:.5f}, {vista.at[i, 'lon']:.5f}"
            altre = altre_righe[i]
            return (f"{i + 1}. {vista.at[i, 'nome']} – {dettaglio}"
                    + (f" (e {altre} {'altra riga' if altre == 1 else 'altre righe'} nello stesso punto)" if altre else ""))

        centri, nome_centro = list(altre_righe), f"centro_{impronta}"
        i = c1.selectbox("Centro del cerchio", centri, format_func=voce_centro,
                         index=centri.index(ricordo(nome_centro, None)) if ricordo(nome_centro, None) in centri else 0,
                         key=P + nome_centro, on_change=memorizza, args=(nome_centro, P + nome_centro))
        raggio = c2.number_input("Raggio (m)", min_value=1, max_value=cp.MAX_RAGGIO_CERCHIO, value=ricordo("raggio", 100),
                                 step=10, key=P + "raggio", on_change=memorizza, args=("raggio", P + "raggio"))
        lat, lon, nome = float(vista.at[i, "lat"]), float(vista.at[i, "lon"]), str(vista.at[i, "nome"])
        cerchio = dict(lat=lat, lon=lon, raggio=raggio, nome=nome)
        troppo_grande = raggio > cp.MAX_RAGGIO_PARTICELLE
        includi = st.checkbox("Includi le particelle che cadono nel cerchio", disabled=troppo_grande,
                              value=ricordo("includi", False), key=P + "includi", on_change=memorizza,
                              args=("includi", P + "includi"),
                              help=f"Disponibile fino a {cp.MAX_RAGGIO_PARTICELLE} m di raggio: le particelle "
                                   "vengono scaricate dal servizio WFS del Catasto.")
        if troppo_grande:
            st.caption(f"Le particelle si possono includere con un raggio fino a {cp.MAX_RAGGIO_PARTICELLE} m.")
        elif includi:
            try:
                with st.spinner("Scarico le particelle dal Catasto…"):
                    tab_part, geo_part = particelle_nel_cerchio(lat, lon, raggio)
            except Exception as e:  # servizio non raggiungibile o in errore
                tab_part = None
                st.error(f"Non è stato possibile scaricare le particelle: {e}")
            else:
                cerchio["particelle"] = geo_part
                intere = int((tab_part["interamente_dentro"] == "sì").sum())
                st.markdown(f"**{len(tab_part)} particelle** nel cerchio, {intere} per intero: "
                            "l'elenco è sotto la mappa.")

    # colori dei gruppi decisi su tutti i punti: filtrando, ogni gruppo mantiene il suo colore
    ordine_gruppi = list(dict.fromkeys(risultato[gruppo].map(cp._testo))) if gruppo else None
    html_mappa = cp.crea_mappa(vista, cerchio, gruppo, descrizione, ordine_gruppi).get_root().render()
    if hasattr(st, "iframe"):
        st.iframe(html_mappa, height=620)
    else:  # versioni di Streamlit precedenti a st.iframe
        import streamlit.components.v1 as components
        components.html(html_mappa, height=620)

    # download della mappa subito sotto la mappa
    m1, _, _ = st.columns(3)
    m1.download_button("Scarica mappa (HTML)", html_mappa.encode("utf-8"), f"{base}_mappa.html",
                       mime="text/html", width="stretch", on_click="ignore")
    st.caption("La mappa HTML si apre con qualsiasi browser, senza installare nulla.")

    # --- elenco delle particelle nel cerchio, con i suoi download subito sotto ---
    if tab_part is not None:
        st.subheader(f"Particelle nel cerchio di {raggio} m intorno a {nome}")
        st.caption("Aree e distanze sono calcolate sulla mappa catastale: non sono le superfici catastali ufficiali.")
        prime_p = ["particella", "foglio", "quota_nel_cerchio_pct", "area_nel_cerchio_m2", "area_m2",
                   "interamente_dentro", "distanza_dal_centro_m"]
        st.dataframe(tab_part, hide_index=True, width="stretch",
                     column_order=prime_p + [c for c in tab_part.columns if c not in prime_p],
                     column_config={"quota_nel_cerchio_pct": "% nel cerchio", "area_nel_cerchio_m2": "m² nel cerchio",
                                    "area_m2": "area m²", "interamente_dentro": "per intero",
                                    "distanza_dal_centro_m": "distanza dal centro (m)"})
        da_esportare = cp.particelle_da_esportare(tab_part, nome, lat, lon, raggio)
        centro_breve = re.sub(r"[^\w-]+", "_", senza_accenti(nome)).strip("_")[:40]
        file_particelle = f"{base}_particelle_{centro_breve}_{raggio}m"
        p1, p2, _ = st.columns(3)
        p1.download_button("Scarica particelle (Excel)", cp.excel_bytes(da_esportare), f"{file_particelle}.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           width="stretch", on_click="ignore")
        p2.download_button("Scarica particelle (CSV)", cp.csv_bytes(da_esportare), f"{file_particelle}.csv",
                           mime="text/csv", width="stretch", on_click="ignore")


def scheda_candidati():
    scheda("candidati")


def scheda_impianti():
    scheda("impianti")


PAGINE = {
    "candidati": st.Page(scheda_candidati, title=SCHEDE["candidati"]["titolo"], icon=SCHEDE["candidati"]["icona"],
                         url_path="candidati", default=True),
    "impianti": st.Page(scheda_impianti, title=SCHEDE["impianti"]["titolo"], icon=SCHEDE["impianti"]["icona"],
                        url_path="impianti"),
}
pagina = st.navigation(list(PAGINE.values()), position="top")

with st.sidebar:
    st.header("Punti su mappa e Catasto")
    st.markdown(
        "**Due schede**, ognuna con il suo file: passando dall'una all'altra, file, scelte e risultati restano.\n"
        "- **Siti candidati** (es. file Iliad): comune, foglio e particella di ogni candidato, colori per codice "
        "sito, particelle in un cerchio.\n"
        "- **Impianti esistenti** (es. file ARPAC, con la colonna del gestore): in più il riepilogo per gestore e "
        "per sito, i filtri per gestore, sistema e frequenza, i siti condivisi e i valori anomali.\n\n"
        "**File**: CSV o Excel con il nome del punto e le coordinate, latitudine e longitudine (WGS84, in gradi "
        "decimali anche con la virgola o il simbolo °, oppure in gradi, primi e secondi) o x e y in metri "
        "(UTM WGS84/ETRS89 o ED50, Gauss-Boaga). Le colonne sono riconosciute da sole e si possono cambiare; "
        "le righe di titolo sopra l'intestazione vengono saltate; le altre colonne restano nei file scaricati. "
        f"Massimo {cp.MAX_PUNTI} posizioni diverse per file.\n\n"
        "**Mappa**\n"
        "- Le particelle compaiono da **zoom 17**, i numeri da **zoom 18**; dal pannello dei layer si accendono "
        "anche i **fabbricati** (da zoom 17) e le **strade e acque** (da zoom 14).\n"
        f"- Cerchio intorno a uno dei punti; con raggio fino a {cp.MAX_RAGGIO_PARTICELLE} m si trovano ed "
        "esportano le particelle che vi cadono.\n"
        "- Colori per gruppo, con la legenda nel pannello dei layer: il nome del punto se si ripete (al massimo "
        "12 gruppi), altrimenti il gestore; si può colorare per qualsiasi colonna.\n"
        "- Le righe con le stesse coordinate (es. più antenne di un impianto) hanno un solo segnaposto e il "
        "Catasto viene interrogato una volta sola.\n\n"
        "Il servizio non copre le province di Trento e Bolzano (catasto tavolare). Le coordinate vengono "
        "inviate al servizio WMS dell'Agenzia delle Entrate. Dati catastali: © Agenzia delle Entrate, licenza "
        "CC BY 4.0. Il risultato è indicativo e non sostituisce una visura catastale."
    )
    st.caption(f"Versione {VERSIONE}")

pagina.run()
