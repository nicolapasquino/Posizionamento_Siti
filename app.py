"""Web app: punti da CSV/Excel su mappa OpenStreetMap + Catasto, con comune, foglio e particella.

Avvio locale:   streamlit run app.py
"""
import hashlib
import re
from pathlib import Path

import streamlit as st

import catasto_punti as cp

VERSIONE = "1.5.1"

st.set_page_config(page_title="Punti e Catasto", page_icon="🗺️", layout="wide")

# Nasconde il "Download as CSV" della barra delle tabelle di Streamlit: produce un CSV con la virgola
# come separatore, che Excel in italiano apre in una sola colonna. Restano i pulsanti dell'app.
st.markdown('<style>[data-testid="stElementToolbar"] button[aria-label="Download as CSV"]{display:none !important}</style>',
            unsafe_allow_html=True)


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
try:
    colonne_file = cp.colonne_del_file(dati, file.name)
except Exception as e:  # file illeggibile
    st.error(f"Impossibile leggere il file: {e}")
    st.stop()

# --- colonne da usare: riconosciute da sole, modificabili ---
auto = cp.riconosci_colonne(colonne_file)
NUMERA = "(nessuna: numera i punti P1, P2, …)"
NESSUNA = "(nessuna)"
riquadro_colonne = st.expander("Colonne usate", expanded=not {"lat", "lon"} <= auto.keys())
with riquadro_colonne:
    st.caption("Riconosciute automaticamente: puoi sceglierne altre. "
               "Le altre colonne del file restano com'erano e finiscono nei file scaricati.")
    k1, k2, k3 = st.columns(3)
    opzioni_nome = [NUMERA] + colonne_file
    col_nome = k1.selectbox("Nome del punto", opzioni_nome, key=f"col_nome_{impronta}",
                            index=opzioni_nome.index(auto["nome"]) if "nome" in auto else 0)
    col_lat = k2.selectbox("Latitudine", colonne_file, key=f"col_lat_{impronta}", placeholder="scegli la colonna",
                           index=colonne_file.index(auto["lat"]) if "lat" in auto else None)
    col_lon = k3.selectbox("Longitudine", colonne_file, key=f"col_lon_{impronta}", placeholder="scegli la colonna",
                           index=colonne_file.index(auto["lon"]) if "lon" in auto else None)
if col_lat is None or col_lon is None:
    st.warning("Indica nel riquadro «Colonne usate» quali colonne contengono latitudine e longitudine.")
    st.stop()
scelte = {"nome": None if col_nome == NUMERA else col_nome, "lat": col_lat, "lon": col_lon}

try:
    punti, scartati, avvisi = cp.leggi_punti(dati, file.name, colonne=scelte)
except Exception as e:  # colonne non valide
    st.error(f"Impossibile leggere il file: {e}")
    st.stop()

# --- colonne per la mappa: colori per gruppo e descrizione (non richiedono una nuova elaborazione) ---
gruppo_auto, descrizione_auto = cp.scegli_colonne_mappa(punti)
originali = punti.attrs.get("colonne_originali", {})
with riquadro_colonne:
    k4, k5 = st.columns(2)
    opzioni = [NESSUNA] + colonne_file
    predefinito = lambda c: opzioni.index(originali.get(c, c)) if c and originali.get(c, c) in opzioni else 0
    col_gruppo = k4.selectbox("Colora i punti per", opzioni, index=predefinito(gruppo_auto), key=f"col_gruppo_{impronta}",
                              help="I punti con lo stesso valore hanno lo stesso colore; la legenda è nel pannello dei "
                                   "layer della mappa. Di solito: il nome, quando si ripete (es. più candidati per sito).")
    col_descrizione = k5.selectbox("Descrizione del punto", opzioni, index=predefinito(descrizione_auto),
                                   key=f"col_descrizione_{impronta}",
                                   help="Compare nel popup, passando sopra il segnaposto e nell'elenco dei centri del cerchio.")
try:
    gruppo, descrizione = cp.scegli_colonne_mappa(punti, None if col_gruppo == NESSUNA else col_gruppo,
                                                  None if col_descrizione == NESSUNA else col_descrizione)
