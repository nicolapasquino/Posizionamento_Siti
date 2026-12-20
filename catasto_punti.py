"""Funzioni comuni della web app: lettura dei punti, interrogazione del Catasto, mappa, esportazione.

Stessa logica di mappa_punti_v1.9.ipynb: le funzioni sono copiate identiche nel notebook,
quindi ogni modifica va riportata in entrambi (aggiornando le versioni).
Dati catastali: © Agenzia delle Entrate – licenza CC BY 4.0.
"""
from __future__ import annotations

import csv
import functools
import html
import io
import math
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import folium
import pandas as pd
import requests
from branca.element import MacroElement, Template
from folium.plugins import Fullscreen, MeasureControl
from shapely.geometry import MultiPolygon, Point, Polygon

WMS_URL = "https://wms.cartografia.agenziaentrate.gov.it/inspire/wms/ows01.php"
ATTR_CATASTO = "Cartografia catastale © Agenzia delle Entrate (CC BY 4.0)"
MAX_PUNTI = 1000          # posizioni diverse per file, per non sovraccaricare il servizio pubblico
MAX_RIGHE = 20000         # righe per file (più righe nella stessa posizione contano come un punto)
PARALLELI = 4             # richieste contemporanee al Catasto
WFS_URL = "https://wfs.cartografia.agenziaentrate.gov.it/inspire/wfs/owfs01.php"
MAX_RAGGIO_CERCHIO = 50000     # metri: raggio massimo del cerchio sulla mappa
MAX_RAGGIO_PARTICELLE = 500    # metri: oltre, troppe particelle da scaricare e disegnare

# nomi di colonna riconosciuti, confrontati senza maiuscole, accenti, spazi e punteggiatura
# ("Codice Sito" -> "codicesito"); l'ordine conta: vince il primo presente nel file
ALIAS = {
    "nome": ("nome", "name", "codicesito", "codice", "id", "punto", "denominazione", "descrizione"),
    "lat": ("lat", "latitudine", "latitude"),
    "lon": ("lon", "lng", "long", "longitudine", "longitude"),
    "x": ("x", "est", "easting", "xutm", "utmx", "utme", "coordx", "coordinatax", "xest"),
    "y": ("y", "nord", "northing", "yutm", "utmy", "utmn", "coordy", "coordinatay", "ynord"),
}
COLONNE_CATASTO = ["comune_belfiore", "foglio", "allegato", "sviluppo", "particella", "rif_catastale", "note"]
RIGHE_PER_INTESTAZIONE = 30    # l'intestazione si cerca tra le prime righe del foglio

# sistemi di riferimento delle coordinate piane x, y (in metri) più usati in Italia
SISTEMI = {
    "EPSG:32633": "WGS84 / ETRS89 – UTM fuso 33 (Italia centro-meridionale e orientale)",
    "EPSG:32632": "WGS84 / ETRS89 – UTM fuso 32 (Italia nord-occidentale, Sardegna)",
    "EPSG:32634": "WGS84 / ETRS89 – UTM fuso 34 (Salento orientale)",
    "EPSG:23033": "ED50 – UTM fuso 33",
    "EPSG:23032": "ED50 – UTM fuso 32",
    "EPSG:23034": "ED50 – UTM fuso 34",
    "EPSG:3004": "Monte Mario – Gauss-Boaga fuso Est",
    "EPSG:3003": "Monte Mario – Gauss-Boaga fuso Ovest",
}
NOMI_LAT_LON_CONVERTITE = {"lat": "latitudine (WGS84)", "lon": "longitudine (WGS84)"}


# ---------------------------------------------------------------------------
# Lettura
# ---------------------------------------------------------------------------
def _leggi_csv(dati: bytes) -> pd.DataFrame:
    """Il CSV così com'è, senza intestazione: anche con righe iniziali di descrizione più corte."""
    for codifica in ("utf-8-sig", "cp1252"):          # cp1252: CSV salvati da Excel italiano
        try:
            testo = dati.decode(codifica)
            break
        except UnicodeDecodeError:
            continue
    prime = testo.splitlines()[:RIGHE_PER_INTESTAZIONE]
    # separatore: quello che compare più volte in una delle prime righe (l'intestazione)
    sep = max((";", "\t", ","), key=lambda s: max((riga.count(s) for riga in prime), default=0))
    righe = list(csv.reader(io.StringIO(testo), delimiter=sep))
    larghezza = max((len(r) for r in righe), default=0)
    grezzo = pd.DataFrame([r + [""] * (larghezza - len(r)) for r in righe], dtype=object)
    return grezzo.apply(lambda c: c.map(lambda v: v.strip() if isinstance(v, str) else v)).replace("", None)


def _leggi_grezzo(dati: bytes, nome_file: str, foglio_excel=0) -> pd.DataFrame:
    """Il foglio così com'è, senza intestazione: una riga del DataFrame per ogni riga del file."""
    if nome_file.lower().endswith((".xlsx", ".xls")):
        try:   # calamine è molto più veloce con i fogli formattati su molte celle vuote
            return pd.read_excel(io.BytesIO(dati), sheet_name=foglio_excel, header=None, engine="calamine")
        except ImportError:   # python-calamine non installato: lettore predefinito
            return pd.read_excel(io.BytesIO(dati), sheet_name=foglio_excel, header=None)
    return _leggi_csv(dati)


def _celle(riga) -> list[str]:
    return [_testo(v).strip() for v in riga]


def trova_intestazione(grezzo: pd.DataFrame) -> int:
    """Indice (da 0) della riga di intestazione, tra le prime RIGHE_PER_INTESTAZIONE: la prima in cui si
    riconoscono le colonne delle coordinate (lat e lon, oppure x e y); altrimenti la prima riga piena
    almeno al 60% della più piena. Le righe sopra (titoli, descrizioni) vengono ignorate."""
    prime = grezzo.head(RIGHE_PER_INTESTAZIONE)
    for i, riga in prime.iterrows():
        trovate = riconosci_colonne([c for c in _celle(riga) if c])
        if {"lat", "lon"} <= trovate.keys() or {"x", "y"} <= trovate.keys():
            return int(i)
    piene = prime.notna().sum(axis=1)
    return int((piene >= 0.6 * piene.max()).idxmax()) if len(piene) and piene.max() else 0


def _leggi_tabella(dati: bytes, nome_file: str, foglio_excel=0, riga_intestazione=None) -> pd.DataFrame:
    """Il foglio a partire dalla riga di intestazione (`riga_intestazione` da 0; None = cercata da sola):
    nomi di colonna senza spazi in testa e in coda e tutti diversi (le ripetizioni diventano
    "x (2)", …), senza righe e colonne vuote. In df.attrs: "riga_intestazione" e "righe_sopra"."""
    grezzo = _leggi_grezzo(dati, nome_file, foglio_excel)
    if grezzo.empty:
        return pd.DataFrame()
    i = trova_intestazione(grezzo) if riga_intestazione is None else int(riga_intestazione)
    if not 0 <= i < len(grezzo):
        raise ValueError(f"La riga di intestazione {i + 1} non c'è: il foglio ha {len(grezzo)} righe")
    nomi, visti = [], {}
    for j, nome in enumerate(_celle(grezzo.iloc[i])):
        nome = nome or f"Colonna {j + 1}"
        visti[nome] = visti.get(nome, 0) + 1
        nomi.append(nome if visti[nome] == 1 else f"{nome} ({visti[nome]})")
    df = grezzo.iloc[i + 1:].copy()
    df.columns = nomi
    vuote = [c for j, c in enumerate(nomi) if c == f"Colonna {j + 1}" and df[c].isna().all()]
    df = df.drop(columns=vuote).dropna(how="all").reset_index(drop=True).infer_objects()
    df.attrs["riga_intestazione"] = i
    df.attrs["righe_sopra"] = [" ".join(c for c in _celle(grezzo.iloc[k]) if c) for k in range(i)]
    return df


def colonne_del_file(dati: bytes, nome_file: str, foglio_excel=0, riga_intestazione=None) -> list[str]:
    """Intestazioni delle colonne del file, nell'ordine."""
    return list(_leggi_tabella(dati, nome_file, foglio_excel, riga_intestazione).columns)


