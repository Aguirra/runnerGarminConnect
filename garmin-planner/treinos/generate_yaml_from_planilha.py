from __future__ import annotations

import re
from pathlib import Path
from datetime import timedelta
import pandas as pd
import yaml

from .rules_manager import load_rules


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_XLSX = ROOT / "data" / "Plano_Treino_Corrida_42km.xlsx"
DEFAULT_OUT = ROOT / "data" / "exports" / "garmin_plano.yaml"



def _contains_any(text: str, keywords: list[str]) -> bool:
    return any(kw and kw.lower() in text for kw in keywords or [])


def slugify(s: str) -> str:
    s = str(s).lower()
    s = re.sub(r"[’']", "", s)
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s


def build_workout_name(semana: int, date_yyyy_mm_dd: str, dia: str, treino: str, detalhes: str) -> str:
    dia3 = slugify(dia)[:3]
    treino10 = slugify(treino)[:10]
    det = (detalhes or "").replace("–", "-")
    token = ""
    m = re.search(r"(\d+\s*(?:-\s*\d+)?\s*km)", det.lower())
    if m:
        token = m.group(1).replace(" ", "")
    m2 = re.search(r"(\d+x\d+\s*(?:m|km))", det.lower().replace(" ", ""))
    if m2:
        token = m2.group(1)
    if not token:
        token = slugify(det)[:12] if det else "treino"
    return f"S{semana:02d}_{date_yyyy_mm_dd}_{dia3}_{treino10}_{token}".replace("__", "_")[:60]


