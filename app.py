"""Web app: punti da CSV/Excel su mappa OpenStreetMap + Catasto, con comune, foglio e particella.

Avvio locale:   streamlit run app.py
"""
import hashlib
import io
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

import catasto_punti as cp

VERSIONE = "1.7.0"

st.set_page_config(page_title="Punti e Catasto", page_icon="🗺️", layout="wide")

# Nasconde il "Download as CSV" della barra delle tabelle di Streamlit: produce un CSV con la virgola
# come separatore, che Excel in italiano apre in una sola colonna. Restano i pulsanti dell'app.
st.markdown('<style>[data-testid="stElementToolbar"] button[aria-label="Download as CSV"]{display:none !important}</style>',
            unsafe_allow_html=True)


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
def tabella_file(dati: bytes, nome_file: str, foglio):
    """Il file così com'è (un foglio), per scegliere e verificare le colonne: letto una volta sola."""
    return cp._leggi_tabella(dati, nome_file, foglio)


@st.cache_data(show_spinner=False, max_entries=20)
def particelle_nel_cerchio(lat, lon, raggio):
    """Come cp.particelle_nel_cerchio, ma ricorda i risultati: cambiare altre opzioni non ripete il download."""
    return cp.particelle_nel_cerchio(lat, lon, raggio)


st.title("Punti su mappa e Catasto")
st.markdown(
    "Carica un file **CSV** o **Excel** con una colonna per il **nome** del punto e due per "
    "**latitudine** e **longitudine** (WGS84). Le colonne vengono riconosciute da sole (per esempio "
    "`nome` o `Codice Sito`, `lat` o `Latitudine`, `lon` o `Longitudine`) e si possono cambiare; "
    "le altre colonne del file restano nei file scaricati. Le coordinate possono essere in gradi "
    "decimali, anche con la virgola o il simbolo `°`, oppure in gradi, primi e secondi. "
    "L'app mostra i punti sulla mappa e, per ciascuno, ricava dal Catasto "
    "**comune (codice Belfiore), foglio e particella**."
)

with st.sidebar:
    st.header("Informazioni")
    st.markdown(
        "- Le particelle compaiono sulla mappa da **zoom 17**, i numeri da **zoom 18**.\n"
        "- Dal pannello dei layer si accendono anche i **fabbricati** (da zoom 17) e le **strade e acque** "
        "(da zoom 14) del Catasto.\n"
        f"- Si può disegnare un cerchio intorno a uno dei punti e, con raggio fino a {cp.MAX_RAGGIO_PARTICELLE} m, "
        "trovare ed esportare le particelle che vi cadono.\n"
        "- Se i nomi dei punti si ripetono (es. più candidati per lo stesso sito), i punti dello stesso gruppo "
        "hanno lo stesso colore: la legenda è nel pannello dei layer della mappa.\n"
        "- Il servizio non copre le province di Trento e Bolzano (catasto tavolare).\n"
        "- Le coordinate vengono inviate al servizio WMS dell'Agenzia delle Entrate.\n"
        f"- Massimo {cp.MAX_PUNTI} punti per file.\n\n"
        "Dati catastali: © Agenzia delle Entrate, licenza CC BY 4.0. "
        "Il risultato è indicativo e non sostituisce una visura catastale."
    )
    st.caption(f"Versione {VERSIONE}")

file = st.file_uploader("File dei punti", type=["csv", "txt", "xlsx", "xls"])
interroga = st.checkbox("Ricava comune, foglio e particella dal Catasto", value=True)
if file is None:
    st.stop()

dati = file.getvalue()
impronta = hashlib.sha1(dati).hexdigest()
NUMERA = "(nessuna: numera i punti P1, P2, …)"
NESSUNA = "(nessuna)"


def md(testo) -> str:
    """Testo del file mostrato in un'etichetta Markdown senza che _ * [ ] ecc. lo formattino."""
    return re.sub(r"([\\`*_\[\]{}<>#|~])", r"\\\1", str(testo))


# Le scelte del riquadro sono conservate in una memoria propria (st.session_state["scelte_file"]), non nello
# stato dei selettori: quello di un selettore che sparisce (cambiando file) e poi ricompare non è affidabile.
# Per lo stesso motivo lo stato dei selettori degli altri file viene eliminato e ogni selettore riceve
# sempre la voce da mostrare.
memoria = st.session_state.setdefault("scelte_file", {})       # (impronta, foglio) -> {ruolo: colonna}
memoria_fogli = st.session_state.setdefault("fogli_scelti", {})  # impronta -> foglio scelto
firme = st.session_state.setdefault("firme_file", {})          # (impronta, foglio) -> colonne del file
versioni = st.session_state.setdefault("versione_selettori", {})  # cambia quando l'app reimposta le scelte
for vecchia in [k for k in st.session_state.keys() if str(k).startswith("foglio_") and impronta not in str(k)]:
    del st.session_state[vecchia]