def _normalizza(nome) -> str:
    """Nome di colonna senza maiuscole, accenti, spazi e punteggiatura: 'Codice Sito' -> 'codicesito'."""
    testo = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", testo)


def riconosci_colonne(colonne) -> dict:
    """Colonne del file che contengono nome, latitudine e longitudine o coordinate piane x e y, es.
    {"nome": "Codice Sito", "lat": "Latitudine", "lon": "Longitudine"}; quelle non trovate mancano.

    Cerca prima i nomi di ALIAS, nell'ordine; poi, per lat e lon, l'unica colonna il cui nome
    inizia per "latitud" o per "longitud"/"lng" (es. "Latitudine WGS84").
    """
    colonne = list(colonne)
    norm = {c: _normalizza(c) for c in colonne}
    scelte = {}
    for std, alias in ALIAS.items():
        for a in alias:
            trovata = next((c for c in colonne if norm[c] == a and c not in scelte.values()), None)
            if trovata is not None:
                scelte[std] = trovata
                break
    for std, prefissi in (("lat", ("latitud",)), ("lon", ("longitud", "lng"))):
        if std not in scelte:
            candidate = [c for c in colonne if norm[c].startswith(prefissi) and c not in scelte.values()]
            if len(candidate) == 1:
                scelte[std] = candidate[0]
    return scelte


_NUMERI = re.compile(r"\d+(?:\.\d+)?")
_OVEST_SUD = re.compile(r"(^|[^A-Z])(S|W|O|SUD|OVEST|WEST)([^A-Z]|$)")


def gradi_decimali(valore):
    """Coordinata in gradi decimali; None se non si riesce a leggerla.

    Accetta numeri e testi come "40,7915", "40.791516°", "N 40.7915", "40°47'29.5\\"N",
    "40 47 29,5" (gradi, primi, secondi). S, W e O (ovest) o il segno meno la rendono negativa.
    """
    if valore is None or isinstance(valore, bool):
        return None
    if isinstance(valore, (int, float)):
        return None if math.isnan(valore) else float(valore)
    testo = str(valore).strip().upper().replace(",", ".")
    if not testo:
        return None
    try:                                    # numero semplice, anche con il simbolo dei gradi
        return float(testo.replace("°", "").replace("º", "").strip())
    except ValueError:
        pass
    numeri = [float(x) for x in _NUMERI.findall(testo)]
    if not 1 <= len(numeri) <= 3 or any(x >= 60 for x in numeri[1:]):
        return None
    gradi = numeri[0] + sum(x / 60 ** i for i, x in enumerate(numeri[1:], start=1))
    return -gradi if testo.startswith("-") or _OVEST_SUD.search(testo) else gradi


def numero(valore):
    """Numero da cella: 446951.99, "446951,99", "446.951,99", "4.515.028" (punti delle migliaia); None se illeggibile."""
    if valore is None or isinstance(valore, bool):
        return None
    if isinstance(valore, (int, float)):
        return None if math.isnan(valore) else float(valore)
    testo = re.sub(r"[\s 'm]", "", str(valore))
    if "," in testo and "." in testo:          # il separatore che viene per ultimo è quello decimale
        testo = testo.replace(".", "").replace(",", ".") if testo.rfind(",") > testo.rfind(".") else testo.replace(",", "")
    elif "," in testo:
        testo = testo.replace(",", ".") if testo.count(",") == 1 else testo.replace(",", "")
    elif testo.count(".") > 1:
        testo = testo.replace(".", "")
    try:
        valore = float(testo)
    except ValueError:
        return None
    return valore if math.isfinite(valore) else None


@functools.lru_cache(maxsize=None)
def _trasformazione(sistema: str):
    from pyproj import Transformer           # importata solo se servono coordinate piane
    return Transformer.from_crs(sistema, "EPSG:4326", always_xy=True)


def da_coordinate_piane(x, y, sistema: str):
    """Coordinate piane (metri) nel sistema EPSG indicato -> (lat, lon) WGS84, come array."""
    lon, lat = _trasformazione(sistema).transform(x, y)
    return lat, lon


def indovina_sistema(x, y) -> str:
    """Sistema di riferimento probabile dai valori: Gauss-Boaga se la x ha la falsa origine di
    1.500 km (fuso Ovest) o 2.520 km (fuso Est), altrimenti WGS84 UTM, scegliendo il fuso (33,
    32 o 34) che porta la maggior parte dei punti in Italia. Il datum (WGS84/ED50) non si può
    dedurre dai numeri: si propone WGS84/ETRS89, il più usato oggi."""
    xs = pd.Series([numero(v) for v in x], dtype=float).dropna()
    ys = pd.Series([numero(v) for v in y], dtype=float).dropna()
    if xs.empty or ys.empty:
        return "EPSG:32633"
    xm = xs.median()
    if 1_290_000 <= xm <= 1_850_000:
        return "EPSG:3003"
    if 2_300_000 <= xm <= 2_850_000:
        return "EPSG:3004"
    n = min(len(xs), len(ys), 200)
    migliore, quota = "EPSG:32633", -1.0
    for sistema in ("EPSG:32633", "EPSG:32632", "EPSG:32634"):
        lat, lon = da_coordinate_piane(xs.iloc[:n].to_numpy(), ys.iloc[:n].to_numpy(), sistema)
        dentro = float(((lat >= 35) & (lat <= 48) & (lon >= 6) & (lon <= 19)).mean())
        if dentro > quota + 1e-9:
            migliore, quota = sistema, dentro
    return migliore


def con_nomi_originali(df: pd.DataFrame) -> pd.DataFrame:
    """Rimette i nomi delle colonne del file (es. "Codice Sito" al posto di "nome")."""
    originali = df.attrs.get("colonne_originali", {})
    return df.rename(columns={k: v for k, v in originali.items() if k in df.columns and v not in df.columns})