except ValueError:  # es. scelta la colonna di latitudine o longitudine
    gruppo, descrizione = gruppo_auto, descrizione_auto

for a in avvisi:
    st.warning(a)
if len(scartati):
    st.warning(f"{len(scartati)} righe senza coordinate valide sono state scartate:")
    st.dataframe(cp.con_nomi_originali(scartati), hide_index=True)
if punti.empty:
    st.error("Nessun punto con coordinate valide.")
    st.stop()
if len(punti) > cp.MAX_PUNTI:
    st.error(f"Il file contiene {len(punti)} punti: il massimo è {cp.MAX_PUNTI}. Dividilo in più file.")
    st.stop()

# --- elaborazione (una sola volta per file e opzione; i pulsanti di download non la ripetono) ---
chiave = (impronta, interroga, tuple(scelte.items()))
if st.session_state.get("chiave") != chiave:
    st.info(f"{len(punti)} punti letti.")
    if not st.button("Elabora", type="primary"):
        st.stop()
    risultato = punti
    if interroga:
        barra = st.progress(0.0, text="Interrogazione del Catasto…")
        risultato = cp.arricchisci(
            punti, avanzamento=lambda i, n: barra.progress(i / n, text=f"Interrogazione del Catasto: {i} di {n}"))
        barra.empty()
    st.session_state.update(chiave=chiave, risultato=risultato)
    st.rerun()  # ridisegna la pagina senza il pulsante Elabora

risultato = st.session_state["risultato"]

errori = cp.con_errore(risultato)
if errori.any():
    st.warning(f"Per {int(errori.sum())} punti il server del Catasto non ha risposto correttamente.")
    if st.button("Riprova questi punti"):
        barra = st.progress(0.0, text="Nuovo tentativo…")
        risultato = cp.arricchisci(
            risultato, righe=errori,
            avanzamento=lambda i, n: barra.progress(i / n, text=f"Nuovo tentativo: {i} di {n}"))
        st.session_state["risultato"] = risultato
        st.rerun()

# --- risultati ---
st.subheader(f"Risultati ({len(risultato)} punti)")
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

# --- cerchio intorno a uno dei punti ---
cerchio = None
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
            st.error(f"Non è stato possibile scaricare le particelle: {e}")
        else:
            cerchio["particelle"] = geo_part
            intere = int((tab_part["interamente_dentro"] == "sì").sum())
            st.markdown(f"**{len(tab_part)} particelle** cadono nel cerchio, {intere} per intero. "
                        "Aree e distanze sono calcolate sulla mappa catastale: non sono le superfici catastali ufficiali.")
            prime_p = ["particella", "foglio", "quota_nel_cerchio_pct", "area_nel_cerchio_m2", "area_m2",
                       "interamente_dentro", "distanza_dal_centro_m"]
            st.dataframe(tab_part, hide_index=True, width="stretch",
                         column_order=prime_p + [c for c in tab_part.columns if c not in prime_p],
                         column_config={"quota_nel_cerchio_pct": "% nel cerchio", "area_nel_cerchio_m2": "m² nel cerchio",
                                        "area_m2": "area m²", "interamente_dentro": "per intero",
                                        "distanza_dal_centro_m": "distanza dal centro (m)"})
            if st.checkbox("Esporta l'elenco delle particelle"):
                da_esportare = cp.particelle_da_esportare(tab_part, nome, lat, lon, raggio)
                breve = re.sub(r"[^\w-]+", "_", nome).strip("_")[:40]
                nome_file = f"{base}_particelle_{breve}_{raggio}m"
                d1, d2 = st.columns(2)
                d1.download_button("Scarica particelle (Excel)", cp.excel_bytes(da_esportare), f"{nome_file}.xlsx",
                                   mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                   width="stretch", on_click="ignore")
                d2.download_button("Scarica particelle (CSV)", cp.csv_bytes(da_esportare), f"{nome_file}.csv",
                                   mime="text/csv", width="stretch", on_click="ignore")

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