# --- foglio di lavoro: per gli Excel con più fogli, il primo in cui si riconoscono le coordinate ---
try:
    fogli = fogli_excel(dati) if file.name.lower().endswith((".xlsx", ".xls")) else []
    if len(fogli) > 1:
        chiave_foglio = f"foglio_{impronta}"
        con_coordinate = [f for f in fogli
                          if {"lat", "lon"} <= cp.riconosci_colonne(tabella_file(dati, file.name, f).columns).keys()]
        foglio = memoria_fogli.get(impronta, (con_coordinate or fogli)[0])
    else:
        foglio = 0
    tabella = tabella_file(dati, file.name, foglio)
except Exception as e:  # file illeggibile
    st.error(f"Impossibile leggere il file: {e}")
    st.stop()
colonne_file = list(tabella.columns)
auto = cp.riconosci_colonne(colonne_file)

# --- scelte attuali: quelle fatte su questo file; per un file appena caricato, quelle fatte a mano su un file
#     con le stesse colonne in questa sessione (A); altrimenti quelle automatiche ---
# un nuovo nome dei selettori (versione) quando l'app reimposta le scelte: la pagina li ricrea da zero
K = {r: f"col_{r}_{impronta}_{foglio}_v{versioni.get((impronta, foglio), 0)}"
     for r in ("nome", "lat", "lon", "gruppo", "descrizione")}
for vecchia in [k for k in st.session_state.keys() if str(k).startswith("col_") and k not in K.values()]:
    del st.session_state[vecchia]
opzioni_nome, opzioni = [NUMERA] + colonne_file, [NESSUNA] + colonne_file
firma = tuple(colonne_file)                                   # file con le stesse colonne = stessa firma
firme[(impronta, foglio)] = firma
ricordate = st.session_state.setdefault("scelte_ricordate", {}).get(firma, {})
di_questo_file = memoria.get((impronta, foglio), {})
valide = {"nome": opzioni_nome, "lat": colonne_file, "lon": colonne_file, "gruppo": opzioni, "descrizione": opzioni}


def valore(ruolo, predefinito):
    for fonte in (di_questo_file, ricordate):
        if fonte.get(ruolo) in valide[ruolo]:
            return fonte[ruolo]
    return predefinito


def imposta(ruolo, colonna):
    """Una scelta fatta dall'utente: vale per questo file e viene ricordata per i file con le stesse colonne."""
    memoria.setdefault((impronta, foglio), {})[ruolo] = colonna
    st.session_state["scelte_ricordate"].setdefault(firma, {})[ruolo] = colonna


def ricorda(ruolo):
    """Chiamata quando l'utente cambia un selettore."""
    imposta(ruolo, st.session_state[K[ruolo]])


def nuovi_selettori():
    versioni[(impronta, foglio)] = versioni.get((impronta, foglio), 0) + 1


def scelte_automatiche():
    """Dimentica le scelte fatte a mano per tutti i file con queste colonne."""
    st.session_state["scelte_ricordate"].pop(firma, None)
    for file_foglio in [f for f, c in firme.items() if c == firma]:
        memoria.pop(file_foglio, None)
    nuovi_selettori()


def scegli_foglio():
    memoria_fogli[impronta] = st.session_state[chiave_foglio]


col_nome = valore("nome", auto.get("nome", NUMERA))
col_lat, col_lon = valore("lat", auto.get("lat")), valore("lon", auto.get("lon"))
scelte = {"nome": None if col_nome == NUMERA else col_nome, "lat": col_lat, "lon": col_lon}

punti, scartati, avvisi, problema = None, None, [], None
usate = [c for c in scelte.values() if c]
if col_lat is None or col_lon is None:
    problema = "Indica quali colonne contengono latitudine e longitudine."
elif len(set(usate)) < len(usate):
    problema = "La stessa colonna è indicata per più usi: nome, latitudine e longitudine devono essere colonne diverse."
else:
    try:
        punti, scartati, avvisi = cp.leggi_punti(dati, file.name, foglio_excel=foglio, colonne=scelte)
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
invertite = punti is not None and len(punti) > 0 and \
    (punti["lat"].between(6, 19) & punti["lon"].between(35, 48)).mean() > 0.5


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
        testo += " (si ripetono: utili per i colori)"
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