def leggi_punti(dati: bytes, nome_file: str, foglio_excel=0, colonne=None,
                riga_intestazione=None) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """Legge un CSV (separatore ; , o tab) o un Excel. Restituisce (punti validi, righe scartate, avvisi).

    `foglio_excel`: foglio di lavoro da leggere (indice o nome), solo per i file Excel.
    `riga_intestazione`: riga (da 0) con i nomi delle colonne; None = cercata da sola (trova_intestazione).
    `colonne`: scelte, es. {"nome": "Codice Sito", "lat": "Latitudine", "lon": "Longitudine"} oppure, per le
    coordinate piane, {"tipo": "xy", "x": "x", "y": "y", "sistema": "EPSG:32633"}; quelle non indicate
    vengono riconosciute da sole, "nome": None numera i punti P1, P2, … "tipo" è "latlon" o "xy"
    (se manca: latlon quando si riconoscono latitudine e longitudine, altrimenti xy).
    Nei punti le colonne si chiamano nome, lat e lon (con le coordinate piane, lat e lon sono convertite
    in WGS84); le altre colonne del file restano com'erano. I nomi da mostrare sono in
    df.attrs["colonne_originali"] (vedi con_nomi_originali); in df.attrs["coordinate"] le scelte usate.
    """
    df = _leggi_tabella(dati, nome_file, foglio_excel, riga_intestazione)
    intestazione = {k: df.attrs.get(k) for k in ("riga_intestazione", "righe_sopra")}
    colonne = dict(colonne or {})
    tipo, sistema = colonne.pop("tipo", None), colonne.pop("sistema", None)
    scelte = riconosci_colonne(df.columns)
    for std, colonna in colonne.items():
        if colonna:
            if colonna not in df.columns:
                raise ValueError(f"La colonna «{colonna}» non c'è nel file. Colonne del file: {', '.join(df.columns)}")
            scelte[std] = colonna
        else:
            scelte.pop(std, None)
    if tipo is None:
        tipo = "latlon" if {"lat", "lon"} <= scelte.keys() or not {"x", "y"} <= scelte.keys() else "xy"
    for std in (("x", "y") if tipo == "latlon" else ("lat", "lon")):   # le coordinate dell'altro tipo non servono
        scelte.pop(std, None)
    richieste = (("lat", "latitudine"), ("lon", "longitudine")) if tipo == "latlon" else (("x", "coordinata x (Est)"), ("y", "coordinata y (Nord)"))
    mancanti = [nome for std, nome in richieste if std not in scelte]
    if mancanti:
        raise ValueError(f"Non trovo la colonna della {' né della '.join(mancanti)}. Colonne del file: {', '.join(df.columns)}")
    if len(set(scelte.values())) < len(scelte):
        raise ValueError("La stessa colonna è indicata per più usi (nome e coordinate)")

    avvisi = []
    if tipo == "xy":
        sistema = sistema or indovina_sistema(df[scelte["x"]], df[scelte["y"]])
        xs, ys = df[scelte["x"]].map(numero), df[scelte["y"]].map(numero)
        leggibili = xs.notna() & ys.notna()
        lat = pd.Series(float("nan"), index=df.index)
        lon = pd.Series(float("nan"), index=df.index)
        if leggibili.any():
            la, lo = da_coordinate_piane(xs[leggibili].to_numpy(float), ys[leggibili].to_numpy(float), sistema)
            lat[leggibili], lon[leggibili] = la, lo
        coordinate = pd.DataFrame({"lat": lat, "lon": lon})
        coordinate = coordinate.where(coordinate.apply(lambda s: s.map(math.isfinite)))
        if leggibili.any() and (xs[leggibili] > ys[leggibili]).mean() > 0.5:
            avvisi.append("Le colonne x e y sembrano invertite (in Italia la y, verso Nord, è maggiore della x). "
                          "Controlla il file.")
        x_scelta, y_scelta = scelte.pop("x"), scelte.pop("y")
    else:
        coordinate = None

    # una colonna che si chiama già nome, lat o lon ma non è quella scelta cambia nome (es. "lat (file)"),
    # e la scelta la segue: così funziona anche lo scambio, latitudine = "lon" e longitudine = "lat"
    originali = {std: col for std, col in scelte.items() if col != std}
    spostate = {c: f"{c} (file)" for c in df.columns if c in ("nome", "lat", "lon") and scelte.get(c) != c}
    df = df.rename(columns=spostate)
    df = df.rename(columns={spostate.get(col, col): std for std, col in scelte.items()})

    if "nome" not in scelte:
        df.insert(0, "nome", [f"P{i + 1}" for i in range(len(df))])
        avvisi.append("Nessuna colonna con il nome dei punti: i punti sono stati numerati P1, P2, …")
    df["nome"] = df["nome"].fillna("").astype(str).str.strip()

    if coordinate is None:                                   # latitudine e longitudine dal file
        coordinate = pd.DataFrame({c: df[c].map(gradi_decimali) for c in ("lat", "lon")}, index=df.index)
    else:                                                    # convertite dalle coordinate piane
        df["lat"], df["lon"] = coordinate["lat"], coordinate["lon"]
        originali.update(NOMI_LAT_LON_CONVERTITE)
    valide = coordinate.notna().all(axis=1)
    scartati = df[~valide].copy()
    df = df[valide].copy()
    for c in ("lat", "lon"):
        df[c] = coordinate.loc[valide, c].astype(float)
    df = df.reset_index(drop=True)
    usate = ({"tipo": "latlon", "lat": scelte["lat"], "lon": scelte["lon"]} if tipo == "latlon"
             else {"tipo": "xy", "x": x_scelta, "y": y_scelta, "sistema": sistema})
    for tabella in (df, scartati):
        tabella.attrs.update(colonne_originali=originali, coordinate=usate, **intestazione)

    fuori = ~(df["lat"].between(35, 48) & df["lon"].between(6, 19))
    if fuori.any():
        invertiti = df["lat"].between(6, 19) & df["lon"].between(35, 48)
        if tipo == "latlon" and invertiti[fuori].all():
            avvisi.append("Le colonne lat e lon sembrano invertite (la latitudine in Italia è tra 35 e 48). "
                          "Controlla il file.")
        elif tipo == "xy" and fuori.mean() > 0.5:
            n_fuori = int(fuori.sum())
            avvisi.append(f"{n_fuori} {'punto' if n_fuori == 1 else 'punti'} su {len(df)} "
                          f"{'cade' if n_fuori == 1 else 'cadono'} fuori dall'Italia: controlla il sistema "
                          "di riferimento (fuso e datum) e le colonne x e y.")
        else:
            avvisi.append(f"{int(fuori.sum())} punti sono fuori dall'Italia: per questi il Catasto non darà risultati.")
    return df, scartati, avvisi


# ---------------------------------------------------------------------------
# Interrogazione del Catasto (WMS GetFeatureInfo)
# ---------------------------------------------------------------------------
_RIGA = re.compile(r"<th[^>]*>([^<]+)</th>\s*<td>([^<]*)</td>")
_RIF = re.compile(r"^(?P<comune>[A-Z]\d{3})_(?P<foglio>\d{4})(?P<allegato>\w)(?P<sviluppo>\w)(?:\.(?P<particella>.+))?$")


def _feature_info(lat, lon, layer, d=0.0002, tentativi=10):
    """Interroga il WMS catastale nel punto (lat, lon). EPSG:4258 in WMS 1.3.0 => BBOX lat,lon.

    Il server a volte risponde con una ServiceException (con HTTP 200): va riconosciuta e si
    riprova. requests.get apre una connessione nuova a ogni chiamata, quindi ogni tentativo
    può arrivare a una macchina diversa del server.
    """
    params = dict(SERVICE="WMS", VERSION="1.3.0", REQUEST="GetFeatureInfo",
                  LAYERS=layer, QUERY_LAYERS=layer, STYLES="", CRS="EPSG:4258",
                  BBOX=f"{lat-d},{lon-d},{lat+d},{lon+d}", WIDTH=101, HEIGHT=101, I=50, J=50,
                  INFO_FORMAT="text/html", FEATURE_COUNT=1)
    for _ in range(tentativi):
        r = requests.get(WMS_URL, params=params, timeout=30)
        r.raise_for_status()
        if "ServiceException" not in r.text:
            return dict(_RIGA.findall(r.text))
        time.sleep(1)
    raise RuntimeError(f"il server catastale ha risposto con errore a tutti i {tentativi} tentativi")


def catasto(lat, lon):
    out = dict(comune_belfiore=None, foglio=None, allegato=None, sviluppo=None,
               particella=None, rif_catastale=None, note=None)
    try:
        part = _feature_info(lat, lon, "CP.CadastralParcel")
        rif = part.get("NationalCadastralReference")
        if not rif:  # punto su strada/acqua: niente particella, provo almeno il foglio
            zona = _feature_info(lat, lon, "CP.CadastralZoning")
            rif = zona.get("NationalCadastralZoningReference")
            out["note"] = "nessuna particella (strada, acque o area non censita)" if rif else "fuori copertura"
        if rif:
            out["rif_catastale"] = rif
            m = _RIF.match(rif)
            if m:
                g = m.groupdict()
                out.update(comune_belfiore=g["comune"], foglio=int(g["foglio"]),
                           allegato=g["allegato"], sviluppo=g["sviluppo"], particella=g["particella"])
    except Exception as e:
        out["note"] = f"errore: {e}"
    return out


def con_errore(df: pd.DataFrame) -> pd.Series:
    """Righe la cui interrogazione è fallita (da riprovare)."""
    if "note" not in df.columns:
        return pd.Series(False, index=df.index)
    return df["note"].fillna("").astype(str).str.startswith("errore")


def posizione(lat, lon) -> tuple:
    """Chiave di una posizione: righe con le stesse coordinate (es. più antenne di un impianto) coincidono."""
    return round(float(lat), 7), round(float(lon), 7)


def numero_posizioni(df: pd.DataFrame) -> int:
    """Posizioni distinte tra i punti."""
    return len({posizione(a, o) for a, o in zip(df["lat"], df["lon"])})