def parse_details_to_steps(detalhes: str) -> list[dict]:
    """
    Converte o campo 'Detalhes' da planilha num formato compatível com o garmin_planner.

    Regras práticas (você pode ajustar no YAML gerado depois):

    1) Rodagens/longões em km
       - "6 km" -> warmup: lap, run: 6000m, cooldown: lap
       - "6-7 km" -> usa o maior valor (7 km)

    2) Intervalos em metros
       - "4x400m" -> warmup 15min, repeat(4){run:400m, recovery:90sec}, cooldown 10min
       - "4x400m (1'30 descanso)" -> recovery calculado
       - também aceita espaços variados: "4 x 400 m"

    3) Intervalos em km
       - "3x1 km" / "3x1km" -> warmup 15min, repeat(3){run:1000m, recovery:2min}, cooldown 10min

    4) Strides (configurável em treinos/rules.yaml)
       - "6 km strides" -> run:6000m + repeat(4){run:100m, recovery:60sec}
       - "6 km + 4x100m strides" -> respeita reps/dist
       - Se citar strides mas não trouxer reps/dist, usa default do rules.yaml (por padrão 4x100m)

    5) Progressivo (configurável em treinos/rules.yaml)
       - "8 km progressivo" -> divide em 3 blocos (ex 60/30/10) somando o total
         Ex default: 4.8km + 2.4km + 0.8km

    6) Fartlek (configurável em treinos/rules.yaml)
       - "10x1min fartlek" -> warmup, repeat(10){run:60sec, recovery:60sec}, cooldown
       - "10x(1min/1min) fartlek" -> idem
       - Se não especificar reps/tempos, usa defaults do rules.yaml

    Fallback
       - se não reconhecer, gera "30min" para não quebrar o fluxo.
    """
    rules = load_rules()

    det = str(detalhes or "").strip()
    det_norm = det.replace("–", "-").replace("’", "'").lower()
    det_norm = re.sub(r"\s+", " ", det_norm)  # normaliza espaços

    # -------------------------
    # 4) STRIDES
    # -------------------------
    strides_cfg = rules.get("strides", {})
    strides_kw = strides_cfg.get("keywords", ["stride", "strides"])

    # Ex: "6 km + 4x100m strides"
    m_strides_full = re.search(
        r"(\d+)\s*km\s*(?:\+|\+?\s*)\s*(\d+)\s*x\s*(\d+)\s*m\s*strides\b",
        det_norm
    )
    if m_strides_full:
        base_km = int(m_strides_full.group(1))
        reps = int(m_strides_full.group(2))
        dist = int(m_strides_full.group(3))
        rec = str(strides_cfg.get("default_recovery", "60sec"))
        return [
            {"warmup": "lap"},
            {"run": f"{base_km*1000}m"},
            {f"repeat({reps})": [{"run": f"{dist}m"}, {"recovery": rec}]},
            {"cooldown": "lap"},
        ]

    # Ex: "6 km strides" / "6 km + strides"
    if _contains_any(det_norm, strides_kw):
        m_base = re.search(r"(\d+)\s*km\b", det_norm)
        if m_base:
            base_km = int(m_base.group(1))
            reps = int(strides_cfg.get("default_reps", 4))
            dist = int(strides_cfg.get("default_dist_m", 100))
            rec = str(strides_cfg.get("default_recovery", "60sec"))
            return [
                {"warmup": "lap"},
                {"run": f"{base_km*1000}m"},
                {f"repeat({reps})": [{"run": f"{dist}m"}, {"recovery": rec}]},
                {"cooldown": "lap"},
            ]

    # -------------------------
    # 6) FARTLEK
    # -------------------------
    fart_cfg = rules.get("fartlek", {})
    fart_kw = fart_cfg.get("keywords", ["fartlek"])
    if _contains_any(det_norm, fart_kw):
        warm = str(fart_cfg.get("warmup", "10min"))
        cool = str(fart_cfg.get("cooldown", "10min"))
        reps = int(fart_cfg.get("default_reps", 10))
        on = str(fart_cfg.get("default_on", "60sec"))
        off = str(fart_cfg.get("default_off", "60sec"))

        # padrões comuns: "10x1min", "10x(1min/1min)", "10 x 60s"
        m_rep = re.search(r"(\d+)\s*x\s*\(?\s*(\d+)\s*(min|m|sec|s)\s*(?:/|\s*,\s*|\s+)\s*(\d+)\s*(min|m|sec|s)?\s*\)?", det_norm)
        if m_rep:
            reps = int(m_rep.group(1))
            a = int(m_rep.group(2)); a_unit = m_rep.group(3)
            b = int(m_rep.group(4)); b_unit = m_rep.group(5) or a_unit

            def to_sec(val:int, unit:str)->str:
                unit = unit.lower()
                if unit in ("min","m"):
                    return f"{val}min"
                return f"{val}sec"

            on = to_sec(a, a_unit)
            off = to_sec(b, b_unit)
        else:
            m_rep_simple = re.search(r"(\d+)\s*x\s*(\d+)\s*(min|m|sec|s)\b", det_norm)
            if m_rep_simple:
                reps = int(m_rep_simple.group(1))
                v = int(m_rep_simple.group(2)); u = m_rep_simple.group(3)
                on = f"{v}min" if u in ("min","m") else f"{v}sec"
                off = on  # simétrico

        return [
            {"warmup": warm},
            {f"repeat({reps})": [{"run": on}, {"recovery": off}]},
            {"cooldown": cool},
        ]

    # -------------------------
    # 2) INTERVALOS EM METROS
    # -------------------------
    m = re.search(r"(\d+)\s*x\s*(\d+)\s*m\b", det_norm)
    if m:
        reps = int(m.group(1))
        dist = int(m.group(2))
        rec = "90sec"

        # Descanso: "(1'30 descanso)" | "(1:30 descanso)" | "(90s descanso)" | "(2 min descanso)"
        mrec_mmss = re.search(r"\((\d+)\s*[':]\s*(\d+)\s*(?:desc|descan)", det_norm)
        if mrec_mmss:
            rec = f"{int(mrec_mmss.group(1))*60 + int(mrec_mmss.group(2))}sec"
        else:
            mrec_sec = re.search(r"\((\d+)\s*s\s*(?:desc|descan)", det_norm)
            if mrec_sec:
                rec = f"{int(mrec_sec.group(1))}sec"
            else:
                mrec_min = re.search(r"\((\d+)\s*min\s*(?:desc|descan)", det_norm)
                if mrec_min:
                    rec = f"{int(mrec_min.group(1))}min"

        return [
            {"warmup": "15min"},
            {f"repeat({reps})": [{"run": f"{dist}m"}, {"recovery": rec}]},
            {"cooldown": "10min"},
        ]

    # -------------------------
    # 3) INTERVALOS EM KM
    # -------------------------
    m = re.search(r"(\d+)\s*x\s*(\d+)\s*km\b", det_norm)
    if m:
        reps = int(m.group(1))
        km = int(m.group(2))
        return [
            {"warmup": "15min"},
            {f"repeat({reps})": [{"run": f"{km*1000}m"}, {"recovery": "2min"}]},
            {"cooldown": "10min"},
        ]

    # -------------------------
    # 5) PROGRESSIVO
    # -------------------------
    prog_cfg = rules.get("progressivo", {})
    prog_kw = prog_cfg.get("keywords", ["progressivo", "progressiva"])
    if _contains_any(det_norm, prog_kw):
        mkm = re.search(r"(\d+)\s*km\b", det_norm)
        if mkm:
            km = int(mkm.group(1))
            total_m = km * 1000
            split = prog_cfg.get("split_pct", [60, 30, 10])
            # garante 3 partes
            if not (isinstance(split, list) and len(split) == 3 and sum(int(x) for x in split) == 100):
                split = [60, 30, 10]
            a = total_m * int(split[0]) // 100
            b = total_m * int(split[1]) // 100
            c = total_m - a - b
            warm = str(prog_cfg.get("warmup", "lap"))
            cool = str(prog_cfg.get("cooldown", "lap"))
            return [
                {"warmup": warm},
                {"run": f"{a}m"},
                {"run": f"{b}m"},
                {"run": f"{c}m"},
                {"cooldown": cool},
            ]

    # -------------------------
    # 1) RODAGEM/LONGÃO EM KM
    # -------------------------
    mrange = re.search(r"(\d+)\s*-\s*(\d+)\s*km\b", det_norm)
    if mrange:
        km = int(mrange.group(2))  # usa o maior valor da faixa
        return [{"warmup": "lap"}, {"run": f"{km*1000}m"}, {"cooldown": "lap"}]

    mkm = re.search(r"(\d+)\s*km\b", det_norm)
    if mkm:
        km = int(mkm.group(1))
        return [{"warmup": "lap"}, {"run": f"{km*1000}m"}, {"cooldown": "lap"}]

    # -------------------------
    # Fallback
    # -------------------------
    return [{"warmup": "lap"}, {"run": "30min"}, {"cooldown": "lap"}]




