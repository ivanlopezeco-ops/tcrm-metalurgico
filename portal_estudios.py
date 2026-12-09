"""Manda los datos del TCRM al portal de Estudios Económicos de ADIMRA (series para socios).

El tablero del portal (/estudios/tableros/tcrm) es una app que recibe sus datos como series:
  tcrm-diario             diaria desde 2015-11: 28 bilaterales + ITCRM BCRA + Dólar
  tcrm-mensual            mensual desde 1997: las mismas columnas
  tcrm-oficiales-diario   las 24 canastas oficiales (IMPO y EXPO), diario
  tcrm-oficiales-mensual  las mismas, mensual
  tcrm-ponderaciones      una fila por canasta («IMPO|Autopartes»): peso de cada país, cobertura, peso, tipo (0 total, 1 familia, 2 rubro)
  tcrm-estado             fecha de la corrida (AAAAMMDD)
El portal admite hasta 40 columnas por serie y 8 series por tablero.

Corre en la acción diaria después de «Calcular y validar»: lee los datos ya calculados de publico/index.html
(no recalcula) y reemplaza las seis series. Las series se ven enseguida en lo publicado, sin aprobación.

Clave: variable ADIMRA_ESTUDIOS_KEY (secreto del repositorio). Sin clave, avisa y no hace nada.
Uso local: python portal_estudios.py [--csv carpeta]  (--csv solo escribe los CSV, sin mandar nada)
"""
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
URL = "https://www.adimra.org.ar/api/estudios/series/{slug}"
TIPOS = {"total": 0, "familia": 1, "rubro": 2}
COL_ITCRM, COL_DOLAR = "ITCRM BCRA", "Dólar"


def datos_publicados() -> dict:
    """Los mismos datos que lleva el tablero de Pages (window.DATOS de publico/index.html)."""
    html = (BASE / "publico" / "index.html").read_text(encoding="utf-8")
    cab = (BASE / "plantilla" / "cabecera.html").read_text(encoding="utf-8")
    if not html.startswith(cab):
        raise SystemExit("publico/index.html no empieza con plantilla/cabecera.html: revisar el corte de los datos")
    i = len(cab)
    return json.loads(html[i:html.index(";</script>", i)])


def _celda(v) -> str:
    return "" if v is None else repr(float(v)) if isinstance(v, float) else str(v)


def _temporal(d: dict, gran: str):
    mensual = gran == "mensual"
    bloque, grupos, oficiales = d[gran], d["grupos"], d["oficiales"][gran]
    dolar = (d.get("dolar") or {}).get(gran) or [None] * len(bloque["fechas"])
    nombres = list(oficiales.keys())
    bil = ["fecha;" + ";".join(grupos + [COL_ITCRM, COL_DOLAR])]
    ofi = ["fecha;" + ";".join(nombres)]
    for i, f in enumerate(bloque["fechas"]):
        et = f[:7] if mensual else f
        bil.append(et + ";" + ";".join(_celda(v) for v in [bloque["bil"][g][i] for g in grupos] + [bloque["itcrm"][i], dolar[i]]))
        ofi.append(et + ";" + ";".join(_celda(oficiales[n][i]) for n in nombres))
    return "\n".join(bil), "\n".join(ofi)


def series_csv(d: dict) -> dict:
    """Las seis series como CSV (separador ;, punto decimal)."""
    bd, od = _temporal(d, "diario")
    bm, om = _temporal(d, "mensual")
    pond = ["canasta;" + ";".join(d["grupos"] + ["cobertura", "peso", "tipo"])]
    for lado, entradas in d["presets"].items():
        for nombre, p in entradas.items():
            pond.append(f"{lado}|{nombre};" + ";".join(_celda(v) for v in list(p["w"]) + [p["cobertura"], p["peso"], TIPOS[p["tipo"]]]))
    return {
        "tcrm-diario": bd,
        "tcrm-mensual": bm,
        "tcrm-oficiales-diario": od,
        "tcrm-oficiales-mensual": om,
        "tcrm-ponderaciones": "\n".join(pond),
        "tcrm-estado": "dato;fecha\nactualizado;" + d["actualizado"].replace("-", ""),
    }


def validar(series: dict) -> None:
    for slug, csv in series.items():
        filas = csv.split("\n")
        cols = filas[0].count(";")
        if len(filas) < 2 or cols > 40 or any(f.count(";") != cols for f in filas):
            raise SystemExit(f"{slug}: CSV inválido ({len(filas)} filas, {cols} columnas)")


def mandar(slug: str, csv: str, clave: str) -> str:
    huella = hashlib.sha256(csv.encode("utf-8")).hexdigest()[:16]
    cuerpo = json.dumps({"modo": "reemplazar", "csv": csv}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(URL.format(slug=slug), data=cuerpo, method="POST", headers={
        "Authorization": f"Bearer {clave}",
        "Content-Type": "application/json",
        "Idempotency-Key": f"{slug}-{huella}",
        "User-Agent": "tcrm-actualizacion",
    })
    for intento in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                texto = r.read().decode("utf-8", "replace")
            try:
                return json.loads(texto).get("resumen") or texto[:200]
            except json.JSONDecodeError:
                return texto[:200]
        except urllib.error.HTTPError as e:
            detalle = e.read().decode("utf-8", "replace")[:500]
            if e.code < 500 or intento == 2:
                raise SystemExit(f"{slug}: el portal respondió HTTP {e.code}: {detalle}")
        except urllib.error.URLError as e:
            if intento == 2:
                raise SystemExit(f"{slug}: sin conexión con el portal ({e.reason})")
        time.sleep(10 * (intento + 1))
    return ""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    series = series_csv(datos_publicados())
    validar(series)
    if "--csv" in sys.argv:
        destino = Path(sys.argv[sys.argv.index("--csv") + 1])
        destino.mkdir(parents=True, exist_ok=True)
        for slug, csv in series.items():
            (destino / f"{slug}.csv").write_text(csv, encoding="utf-8", newline="\n")
        print(f"CSV escritos en {destino}")
        return 0
    clave = os.environ.get("ADIMRA_ESTUDIOS_KEY", "").strip()
    if not clave:
        print("::warning::Falta el secreto ADIMRA_ESTUDIOS_KEY: las series del portal no se actualizaron.")
        return 0
    for slug, csv in series.items():
        print(f"{slug}: {mandar(slug, csv, clave)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