def arricchisci(df: pd.DataFrame, righe=None, avanzamento=None) -> pd.DataFrame:
    """Aggiunge le colonne catastali. `righe`: maschera delle righe da (ri)calcolare (default: tutte).
    Le righe nella stessa posizione (es. più antenne dello stesso impianto) sono interrogate una volta sola.
    `avanzamento(fatte, totale)` viene chiamata dopo ogni posizione."""
    df = df.copy()
    for c in COLONNE_CATASTO:
        if c not in df.columns:
            df[c] = None
    df[COLONNE_CATASTO] = df[COLONNE_CATASTO].astype(object)
    indici = df.index[pd.Series(righe, index=df.index).to_numpy()] if righe is not None else df.index
    posizioni = {}
    for i in indici:
        posizioni.setdefault(posizione(df.at[i, "lat"], df.at[i, "lon"]), []).append(i)
    with ThreadPoolExecutor(PARALLELI) as ex:
        futuri = {pos: ex.submit(catasto, df.at[ii[0], "lat"], df.at[ii[0], "lon"]) for pos, ii in posizioni.items()}
        for n, (pos, f) in enumerate(futuri.items(), start=1):
            esito = f.result()
            for i in posizioni[pos]:
                for c, v in esito.items():
                    df.at[i, c] = v
            if avanzamento:
                avanzamento(n, len(futuri))
    return df


# ---------------------------------------------------------------------------
# Riepilogo degli impianti (file come quelli ARPAC: una riga per antenna)
# ---------------------------------------------------------------------------
# colonne del riepilogo, riconosciute dal nome normalizzato (come in riconosci_colonne): prima i nomi
# uguali a un alias, poi quelli che iniziano con un alias (es. "Altezza centro elettrico [m]")
COLONNE_IMPIANTI = {
    "gestore": ("gestore", "operatore", "operator", "carrier", "titolare"),
    "sistema": ("sistema", "tecnologia", "technology"),
    "frequenza": ("frequenza", "frequency", "freq"),
    "altezza": ("altezzacentroelettrico", "altezza", "height"),
    "azimut": ("azimut", "azimuth"),
}
# valori plausibili (frequenze in MHz, altezze in metri, azimut in gradi da Nord): gli altri sono segnalati
# da valori_anomali ed esclusi dai calcoli
LIMITI_IMPIANTI = {"frequenza": (1, 100_000), "altezza": (0, 200), "azimut": (0, 360)}


def riconosci_colonne_impianti(colonne, escluse=()) -> dict:
    """Colonne del riepilogo, es. {"gestore": "Gestore", "sistema": "Sistema", "frequenza": "Frequenza",
    "altezza": "Altezza centro elettrico [m]", "azimut": "Azimut"}; quelle non trovate mancano.
    `escluse`: colonne già usate per altro (nome, coordinate)."""
    colonne = [c for c in colonne if c not in set(escluse)]
    norm = {c: _normalizza(c) for c in colonne}
    scelte = {}
    for ruolo, alias in COLONNE_IMPIANTI.items():
        libere = [c for c in colonne if c not in scelte.values()]
        trovata = next((c for a in alias for c in libere if norm[c] == a), None)
        if trovata is None:
            trovata = next((c for a in alias for c in libere if norm[c].startswith(a)), None)
        if trovata is not None:
            scelte[ruolo] = trovata
    return scelte


def _numeri(serie: pd.Series) -> pd.Series:
    return serie.map(numero).astype(float)


def _distinti(serie: pd.Series) -> list:
    """Valori di testo distinti e non vuoti, in ordine alfabetico."""
    return sorted({_testo(v).strip() for v in serie} - {""}, key=str.casefold)


def _elenco_numeri(valori) -> str:
    """Numeri distinti in ordine crescente, senza separatore delle migliaia: "694, 1800, 3700, 27000"."""
    distinti = sorted({float(v) for v in valori if pd.notna(v)})
    return ", ".join(str(int(v)) if v.is_integer() else f"{v:.1f}".replace(".", ",") for v in distinti)


def _valori_validi(df: pd.DataFrame, colonne: dict, ruolo: str):
    """Valori numerici della colonna del ruolo, con NaN al posto di quelli illeggibili o non plausibili;
    None se la colonna non è indicata."""
    if not colonne.get(ruolo):
        return None
    valori = _numeri(df[colonne[ruolo]])
    minimo, massimo = LIMITI_IMPIANTI[ruolo]
    return valori.where(valori.between(minimo, massimo))


def valori_anomali(df: pd.DataFrame, colonne: dict) -> pd.DataFrame:
    """Valori di frequenza, altezza e azimut illeggibili o fuori da LIMITI_IMPIANTI (es. un'altezza di 14403 m,
    probabilmente 14,403 scritto senza virgola): una riga per valore. Restano nel file, ma il riepilogo
    non li usa. `colonne`: come da riconosci_colonne_impianti."""
    righe = []
    for ruolo, (minimo, massimo) in LIMITI_IMPIANTI.items():
        colonna = colonne.get(ruolo)
        if not colonna:
            continue
        testo = df[colonna].map(_testo).str.strip()
        valori = _numeri(df[colonna])
        illeggibili = (testo != "") & valori.isna()
        fuori = valori.notna() & ~valori.between(minimo, massimo)
        for i in df.index[illeggibili | fuori]:
            righe.append({"Nome": _testo(df.at[i, "nome"]),
                          "Gestore": _testo(df.at[i, colonne["gestore"]]) if colonne.get("gestore") else "",
                          "Colonna": colonna, "Valore": testo[i],
                          "Problema": "non è un numero" if illeggibili[i]
                                      else f"fuori dall'intervallo {_numero(minimo)}–{_numero(massimo)}"})
    return pd.DataFrame(righe, columns=["Nome", "Gestore", "Colonna", "Valore", "Problema"])


def filtra_impianti(df: pd.DataFrame, colonne: dict, gestori=None, sistemi=None, frequenze=None) -> pd.DataFrame:
    """Le righe dei gestori, dei sistemi e delle frequenze indicati (None o vuoto = tutti), con gli
    indici e gli attrs dei punti."""
    tenute = pd.Series(True, index=df.index)
    for ruolo, scelti in (("gestore", gestori), ("sistema", sistemi)):
        if scelti and colonne.get(ruolo):
            tenute &= df[colonne[ruolo]].map(_testo).str.strip().isin({str(v).strip() for v in scelti})
    if frequenze and colonne.get("frequenza"):
        tenute &= _numeri(df[colonne["frequenza"]]).isin([float(f) for f in frequenze])
    out = df[tenute].copy()
    out.attrs = dict(df.attrs)
    return out


def valori_per_filtro(df: pd.DataFrame, colonne: dict, ruolo: str) -> list:
    """Valori tra cui filtrare: gestori e sistemi in ordine alfabetico, frequenze (numeri) in ordine crescente."""
    if not colonne.get(ruolo):
        return []
    if ruolo == "frequenza":
        return sorted(set(_numeri(df[colonne[ruolo]]).dropna()))
    return _distinti(df[colonne[ruolo]])


def _siti(df: pd.DataFrame) -> dict:
    """Posizione -> indici delle righe che vi si trovano, nell'ordine del file."""
    siti = {}
    for i, a, o in zip(df.index, df["lat"], df["lon"]):
        siti.setdefault(posizione(a, o), []).append(i)
    return siti


def riepilogo_gestori(df: pd.DataFrame, colonne: dict) -> pd.DataFrame:
    """Una riga per gestore: siti (posizioni distinte), quanti condivisi con altri gestori, antenne
    (righe del file), sistemi, frequenze e altezza mediana; in fondo il totale, in cui ogni sito conta
    una volta. Serve la colonna del gestore (`colonne`: come da riconosci_colonne_impianti)."""
    gestore = df[colonne["gestore"]].map(_testo).str.strip().replace("", "(senza valore)")
    siti = _siti(df)
    sito_di = {i: pos for pos, ii in siti.items() for i in ii}
    gestori_del_sito = {pos: set(gestore[ii]) for pos, ii in siti.items()}
    frequenze, altezze = _valori_validi(df, colonne, "frequenza"), _valori_validi(df, colonne, "altezza")

    def riga(nome, tenute):
        posizioni = {sito_di[i] for i in df.index[tenute.to_numpy()]}
        r = {"Gestore": nome, "Siti": len(posizioni),
             "di cui condivisi": sum(len(gestori_del_sito[p]) > 1 for p in posizioni), "Antenne": int(tenute.sum())}
        if colonne.get("sistema"):
            r["Sistemi"] = ", ".join(_distinti(df.loc[tenute, colonne["sistema"]]))
        if frequenze is not None:
            r["Frequenze (MHz)"] = _elenco_numeri(frequenze[tenute])
        if altezze is not None:
            r["Altezza mediana (m)"] = altezze[tenute].median()
        return r

    righe = sorted((riga(g, gestore == g) for g in gestore.unique()), key=lambda r: (-r["Siti"], r["Gestore"].casefold()))
    return pd.DataFrame(righe + [riga("Totale", gestore.notna())])