def generate(xlsx_path: Path, out_yaml: Path) -> None:
    # Tenta o nome padrão da aba. Se não existir, cai para a primeira.
    try:
        df = pd.read_excel(xlsx_path, sheet_name="Plano de Corrida")
    except ValueError:
        df = pd.read_excel(xlsx_path, sheet_name=0)  # primeira aba
    df["Data"] = pd.to_datetime(df["Data"], dayfirst=True)
    df = df.sort_values("Data")

    start = df["Data"].min()
    end = df["Data"].max()

    workouts: dict[str, list[dict]] = {}
    date_to_name: dict[str, str] = {}

    for _, row in df.iterrows():
        date_str = row["Data"].strftime("%Y-%m-%d")
        name = build_workout_name(int(row["Semana"]), date_str, row["Dia"], row["Treino"], row.get("Detalhes", ""))
        # garante unicidade
        base = name
        i = 2
        while name in workouts:
            name = f"{base}_{i}"
            i += 1

        workouts[name] = parse_details_to_steps(row.get("Detalhes", ""))
        date_to_name[date_str] = name

    # schedulePlan precisa ser sequência diária (com 'rest' nos dias vazios)
    days = []
    d = start
    while d <= end:
        days.append(d.strftime("%Y-%m-%d"))
        d += timedelta(days=1)

    schedule_seq = [date_to_name.get(day, "rest") for day in days]

    payload = {
        "settings": {"deleteSameNameWorkout": True},
        "workouts": workouts,
        "schedulePlan": {"start_from": start.strftime("%Y-%m-%d"), "workouts": schedule_seq},
    }

    out_yaml.parent.mkdir(parents=True, exist_ok=True)
    out_yaml.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")


if __name__ == "__main__":
    generate(DEFAULT_XLSX, DEFAULT_OUT)
    print(f"✅ YAML gerado em: {DEFAULT_OUT}")