def scambia_coordinate():
    imposta("lat", col_lon)
    imposta("lon", col_lat)
    nuovi_selettori()


def selettore(dove, etichetta, opzioni_ruolo, ruolo, attuale, **kw):
    """Selectbox che mostra sempre la scelta attuale; quando l'utente la cambia, viene ricordata
    per questo file e per i file con le stesse colonne."""
    indice = opzioni_ruolo.index(attuale) if attuale in opzioni_ruolo else None
    return dove.selectbox(etichetta, opzioni_ruolo, index=indice, key=K[ruolo], on_change=ricorda, args=(ruolo,), **kw)


# --- riquadro: riepilogo nel titolo, aperto da solo quando c'è qualcosa da controllare ---
da_controllare = bool(problema or avvisi or (scartati is not None and len(scartati)) or (punti is not None and punti.empty))
parti = ([f"foglio «{md(foglio)}»"] if len(fogli) > 1 else []) + [
    "nome = " + ("numerazione P1, P2, …" if col_nome == NUMERA else md(col_nome)),
    f"lat = {md(col_lat) if col_lat else '?'}", f"lon = {md(col_lon) if col_lon else '?'}"]
if col_gruppo != NESSUNA:
    parti.append(f"colori per {md(col_gruppo)}")
if col_descrizione != NESSUNA:
    parti.append(f"descrizione = {md(col_descrizione)}")
if ricordate:
    parti.append("scelte ricordate")
with st.expander(("⚠️ " if da_controllare else "") + "Colonne usate: " + " · ".join(parti), expanded=da_controllare):
    st.caption("Riconosciute automaticamente: puoi sceglierne altre. Nome, colori e descrizione si aggiornano "
               "subito; cambiare foglio, latitudine o longitudine richiede una nuova elaborazione. "
               "Le altre colonne del file restano com'erano e finiscono nei file scaricati.")
    if ricordate:
        r1, r2 = st.columns([3, 1])
        r1.info("Alcune scelte sono state fatte a mano su un file con le stesse colonne e vengono ricordate "
                "per tutta la sessione.")
        r2.button("Torna alle scelte automatiche", on_click=scelte_automatiche, width="stretch")
    if len(fogli) > 1:
        if st.session_state.get(chiave_foglio, foglio) != foglio:
            del st.session_state[chiave_foglio]
        st.selectbox("Foglio di lavoro", fogli, index=fogli.index(foglio), key=chiave_foglio, on_change=scegli_foglio)
    k1, k2, k3 = st.columns(3)
    selettore(k1, "Nome del punto", opzioni_nome, "nome", col_nome)
    k1.caption(verifica_nome())
    selettore(k2, "Latitudine", colonne_file, "lat", col_lat, placeholder="scegli la colonna")
    k2.caption(verifica_coordinata(col_lat, 35, 48))
    selettore(k3, "Longitudine", colonne_file, "lon", col_lon, placeholder="scegli la colonna")
    k3.caption(verifica_coordinata(col_lon, 6, 19))
    if invertite:
        st.button("Scambia latitudine e longitudine", on_click=scambia_coordinate)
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
    if problema:
        st.error(problema)
    for a in avvisi:
        st.warning(a)
    if scartati is not None and len(scartati):
        st.warning(f"{len(scartati)} righe senza coordinate valide sono state scartate:")
        st.dataframe(cp.con_nomi_originali(scartati), hide_index=True)

if problema:
    st.stop()
if punti.empty:
    st.error("Nessun punto con coordinate valide: controlla le colonne nel riquadro «Colonne usate».")
    st.stop()
if len(punti) > cp.MAX_PUNTI:
    st.error(f"Il file contiene {len(punti)} punti: il massimo è {cp.MAX_PUNTI}. Dividilo in più file.")
    st.stop()