def riepilogo_siti(df: pd.DataFrame, colonne: dict, descrizione=None) -> pd.DataFrame:
    """Una riga per sito (posizione): nomi, descrizione, gestori, antenne (righe del file), sistemi,
    frequenze, altezza massima, azimut, comune, foglio e particella (se interrogati) e coordinate.
    Prima i siti con più gestori e più antenne. `descrizione`: nome interno della colonna (vedi
    scegli_colonne_mappa)."""
    frequenze, altezze, azimut = (_valori_validi(df, colonne, r) for r in ("frequenza", "altezza", "azimut"))
    nome_descrizione = df.attrs.get("colonne_originali", {}).get(descrizione, descrizione)
    righe = []
    for (lat, lon), ii in _siti(df).items():
        parte = df.loc[ii]
        nomi = list(dict.fromkeys(n for n in parte["nome"].map(_testo) if n))
        r = {"Sito": " / ".join(nomi[:3]) + (" …" if len(nomi) > 3 else "")}
        if descrizione:
            r[nome_descrizione] = next((t for t in parte[descrizione].map(_testo) if t), "")
        if colonne.get("gestore"):
            gestori = _distinti(parte[colonne["gestore"]])
            r["Gestori"], r["N. gestori"] = ", ".join(gestori), len(gestori)
        r["Antenne"] = len(ii)
        if colonne.get("sistema"):
            r["Sistemi"] = ", ".join(_distinti(parte[colonne["sistema"]]))
        if frequenze is not None:
            r["Frequenze (MHz)"] = _elenco_numeri(frequenze[ii])
        if altezze is not None:
            r["Altezza max (m)"] = altezze[ii].max()
        if azimut is not None:
            r["Azimut (°)"] = _elenco_numeri(azimut[ii])
        for c, titolo in (("comune_belfiore", "Comune (Belfiore)"), ("foglio", "Foglio"), ("particella", "Particella")):
            if c in df.columns:
                r[titolo] = _testo(parte[c].iloc[0])
        r["Latitudine"], r["Longitudine"] = lat, lon
        righe.append(r)
    out = pd.DataFrame(righe)
    if "Foglio" in out.columns:
        out["Foglio"] = pd.to_numeric(out["Foglio"], errors="coerce").astype("Int64")
    ordine = [c for c in ("N. gestori", "Antenne") if c in out.columns]
    return out.sort_values(ordine, ascending=False, kind="stable").reset_index(drop=True)


# ---------------------------------------------------------------------------
# Cerchio intorno a un punto: particelle che vi cadono (servizio WFS del Catasto)
# ---------------------------------------------------------------------------
_CRS_WFS = "urn:ogc:def:crs:EPSG::6706"     # RDN2008 (ETRF2000), ordine assi lat,lon
_GML = "{http://www.opengis.net/gml/3.2}"
_CP = "{http://mapserver.gis.umn.edu/mapserver}"
_NON_PARTICELLE = re.compile(r"^(STRADA|ACQUA)", re.IGNORECASE)   # strade e acque non sono particelle
COLONNE_PARTICELLE = ["comune_belfiore", "foglio", "allegato", "sviluppo", "particella", "rif_catastale",
                      "area_m2", "area_nel_cerchio_m2", "quota_nel_cerchio_pct", "interamente_dentro",
                      "distanza_dal_centro_m"]


def _piano_locale(lat0, lon0):
    """Coordinate piane in metri (x verso est, y verso nord) con origine in (lat0, lon0).

    Usa i raggi di curvatura dell'ellissoide GRS80 nell'origine: entro 1 km l'errore
    resta sotto 0,2 m, molto meno dell'accuratezza della cartografia catastale.
    """
    a, e2 = 6378137.0, 0.00669438002290
    s = math.sin(math.radians(lat0))
    w = math.sqrt(1 - e2 * s * s)
    kx = math.radians(1) * a / w * math.cos(math.radians(lat0))   # metri per grado di longitudine
    ky = math.radians(1) * a * (1 - e2) / w ** 3                   # metri per grado di latitudine
    return kx, ky


def _wfs_particelle(lat, lon, raggio_m, pagina=5000, tentativi=10):
    """Particelle nel quadrato circoscritto al cerchio: lista di (riferimento, etichetta, poligoni).

    Ogni poligono è una lista di anelli (esterno e buchi) di coppie (lat, lon). Scarica a pagine
    e, come per il WMS, riconosce le risposte di errore del server e riprova.
    """
    kx, ky = _piano_locale(lat, lon)
    dlat, dlon = 1.02 * raggio_m / ky, 1.02 * raggio_m / kx
    trovate, inizio = {}, 0
    while True:
        params = dict(SERVICE="WFS", VERSION="2.0.0", REQUEST="GetFeature", TYPENAMES="CP:CadastralParcel",
                      SRSNAME=_CRS_WFS, COUNT=pagina, STARTINDEX=inizio,
                      BBOX=f"{lat-dlat},{lon-dlon},{lat+dlat},{lon+dlon},{_CRS_WFS}")
        for _ in range(tentativi):
            r = requests.get(WFS_URL, params=params, timeout=120)
            r.raise_for_status()
            if "ExceptionReport" not in r.text[:2000]:
                break
            time.sleep(1)
        else:
            raise RuntimeError(f"il servizio WFS del Catasto ha risposto con errore a tutti i {tentativi} tentativi")
        radice = ET.fromstring(r.content)
        totale = radice.get("numberMatched", "unknown")   # "unknown" quando il server non lo calcola
        membri = 0
        for p in radice.iter(f"{_CP}CadastralParcel"):
            membri += 1
            poligoni = []
            for poly in p.iter(f"{_GML}Polygon"):
                anelli = []
                for pos in poly.iter(f"{_GML}posList"):
                    v = [float(x) for x in pos.text.split()]
                    anelli.append(list(zip(v[0::2], v[1::2])))
                poligoni.append(anelli)
            rif = p.findtext(f"{_CP}NATIONALCADASTRALREFERENCE")
            trovate[rif] = (rif, p.findtext(f"{_CP}LABEL"), poligoni)
        inizio += membri
        if membri == 0 or (totale.isdigit() and inizio >= int(totale)):
            return list(trovate.values())