# --- elaborazione: solo per file, foglio, coordinate o scelta del Catasto mai elaborati in questa sessione ---
# (nome, colori e descrizione no: i risultati del Catasto dipendono solo dalle coordinate). I risultati
# degli ultimi RISULTATI_RICORDATI file restano in memoria (B): ricaricando un file non si rielabora.
RISULTATI_RICORDATI = 5
salvati = st.session_state.setdefault("risultati_salvati", {})
chiave = (impronta, foglio, interroga, col_lat, col_lon)
rielabora = st.session_state.pop("rielabora", None) == chiave
if chiave not in salvati or rielabora:
    if not rielabora:
        st.info(f"{len(punti)} punti letti.")
        if not st.button("Elabora", type="primary"):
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
    n_errori = int(errori.sum())
    st.warning(f"Per {n_errori} {'punto' if n_errori == 1 else 'punti'} il server del Catasto non ha risposto correttamente.")
    if st.button("Riprova questi punti"):
        barra = st.progress(0.0, text="Nuovo tentativo…")
        risultato = cp.arricchisci(
            risultato, righe=errori,
            avanzamento=lambda i, n: barra.progress(i / n, text=f"Nuovo tentativo: {i} di {n}"))
        salvati[chiave]["risultato"] = risultato
        st.rerun()

# --- risultati ---
st.subheader(f"Risultati ({len(risultato)} punti)")
if interroga:
    t1, t2 = st.columns([3, 1])
    t1.caption(f"Risultati del Catasto ottenuti alle {salvati[chiave]['ora']}: ricaricando questo file in questa "
               "sessione ricompaiono subito, senza nuove interrogazioni.")
    t2.button("Rielabora", width="stretch", help="Interroga di nuovo il Catasto per tutti i punti",
              on_click=lambda: st.session_state.update(rielabora=chiave))
# prima le colonne principali: sullo smartphone si vedono senza scorrere la tabella di lato;
# le colonne del file con i loro nomi originali (es. "Codice Sito")
da_mostrare = cp.con_nomi_originali(risultato)
originali = risultato.attrs.get("colonne_originali", {})
prime = [originali.get(c, c) for c in ("nome", "foglio", "particella", "note") if c in risultato.columns]
st.dataframe(da_mostrare, hide_index=True, width="stretch",
             column_order=prime + [c for c in da_mostrare.columns if c not in prime])

# download dei dati subito sotto la tabella che contengono
base = Path(file.name).stem
d1, d2, _ = st.columns(3)
d1.download_button("Scarica Excel", cp.excel_bytes(risultato), f"{base}_con_catasto.xlsx",
                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                   width="stretch", on_click="ignore")
d2.download_button("Scarica CSV", cp.csv_bytes(risultato), f"{base}_con_catasto.csv",
                   mime="text/csv", width="stretch", on_click="ignore")
st.caption("Il CSV usa il punto e virgola come separatore e la virgola decimale: si apre direttamente con Excel in italiano.")

# --- cerchio intorno a uno dei punti: comandi sopra la mappa, elenco delle particelle sotto ---
cerchio, tab_part = None, None
st.subheader("Cerchio intorno a un punto")
if st.toggle("Disegna sulla mappa un cerchio con centro in uno dei punti", key="cerchio_attivo"):
    c1, c2 = st.columns([3, 1])
    # il numero di riga distingue i punti con lo stesso nome (es. più candidati per lo stesso sito)
    def voce_centro(i):
        testo = cp._testo(risultato.at[i, descrizione]) if descrizione else ""
        dettaglio = cp._accorcia(testo, 70) if testo else f"{risultato.at[i, 'lat']:.5f}, {risultato.at[i, 'lon']:.5f}"
        return f"{i + 1}. {risultato.at[i, 'nome']} – {dettaglio}"

    i = c1.selectbox("Centro del cerchio", risultato.index, format_func=voce_centro)
    raggio = c2.number_input("Raggio (m)", min_value=1, max_value=cp.MAX_RAGGIO_CERCHIO, value=100, step=10)
    lat, lon, nome = float(risultato.at[i, "lat"]), float(risultato.at[i, "lon"]), str(risultato.at[i, "nome"])
    cerchio = dict(lat=lat, lon=lon, raggio=raggio, nome=nome)
    troppo_grande = raggio > cp.MAX_RAGGIO_PARTICELLE
    includi = st.checkbox("Includi le particelle che cadono nel cerchio", disabled=troppo_grande,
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

html_mappa = cp.crea_mappa(risultato, cerchio, gruppo, descrizione).get_root().render()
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
    breve = re.sub(r"[^\w-]+", "_", nome).strip("_")[:40]
    nome_file = f"{base}_particelle_{breve}_{raggio}m"
    p1, p2, _ = st.columns(3)
    p1.download_button("Scarica particelle (Excel)", cp.excel_bytes(da_esportare), f"{nome_file}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       width="stretch", on_click="ignore")
    p2.download_button("Scarica particelle (CSV)", cp.csv_bytes(da_esportare), f"{nome_file}.csv",
                       mime="text/csv", width="stretch", on_click="ignore")