def particelle_nel_cerchio(lat, lon, raggio_m):
    """Particelle catastali che cadono, anche solo in parte, nel cerchio di centro (lat, lon).

    Restituisce (tabella, geojson): la tabella ha una riga per particella con aree e distanze
    calcolate sulla geometria della mappa catastale (non sono le superfici catastali ufficiali);
    il GeoJSON serve per disegnarle sulla mappa. Strade e acque sono escluse.
    """
    if raggio_m > MAX_RAGGIO_PARTICELLE:
        raise ValueError(f"raggio troppo grande per cercare le particelle (massimo {MAX_RAGGIO_PARTICELLE} m)")
    kx, ky = _piano_locale(lat, lon)

    def piano(anello):
        return [((lo - lon) * kx, (la - lat) * ky) for la, lo in anello]

    centro = Point(0, 0)
    cerchio = centro.buffer(raggio_m, 64)
    righe, feats = [], []
    for rif, etichetta, poligoni in _wfs_particelle(lat, lon, raggio_m):
        if not poligoni or _NON_PARTICELLE.match(etichetta or ""):
            continue
        geom = MultiPolygon([Polygon(piano(p[0]), [piano(b) for b in p[1:]]) for p in poligoni])
        if not geom.is_valid:
            geom = geom.buffer(0)
        if geom.is_empty or not geom.intersects(cerchio):
            continue
        area, dentro = geom.area, geom.intersection(cerchio).area
        riga = dict(comune_belfiore=None, foglio=None, allegato=None, sviluppo=None, particella=etichetta,
                    rif_catastale=rif, area_m2=round(area, 1), area_nel_cerchio_m2=round(dentro, 1),
                    quota_nel_cerchio_pct=round(100 * dentro / area, 1) if area else None,
                    interamente_dentro="sì" if cerchio.contains(geom) else "no",
                    distanza_dal_centro_m=round(geom.distance(centro), 1))
        m = _RIF.match(rif or "")
        if m:
            riga.update(comune_belfiore=m["comune"], foglio=int(m["foglio"]),
                        allegato=m["allegato"], sviluppo=m["sviluppo"])
        righe.append(riga)
        feats.append({"type": "Feature",
                      "geometry": {"type": "MultiPolygon",
                                   "coordinates": [[[[lo, la] for la, lo in anello] for anello in p] for p in poligoni]},
                      "properties": {"particella": etichetta, "foglio": riga["foglio"], "rif_catastale": rif,
                                     "quota_nel_cerchio_pct": riga["quota_nel_cerchio_pct"],
                                     "interamente_dentro": riga["interamente_dentro"]}})
    tabella = pd.DataFrame(righe, columns=COLONNE_PARTICELLE)
    if len(tabella):
        ordine = pd.to_numeric(tabella["particella"], errors="coerce")
        tabella = (tabella.assign(_n=ordine).sort_values(["foglio", "_n", "particella"], na_position="last")
                   .drop(columns="_n").reset_index(drop=True))
    return tabella, {"type": "FeatureCollection", "features": feats}


# ---------------------------------------------------------------------------
# Mappa
# ---------------------------------------------------------------------------
class CrsWms4258(MacroElement):
    """Fa chiedere a un L.tileLayer.wms le immagini in EPSG:4258 (gradi).

    Il WMS catastale non offre EPSG:3857 (OpenStreetMap). Usa solo l'API pubblica di Leaflet:
    l'opzione `crs` viene letta quando il layer entra nella mappa, quindi se folium lo ha già
    aggiunto lo si toglie e lo si rimette. Il layer va creato con version="1.1.1" (BBOX lon,lat).
    """
    _template = Template("""
    {% macro script(this, kwargs) %}
    (function () {
        var lyr = {{ this.layer.get_name() }}, mappa = {{ this._parent.get_name() }};
        lyr.options.crs = L.extend({}, L.CRS.EPSG4326, {code: "EPSG:4258"});
        if (mappa.hasLayer(lyr)) { mappa.removeLayer(lyr); mappa.addLayer(lyr); }
    })();
    {% endmacro %}
    """)

    def __init__(self, layer):
        super().__init__()
        self._name = "CrsWms4258"
        self.layer = layer


# pannello dei layer (che fa da legenda) compatto: caratteri piccoli e righe fitte, per coprire meno mappa
_STILE_LEGENDA = """<style>
.leaflet-control-layers-expanded { padding: 3px 7px 3px 5px !important; }
.leaflet-control-layers-expanded label { font-size: 11.5px !important; line-height: 1.3 !important; margin: 0 !important; }
.leaflet-control-layers-selector { width: 11px; height: 11px; margin: 0 3px 0 0 !important; vertical-align: -1px; }
.leaflet-control-layers-separator { margin: 3px -7px 3px -5px !important; }
</style>"""


class AdattamentiMobile(MacroElement):
    """Rende la mappa comoda su smartphone e tablet; sul computer non cambia nulla.

    1. Sui dispositivi touch, quando la mappa è incorporata in una pagina (web app, notebook),
       un dito scorre la pagina e due dita spostano la mappa (plugin leaflet-gesture-handling,
       messaggi già in italiano). A schermo intero, o nella mappa HTML aperta da sola, un dito
       sposta la mappa come di consueto.
    2. Sugli schermi stretti, se le attribuzioni vanno su più righe e coprirebbero la scala
       grafica, la scala viene alzata sopra di esse.
    """
    _template = Template("""
    {% macro header(this, kwargs) %}
        <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/leaflet-gesture-handling@1.2.2/dist/leaflet-gesture-handling.min.css"/>
        <script src="https://cdn.jsdelivr.net/npm/leaflet-gesture-handling@1.2.2/dist/leaflet-gesture-handling.min.js"></script>
    {% endmacro %}
    {% macro script(this, kwargs) %}
    (function () {
        var mappa = {{ this._parent.get_name() }};
        var touch = L.Browser.mobile || (window.matchMedia && window.matchMedia("(pointer: coarse)").matches);
        var incorporata = window.self !== window.top;
        function gesti(schermoIntero) {
            if (!mappa.gestureHandling) { return; }
            if (touch && incorporata && !schermoIntero) { mappa.gestureHandling.enable(); }
            else { mappa.gestureHandling.disable(); }
        }
        gesti(false);
        mappa.on("enterFullscreen", function () { gesti(true); });
        mappa.on("exitFullscreen", function () { gesti(false); });

        function sistemaScala() {
            var att = mappa.attributionControl && mappa.attributionControl.getContainer();
            var sx = mappa.getContainer().querySelector(".leaflet-bottom.leaflet-left");
            if (!att || !sx) { return; }
            sx.style.bottom = "";
            var a = att.getBoundingClientRect(), s = sx.getBoundingClientRect();
            if (a.left < s.right && a.top < s.bottom) { sx.style.bottom = a.height + "px"; }
        }
        mappa.whenReady(sistemaScala);
        mappa.on("resize layeradd layerremove", function () { setTimeout(sistemaScala, 0); });
    })();
    {% endmacro %}
    """)

    def __init__(self):
        super().__init__()
        self._name = "AdattamentiMobile"


def _wms_catasto(nome, layers, opacity=1.0, min_zoom=0, show=True):
    return folium.WmsTileLayer(
        url=WMS_URL, layers=layers, fmt="image/png", transparent=True, version="1.1.1",
        name=nome, overlay=True, control=True, show=show, opacity=opacity,
        min_zoom=min_zoom, max_zoom=22, attr=ATTR_CATASTO)


def _testo(x) -> str:
    """Valore di cella come testo ('' se vuoto o NaN; 7.0 -> '7')."""
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return ""
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def _accorcia(testo: str, n: int = 60) -> str:
    return testo if len(testo) <= n else testo[: n - 1].rstrip() + "…"


# colori dei segnaposto (Leaflet.awesome-markers) e corrispondenti colori per la legenda
_COLORI_GRUPPI = [("red", "#d63e2a"), ("blue", "#38aadd"), ("green", "#72b026"), ("purple", "#d252b9"),
                  ("orange", "#f69730"), ("darkblue", "#00649f"), ("darkred", "#a23336"), ("cadetblue", "#436978"),
                  ("darkgreen", "#728224"), ("pink", "#ff91ea"), ("gray", "#575757"), ("black", "#303030")]
_COLORE_CONDIVISI = ("darkpurple", "#5b396b")    # siti con righe di più gruppi (es. più gestori)
_CONDIVISI = "\x00condivisi"                     # chiave del loro livello: non è un valore di cella
_PAROLE_DESCRIZIONE = ("indirizzo", "descrizione", "address", "ubicazione", "localita")


def scegli_colonne_mappa(df: pd.DataFrame, gruppo="auto", descrizione="auto"):
    """Colonne (nomi interni ai punti) per colorare i punti a gruppi e per descriverli sulla mappa.

    "auto": gruppo = il nome del punto, se si ripete (es. più candidati per lo stesso codice sito),
    altrimenti il gestore degli impianti (es. file ARPAC), purché i gruppi non siano più di 12, i colori
    disponibili;
    descrizione = la prima colonna il cui nome contiene indirizzo, descrizione, address, ubicazione
    o località. None = nessuna; altrimenti il nome della colonna nel file (es. "Codice Sito").
    """
    interni = {v: k for k, v in df.attrs.get("colonne_originali", {}).items()}

    def interna(colonna):
        colonna = interni.get(colonna, colonna)
        if colonna not in df.columns:
            raise ValueError(f"La colonna «{colonna}» non c'è tra i punti")
        return colonna

    if gruppo == "auto":   # la prima colonna i cui valori si ripetono, senza più gruppi dei colori disponibili
        gestore = riconosci_colonne_impianti(df.columns, escluse=("nome", "lat", "lon")).get("gestore")
        gruppo = next((c for c in ("nome", gestore) if c is not None
                       and df[c].map(_testo).nunique() < len(df)
                       and df[c].map(_testo).nunique() <= len(_COLORI_GRUPPI)), None)
    elif gruppo:
        gruppo = interna(gruppo)
    if descrizione == "auto":
        escluse = {"nome", "lat", "lon", gruppo, *COLONNE_CATASTO}
        descrizione = next((c for parola in _PAROLE_DESCRIZIONE for c in df.columns
                            if c not in escluse and parola in _normalizza(c)), None)
    elif descrizione:
        descrizione = interna(descrizione)
    return gruppo or None, descrizione or None


def _denominazioni_brevi(testi: dict, massimo: int = 24) -> dict:
    """Denominazioni accorciate per la legenda: senza le parole iniziali uguali nella maggior parte di esse
    (es. «Torre del Greco», il nome del comune) e al massimo `massimo` caratteri. Il testo completo resta
    nel popup e passando il mouse sulla voce della legenda."""
    parole = {k: str(v).split() for k, v in testi.items()}
    minuscole = {k: [w.casefold() for w in p] for k, p in parole.items()}
    prefisso = []
    while True:
        n, conta = len(prefisso), {}
        for p in minuscole.values():
            if len(p) > n + 1 and p[:n] == prefisso:   # dopo il prefisso deve restare almeno una parola
                conta[tuple(p[:n + 1])] = conta.get(tuple(p[:n + 1]), 0) + 1
        if not conta:
            break
        candidato, quante = max(conta.items(), key=lambda kv: kv[1])
        if quante < 2 or 2 * quante < len(parole):
            break
        prefisso = list(candidato)
    con_prefisso = [k for k, p in minuscole.items() if prefisso and p[:len(prefisso)] == prefisso and len(p) > len(prefisso)]
    if len({tuple(minuscole[k][len(prefisso):]) for k in con_prefisso}) < 2:   # senza il prefisso non si distinguono
        con_prefisso = []
    return {k: _accorcia(" ".join(p[len(prefisso):] if k in con_prefisso else p), massimo) for k, p in parole.items()}


def _colonna_etichetta_gruppo(df, gruppo, descrizione):
    """Colonna di testo uguale per tutti i punti di un gruppo e il cui nome contiene "denominazione"
    o "nome" (es. "Denominazione Sito" per i candidati di uno stesso "Codice Sito"); None se non c'è."""
    chiavi = df[gruppo].map(_testo)
    for c in df.columns:
        if c in ("lat", "lon", gruppo, descrizione) or c in COLONNE_CATASTO:
            continue
        if not any(p in _normalizza(c) for p in ("denominazione", "nome")) or pd.api.types.is_numeric_dtype(df[c]):
            continue
        if df[c].notna().any() and df.groupby(chiavi)[c].nunique(dropna=True).max() <= 1:
            return c
    return None


def _numero(x, decimali=0) -> str:
    """Numero all'italiana: 31415.9 -> '31.416', con decimali la virgola."""
    return f"{x:,.{decimali}f}".replace(",", "§").replace(".", ",").replace("§", ".")


def _aggiungi_cerchio(m, cerchio):
    """Disegna il cerchio e, se presenti, le particelle che vi cadono (sopra il cerchio, così
    restano cliccabili). `cerchio`: dict con lat, lon, raggio (m), nome e, facoltativo, particelle
    (GeoJSON di particelle_nel_cerchio)."""
    lat, lon, raggio = cerchio["lat"], cerchio["lon"], cerchio["raggio"]
    area = math.pi * raggio ** 2
    righe = [f"Cerchio di <b>{_numero(raggio, 0 if float(raggio).is_integer() else 1)} m</b> "
             f"intorno a <b>{html.escape(str(cerchio['nome']))}</b>",
             f"centro: lat {lat:.6f}, lon {lon:.6f}",
             f"area: {_numero(area)} m² ({_numero(area / 1e4, 2)} ha)"]
    particelle = cerchio.get("particelle")
    if particelle is not None:
        feats = particelle["features"]
        intere = sum(1 for f in feats if f["properties"]["interamente_dentro"] == "sì")
        righe.append(f"{len(feats)} particelle nel cerchio, {intere} per intero")
    gruppo = folium.FeatureGroup(name=f"Cerchio di {_numero(raggio)} m").add_to(m)
    folium.Circle([lat, lon], radius=raggio, color="#1f6feb", weight=2.5, fill=True, fill_opacity=0.08,
                  popup=folium.Popup("<br>".join(righe), max_width=320)).add_to(gruppo)
    folium.CircleMarker([lat, lon], radius=3, color="#1f6feb", fill=True, fill_opacity=1).add_to(gruppo)
    if particelle is not None and particelle["features"]:
        folium.GeoJson(
            particelle, name="Particelle nel cerchio",
            style_function=lambda f: {"color": "#b03a2e", "weight": 1.2, "fillColor": "#e74c3c",
                                      "fillOpacity": 0.4 if f["properties"]["interamente_dentro"] == "sì" else 0.15},
            highlight_function=lambda f: {"weight": 3, "fillOpacity": 0.6},
            tooltip=folium.GeoJsonTooltip(["particella", "foglio", "quota_nel_cerchio_pct"],
                                          aliases=["Particella", "Foglio", "% nel cerchio"]),
        ).add_to(m)
    kx, ky = _piano_locale(lat, lon)
    m.fit_bounds([[lat - raggio / ky, lon - raggio / kx], [lat + raggio / ky, lon + raggio / kx]], padding=(20, 20))


def crea_mappa(df: pd.DataFrame, cerchio=None, gruppo=None, descrizione=None, ordine_gruppi=None) -> folium.Map:
    """Mappa OSM/satellite con fogli e particelle catastali (fogli da zoom 12, particelle da 17).

    Fabbricati (da zoom 17) e strade e acque (da zoom 14) del Catasto sono disponibili
    nel pannello dei layer, spenti all'apertura. Con `cerchio` (vedi _aggiungi_cerchio) disegna
    anche il cerchio intorno a un punto e la mappa si centra su di esso.
    `gruppo` e `descrizione` (nomi interni, vedi scegli_colonne_mappa): con `gruppo` i punti dello
    stesso gruppo hanno lo stesso colore e ogni gruppo è una voce del pannello dei layer, che fa
    da legenda; la descrizione compare nel popup e nell'etichetta del segnaposto.
    `ordine_gruppi`: valori del gruppo nell'ordine che assegna i colori (default: come compaiono in df);
    passando quello di tutti i punti, un gruppo ha lo stesso colore anche se i punti sono filtrati.
    """
    m = folium.Map(location=[df["lat"].mean(), df["lon"].mean()], zoom_start=15,
                   tiles=None, control_scale=True, max_zoom=22)
    folium.TileLayer("OpenStreetMap", name="OpenStreetMap", max_zoom=22, max_native_zoom=19).add_to(m)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri World Imagery", name="Satellite (Esri)", max_zoom=22, max_native_zoom=19, show=False,
    ).add_to(m)
    for lyr in (_wms_catasto("Catasto – fogli", "CP.CadastralZoning", min_zoom=12),
                _wms_catasto("Catasto – particelle", "CP.CadastralParcel,codice_plla", opacity=0.8, min_zoom=17),
                _wms_catasto("Catasto – fabbricati", "fabbricati", opacity=0.6, min_zoom=17, show=False),
                _wms_catasto("Catasto – strade e acque", "strade,acque", opacity=0.6, min_zoom=14, show=False)):
        lyr.add_to(m)
        m.add_child(CrsWms4258(lyr))

    # punti: un solo livello rosso, oppure un livello per gruppo con il suo colore (la legenda).
    # Un segnaposto per posizione: le righe con le stesse coordinate (es. più antenne di un impianto)
    # sono riunite e il popup dice quante sono. Una posizione con righe di più gruppi (es. un sito
    # condiviso da più gestori) ha un segnaposto proprio, nel livello dei siti condivisi.
    chiavi = df[gruppo].map(_testo) if gruppo else pd.Series([None] * len(df), index=df.index, dtype=object)
    insiemi = {}                        # posizione -> righe (numeri di riga, da 0)
    for j, (a, o) in enumerate(zip(df["lat"], df["lon"])):
        insiemi.setdefault(posizione(a, o), []).append(j)
    gruppi_insieme = {pos: list(dict.fromkeys(chiavi.iloc[j] for j in rr)) for pos, rr in insiemi.items()}
    livelli, colori, etichetta = {}, {}, None
    if gruppo:
        etichetta = _colonna_etichetta_gruppo(df, gruppo, descrizione)
        nome_gruppo = df.attrs.get("colonne_originali", {}).get(gruppo, gruppo)
        esclusivi = [g[0] for g in gruppi_insieme.values() if len(g) == 1]
        ordine = list(dict.fromkeys([_testo(v) for v in (ordine_gruppi if ordine_gruppi is not None else [])]
                                    + list(chiavi)))
        denominazioni = {}     # gruppo -> denominazione (es. "Torre del Greco Balke"), accorciata in legenda
        for chiave, righe_gruppo in df.groupby(chiavi, sort=False):
            valori = righe_gruppo[etichetta].dropna() if etichetta else []
            if len(valori) and _testo(valori.iloc[0]).strip():
                denominazioni[chiave] = _testo(valori.iloc[0]).strip()
        brevi = _denominazioni_brevi(denominazioni)
        for chiave, righe_gruppo in df.groupby(chiavi, sort=False):
            colore, esadecimale = _COLORI_GRUPPI[ordine.index(chiave) % len(_COLORI_GRUPPI)]
            testo = completo = chiave or "(senza valore)"
            if chiave in denominazioni:
                testo, completo = f"{testo} – {brevi[chiave]}", f"{completo} – {denominazioni[chiave]}"
            voce = (f'<span title="{html.escape(completo)}"><span style="color:{esadecimale}">&#9679;</span> '
                    f'{html.escape(testo)} <span style="color:#777">({esclusivi.count(chiave)})</span></span>')
            livelli[chiave], colori[chiave] = folium.FeatureGroup(name=voce).add_to(m), colore
        condivisi = sum(len(g) > 1 for g in gruppi_insieme.values())
        if condivisi:
            voce = (f'<i class="fa fa-users" style="color:{_COLORE_CONDIVISI[1]}"></i> Condivisi da più '
                    f'«{html.escape(nome_gruppo)}» <span style="color:#777">({condivisi})</span>')
            livelli[_CONDIVISI] = folium.FeatureGroup(name=voce).add_to(m)
            colori[_CONDIVISI] = _COLORE_CONDIVISI[0]
    else:
        livelli[None] = folium.FeatureGroup(name="Punti").add_to(m)
    con_catasto = "rif_catastale" in df.columns
    for pos, righe_insieme in insiemi.items():
        gruppi_qui = gruppi_insieme[pos]
        chiave = gruppi_qui[0] if len(gruppi_qui) == 1 else _CONDIVISI
        r = df.iloc[righe_insieme[0]]
        nomi_insieme = list(dict.fromkeys(_testo(v) for v in df.iloc[righe_insieme]["nome"]))
        nome = html.escape(_testo(r["nome"]))
        testo_descrizione = _testo(r[descrizione]) if descrizione else ""
        righe = [f"<b>{nome}</b>"]
        if etichetta and chiave != _CONDIVISI and _testo(r[etichetta]):
            righe.append(html.escape(_testo(r[etichetta])))
        if testo_descrizione:
            righe.append(f"<i>{html.escape(testo_descrizione)}</i>")
        righe.append(f"lat {r['lat']:.6f}, lon {r['lon']:.6f}")
        if con_catasto:
            rif, part, note = (_testo(r[c]) for c in ("rif_catastale", "particella", "note"))
            if rif:
                righe.append(f"Comune <b>{html.escape(_testo(r['comune_belfiore']))}</b> · "
                             f"Foglio <b>{html.escape(_testo(r['foglio']))}</b>"
                             + (f" · Particella <b>{html.escape(part)}</b>" if part else ""))
            if note:
                righe.append(f"<i>{html.escape(note)}</i>")
        if len(righe_insieme) > 1:
            altri = [html.escape(n) for n in nomi_insieme[1:4]]
            righe.append(f"<i>{len(righe_insieme)} righe del file in questo punto</i>"
                         + (f" (altri nomi: {', '.join(altri)}{'…' if len(nomi_insieme) > 4 else ''})" if altri else ""))
        if chiave == _CONDIVISI:   # i gruppi presenti, con le loro righe
            quante = pd.Series([chiavi.iloc[j] for j in righe_insieme]).value_counts()
            righe.append(f"{html.escape(nome_gruppo)}: " + ", ".join(
                f"<b>{html.escape(k or '(senza valore)')}</b> ({n} {'riga' if n == 1 else 'righe'})"
                for k, n in quante.items()))
        folium.Marker(
            [r["lat"], r["lon"]],
            tooltip=nome + (f" – {html.escape(_accorcia(testo_descrizione))}" if testo_descrizione else "")
                    + (f" · {len(righe_insieme)} righe" if len(righe_insieme) > 1 else "")
                    + (f" · condiviso da {len(gruppi_qui)}" if chiave == _CONDIVISI else ""),
            popup=folium.Popup("<br>".join(righe), max_width=320),
            icon=folium.Icon(color=colori.get(chiave, "red"), icon="users" if chiave == _CONDIVISI else "map-marker",
                             prefix="fa"),
        ).add_to(livelli[chiave])

    if cerchio:
        _aggiungi_cerchio(m, cerchio)
    elif len(df) > 1:
        m.fit_bounds([[df["lat"].min(), df["lon"].min()], [df["lat"].max(), df["lon"].max()]], padding=(30, 30))
    m.get_root().header.add_child(folium.Element(_STILE_LEGENDA))
    folium.LayerControl(collapsed=False).add_to(m)
    MeasureControl(primary_length_unit="meters", primary_area_unit="sqmeters").add_to(m)
    Fullscreen().add_to(m)
    m.add_child(AdattamentiMobile())
    return m


# ---------------------------------------------------------------------------
# Esportazione
# ---------------------------------------------------------------------------
def _per_esportare(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in ("lat", "lon"):   # 7 decimali (circa 1 cm): senza le cifre in più delle conversioni
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce").round(7)
    out = con_nomi_originali(df)
    if "foglio" in out.columns:
        out["foglio"] = pd.to_numeric(out["foglio"], errors="coerce").astype("Int64")
    return out


def excel_bytes(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    _per_esportare(df).to_excel(buf, index=False)
    return buf.getvalue()


def excel_fogli_bytes(fogli: dict) -> bytes:
    """Excel con un foglio per tabella, es. {"Gestori": ..., "Siti": ...}."""
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as scrittore:
        for nome, tabella in fogli.items():
            _per_esportare(tabella).to_excel(scrittore, sheet_name=str(nome)[:31], index=False)
    return buf.getvalue()


def particelle_da_esportare(tabella: pd.DataFrame, nome, lat, lon, raggio_m) -> pd.DataFrame:
    """Tabella delle particelle nel cerchio con, in testa, centro e raggio del cerchio."""
    out = tabella.copy()
    for i, (colonna, valore) in enumerate((("centro", nome), ("lat_centro", lat), ("lon_centro", lon),
                                           ("raggio_m", raggio_m))):
        out.insert(i, colonna, valore)
    return out


def csv_bytes(df: pd.DataFrame) -> bytes:
    """CSV per Excel in italiano: separatore ';', virgola decimale, UTF-8 con BOM."""
    return _per_esportare(df).to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")
