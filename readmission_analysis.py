import pandas as pd
import numpy as np
from scipy import stats
from scipy.stats import beta
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from typing import Dict, Optional, Tuple
import re


# ---------- helpers ----------
def _find_exact_or_fuzzy(cols, preferred_exact: list, fuzzy_alts: list):
    cols_list = list(cols)
    lower = {str(c).strip().lower(): c for c in cols_list}
    for name in preferred_exact:
        key = str(name).strip().lower()
        if key in lower:
            return lower[key]
    for c in cols_list:
        cl = str(c).strip().lower()
        for alt in fuzzy_alts:
            if str(alt).strip().lower() in cl:
                return c
    return None


def _choose_test(a_readmit: int, a_total: int, b_readmit: int, b_total: int) -> Tuple[str, float]:
    a_non = a_total - a_readmit
    b_non = b_total - b_readmit
    table = np.array([[a_readmit, a_non],
                      [b_readmit, b_non]], dtype=int)
    if (table < 0).any() or (table.sum(axis=1) == 0).any() or (table.sum(axis=0) == 0).any():
        return ("Not applicable", float("nan"))
    chi2, p_chi, _, exp = stats.chi2_contingency(table, correction=False)
    if (exp < 5).any():
        try:
            _, p_fisher = stats.fisher_exact(table, alternative="two-sided")
            return ("Fisher", float(p_fisher))
        except Exception:
            return ("Not applicable", float("nan"))
    return ("Chi-square", float(p_chi))


def _month_key(val: str) -> str:
    s = str(val).strip()
    m = re.match(r"^(\d{2})/(\d{2})$", s)  # '25/03'
    if m:
        yy, mm = int(m.group(1)), int(m.group(2))
        return f"{2000+yy:04d}-{mm:02d}"
    dt = pd.to_datetime(s, errors="coerce")
    return dt.strftime("%Y-%m") if pd.notna(dt) else s


def parse_interventions_emrn_dates(intervention_path: str) -> pd.DataFrame:
    xls = pd.ExcelFile(intervention_path)
    out = []
    for sh in xls.sheet_names:
        df = pd.read_excel(intervention_path, sheet_name=sh)
        emrn_col = _find_exact_or_fuzzy(df.columns, ["eMRN"], ["emrn", "mrn", "medical record"])
        date_col = _find_exact_or_fuzzy(df.columns, ["Date"], ["date", "intervention", "call", "contact", "follow"])
        if emrn_col is None or date_col is None:
            continue
        emrns = df[emrn_col].astype(str).str.upper().str.strip()
        emrns = emrns[emrns.str.match(r"^E\d{6,}$", na=False)]
        dates = pd.to_datetime(df[date_col], errors="coerce")
        tmp = pd.DataFrame({"EMRN": emrns, "INT_DATE": dates}).dropna(subset=["EMRN", "INT_DATE"])
        if not tmp.empty:
            out.append(tmp)
    return pd.concat(out, ignore_index=True).drop_duplicates() if out else pd.DataFrame(columns=["EMRN","INT_DATE"])


# effect-size helpers
def clopper_pearson_ci(k: int, n: int, alpha: float = 0.05) -> Tuple[float, float]:
    if n == 0:
        return (np.nan, np.nan)
    lo = 0.0 if k == 0 else beta.ppf(alpha/2, k, n-k+1)
    hi = 1.0 if k == n else beta.ppf(1 - alpha/2, k+1, n-k)
    return (float(lo), float(hi))


def wilson_ci(k: int, n: int, alpha: float = 0.05) -> Tuple[float, float]:
    if n == 0:
        return (np.nan, np.nan)
    p = k / n
    z = stats.norm.ppf(1 - alpha/2)
    denom = 1 + z**2 / n
    center = (p + z**2/(2*n)) / denom
    half = (z / denom) * np.sqrt((p*(1-p) + z**2/(4*n)) / n)
    return (float(max(0.0, center - half)), float(min(1.0, center + half)))


def newcombe_rd_ci(k1: int, n1: int, k0: int, n0: int, alpha: float = 0.05) -> Tuple[float, float]:
    l1, u1 = wilson_ci(k1, n1, alpha)
    l0, u0 = wilson_ci(k0, n0, alpha)
    return (float(l1 - u0), float(u1 - l0))


def haldane_rr_ci(k1: int, n1: int, k0: int, n0: int, alpha: float = 0.05) -> Tuple[float, float, float]:
    if n1 == 0 or n0 == 0:
        return (np.nan, np.nan, np.nan)
    p1 = (k1 + 0.5) / (n1 + 1)
    p0 = (k0 + 0.5) / (n0 + 1)
    rr = p1 / p0
    z = stats.norm.ppf(1 - alpha/2)
    se = np.sqrt(1/(k1 + 0.5) - 1/(n1 + 1) + 1/(k0 + 0.5) - 1/(n0 + 1))
    lo = np.exp(np.log(rr) - z * se)
    hi = np.exp(np.log(rr) + z * se)
    return (float(rr), float(lo), float(hi))


def _fmt_pct(rate, n):
    try:
        if n and pd.notna(rate):
            return f"{rate:.1%}"
    except Exception:
        pass
    return "—"


# ---------- main ----------
def analyze_readmissions(
    hospitalist_path: str,
    intervention_path: str,
    group_name: str = "METRO GROUP OK",
    details_sheet: str = "Details",
    chart_path: Optional[str] = None,
    window_days: int = 10,
    restrict_inpatient: bool = False,
    align_control: bool = False,
    fixed_lag_days: Optional[float] = None,   # NEW: override lag with a constant (e.g., 7)
) -> Dict[str, object]:

    header = pd.read_excel(hospitalist_path, sheet_name=details_sheet, nrows=0)
    cols = header.columns.tolist()

    col_emrn  = _find_exact_or_fuzzy(cols, ["EMRN"], ["emrn", "mrn", "medical record"])
    col_group = _find_exact_or_fuzzy(cols, ["GROUP_NAME"], ["group"])
    col_month = _find_exact_or_fuzzy(cols, ["MONTH"], ["month"])
    col_readm = _find_exact_or_fuzzy(cols, ["HAS_UNPLANNED_READMIT"], ["readmit"])
    col_use   = _find_exact_or_fuzzy(cols, ["USE_FOR_READMISSION"], ["eligible"])
    col_pcls  = _find_exact_or_fuzzy(cols, ["PAT_CLASS"], ["patient class"])
    col_disch = _find_exact_or_fuzzy(cols, ["DISCHDT"], ["disch", "discharge"])
    col_radm  = _find_exact_or_fuzzy(
        cols,
        preferred_exact=["READMIT_ADMIT", "READMIT_ADMIT_DATE", "READMITDATE", "READMIT_ADMIT_DT", "READMIT_ADMIT_DTTM"],
        fuzzy_alts=["readmit", "admit"]
    )

    if not all([col_emrn, col_group, col_month, col_readm, col_disch]):
        raise ValueError("Required columns missing in 'Details': EMRN, GROUP_NAME, MONTH, HAS_UNPLANNED_READMIT, DISCHDT.")
    if col_radm is None:
        raise ValueError("A readmission admit date column is required (e.g., READMIT_ADMIT / READMITDATE).")

    usecols = list(dict.fromkeys([col_emrn, col_group, col_month, col_readm, col_use, col_pcls, col_disch, col_radm]))
    details = pd.read_excel(hospitalist_path, sheet_name=details_sheet, usecols=usecols)

    details = details[details[col_group].astype(str).str.upper().str.strip() == str(group_name).upper()].copy()

    details[col_emrn] = details[col_emrn].astype(str).str.upper().str.strip()
    details[col_readm] = pd.to_numeric(details[col_readm], errors="coerce").fillna(0).astype(int)
    details["_DISCH"]  = pd.to_datetime(details[col_disch], errors="coerce")
    details["_READMIT_ADMIT"] = pd.to_datetime(details[col_radm], errors="coerce")
    details["_MONTH_KEY"] = details[col_month].map(_month_key)

    # Keep readmit-admit only if 0–30d after discharge
    within30 = (details["_READMIT_ADMIT"] - details["_DISCH"]).dt.days
    mask_readmit = details[col_readm] == 1
    bad = mask_readmit & ~((within30 >= 0) & (within30 <= 30))
    details.loc[bad, "_READMIT_ADMIT"] = pd.NaT

    if col_use in details.columns:
        details[col_use] = pd.to_numeric(details[col_use], errors="coerce").fillna(0).astype(int)
        details = details[details[col_use] == 1]

    if restrict_inpatient and (col_pcls in details.columns):
        details = details[details[col_pcls].astype(str).str.upper().str.strip() == "INPATIENT"]

    # Interventions
    iv = parse_interventions_emrn_dates(intervention_path)
    if iv.empty:
        raise ValueError("Interventions file must contain eMRN and Date columns with valid values.")

    details = details.reset_index(drop=True).copy()
    details["_ROW_ID"] = np.arange(len(details), dtype=int)

    merged = details[["_ROW_ID", col_emrn, "_DISCH"]].merge(iv, left_on=col_emrn, right_on="EMRN", how="left")
    merged["delta_days"] = (merged["_DISCH"] - merged["INT_DATE"]).abs().dt.days

    valid = merged.dropna(subset=["delta_days"]).copy()
    if not valid.empty:
        nearest = valid.loc[valid.groupby("_ROW_ID")["delta_days"].idxmin(), ["_ROW_ID","INT_DATE","delta_days"]]
        nearest = nearest.rename(columns={"INT_DATE":"_INT_DATE"})
        details = details.merge(nearest, on="_ROW_ID", how="left")
    else:
        details["_INT_DATE"] = pd.NaT
        details["delta_days"] = np.nan

    details["_IS_TREAT"] = details["delta_days"].notna() & (details["delta_days"] <= int(window_days))
    details["_GROUP"] = np.where(details["_IS_TREAT"], "Treatment", "Control")

    details["_LAG_DAYS"] = (details["_INT_DATE"] - details["_DISCH"]).dt.days

    # Treatment numerator = readmits after intervention
    details["_POST_TREAT_READMIT"] = (
        (details["_IS_TREAT"]) &
        (details[col_readm] == 1) &
        (details["_READMIT_ADMIT"].notna()) &
        (details["_INT_DATE"].notna()) &
        (details["_READMIT_ADMIT"] >= details["_INT_DATE"])
    ).astype(int)

    # ---- Aligned control (optional) ----
    ctrl_post_col = col_readm
    lag_by_month = pd.Series(dtype=float)
    median_lag_global = details.loc[details["_IS_TREAT"] & details["_LAG_DAYS"].notna(), "_LAG_DAYS"].median()
    if pd.isna(median_lag_global):
        median_lag_global = 0.0

    if align_control:
        if fixed_lag_days is not None:
            # constant lag for all controls
            lag_for_ctrl = float(fixed_lag_days)
            details.loc[details["_GROUP"] == "Control", "_CTRL_CUTOFF"] = (
                details.loc[details["_GROUP"] == "Control", "_DISCH"] + pd.to_timedelta(lag_for_ctrl, unit="D")
            )
        else:
            # month-specific treated median lag (fallback to global)
            lag_by_month = details.loc[details["_IS_TREAT"] & details["_LAG_DAYS"].notna()].groupby(col_month)["_LAG_DAYS"].median()
            mask_ctrl = details["_GROUP"] == "Control"
            ctrl_months = details.loc[mask_ctrl, col_month]
            ctrl_lag_days = ctrl_months.map(lambda m: lag_by_month.get(m, median_lag_global))
            details["_CTRL_CUTOFF"] = pd.NaT
            details.loc[mask_ctrl, "_CTRL_CUTOFF"] = details.loc[mask_ctrl, "_DISCH"] + pd.to_timedelta(ctrl_lag_days.astype(float), unit="D")

        details["_CTRL_POST_READMIT"] = (
            (details["_GROUP"] == "Control") &
            (details[col_readm] == 1) &
            details["_READMIT_ADMIT"].notna() &
            (details["_READMIT_ADMIT"] >= details["_CTRL_CUTOFF"])
        ).astype(int)
        ctrl_post_col = "_CTRL_POST_READMIT"

    details["_READMIT_FOR_RATE"] = np.where(
        details["_GROUP"] == "Treatment",
        details["_POST_TREAT_READMIT"],
        details[ctrl_post_col].astype(int)
    )

    # aggregate
    agg = details.groupby([col_month, "_GROUP"], as_index=False).agg(
        patients=(col_emrn, "count"),
        readmits=("_READMIT_FOR_RATE", "sum"),
        readmits_kpi=(col_readm, "sum"),
    )

    months = pd.Index(sorted(details[col_month].unique()), name=col_month)
    groups = pd.Index(["Treatment","Control"], name="_GROUP")
    full_index = pd.MultiIndex.from_product([months, groups], names=[col_month, "_GROUP"])
    agg = agg.set_index([col_month, "_GROUP"]).reindex(full_index, fill_value=0).reset_index()

    agg["rate"] = np.where(agg["patients"] > 0, agg["readmits"] / agg["patients"], np.nan)

    # per-month tests
    p_rows = []
    for m in months:
        t = agg[(agg[col_month]==m) & (agg["_GROUP"]=="Treatment")]
        c = agg[(agg[col_month]==m) & (agg["_GROUP"]=="Control")]
        t_pat, t_rd = int(t["patients"].values[0]), int(t["readmits"].values[0])
        c_pat, c_rd = int(c["patients"].values[0]), int(c["readmits"].values[0])
        if t_pat == 0 or c_pat == 0:
            p_rows.append({"Month": m, "Test": "Not applicable", "p_value": np.nan})
            continue
        test, p = _choose_test(t_rd, t_pat, c_rd, c_pat)
        p_rows.append({"Month": m, "Test": test, "p_value": p})
    p_df = pd.DataFrame(p_rows)

    # overall + effects
    overall = agg.groupby("_GROUP", as_index=False).agg(patients=("patients","sum"), readmits=("readmits","sum"))
    overall["rate"] = np.where(overall["patients"] > 0, overall["readmits"] / overall["patients"], np.nan)

    effects = {"aligned_control": bool(align_control), "fixed_lag_days": fixed_lag_days, "median_lag_global": float(median_lag_global)}
    if set(overall["_GROUP"]) == {"Treatment","Control"}:
        t_over = overall[overall["_GROUP"]=="Treatment"].iloc[0]
        c_over = overall[overall["_GROUP"]=="Control"].iloc[0]
        t_n, t_k = int(t_over["patients"]), int(t_over["readmits"])
        c_n, c_k = int(c_over["patients"]), int(c_over["readmits"])

        if t_n > 0 and c_n > 0:
            test_over, p_over = _choose_test(t_k, t_n, c_k, c_n)
        else:
            test_over, p_over = ("Not applicable", float("nan"))

        effects.update({
            "treatment": {"k": t_k, "n": t_n, "rate": (t_k / t_n) if t_n else np.nan, "ci": clopper_pearson_ci(t_k, t_n)},
            "control":   {"k": c_k, "n": c_n, "rate": (c_k / c_n) if c_n else np.nan, "ci": clopper_pearson_ci(c_k, c_n)},
            "risk_difference": {"estimate": (t_k/t_n - c_k/c_n) if (t_n and c_n) else np.nan,
                                "ci": newcombe_rd_ci(t_k, t_n, c_k, c_n) if (t_n and c_n) else (np.nan, np.nan)},
            "risk_ratio": lambda: (lambda rr, lo, hi: {"estimate": rr, "ci": (lo, hi)})(*haldane_rr_ci(t_k, t_n, c_k, c_n)),
            "test": test_over, "p_value": p_over
        })
        effects["risk_ratio"] = effects["risk_ratio"]()  # materialize

    # diagnostics for aligned control
    diag_month = pd.DataFrame()
    if align_control:
        ctrl = details[details["_GROUP"]=="Control"].copy()
        ctrl["has_admit"] = ctrl["_READMIT_ADMIT"].notna()
        ctrl["after_cutoff"] = ctrl["has_admit"] & (ctrl["_READMIT_ADMIT"] >= ctrl["_CTRL_CUTOFF"])
        diag_month = ctrl.groupby(col_month, as_index=False).agg(
            kpi_readmits=(col_readm, "sum"),
            with_admit=("has_admit", "sum"),
            after_cutoff=("after_cutoff", "sum"),
        )
        if not lag_by_month.empty:
            diag_month["treated_median_lag"] = diag_month[col_month].map(lambda m: lag_by_month.get(m, np.nan))
        else:
            diag_month["treated_median_lag"] = fixed_lag_days

    # chart
    chart_tbl = agg.pivot(index=col_month, columns="_GROUP", values="rate").sort_index()
    if chart_path is None:
        chart_path = "readmissions_comparison.png"

    plt.figure(figsize=(11,6))
    x = np.arange(len(chart_tbl.index))
    width = 0.38
    t_vals = chart_tbl.get("Treatment", pd.Series(index=chart_tbl.index, dtype=float)).values
    c_vals = chart_tbl.get("Control", pd.Series(index=chart_tbl.index, dtype=float)).values
    plt.bar(x - width/2, t_vals, width, label="Treatment (post-intervention)")
    plt.bar(x + width/2, c_vals, width, label="Control ({})".format("aligned" if align_control else "30-day KPI"))
    plt.xticks(x, chart_tbl.index, rotation=45, ha="right")
    plt.ylabel("Readmission rate")
    plt.title("Readmission by Month: Treatment (after intervention) vs Control")
    plt.legend(loc="best")
    plt.tight_layout(rect=[0, 0.14, 1, 0.95])

    # counts line
    counts = []
    for m in chart_tbl.index:
        t = agg[(agg[col_month]==m) & (agg["_GROUP"]=="Treatment")]
        c = agg[(agg[col_month]==m) & (agg["_GROUP"]=="Control")]
        t_pat = int(t["patients"].values[0]) if not t.empty else 0
        c_pat = int(c["patients"].values[0]) if not c.empty else 0
        t_rd  = int(t["readmits"].values[0]) if not t.empty else 0
        c_rd  = int(c["readmits"].values[0]) if not c.empty else 0
        counts.append(f"{m}: T={t_rd}/{t_pat}, C={c_rd}/{c_pat}")
    plt.figtext(0.5, 0.01, " | ".join(counts), ha="center", va="bottom", fontsize=9)

    # overall text
    p_over = effects.get("p_value")
    p_str  = f"{p_over:.4f}" if (p_over is not None and not pd.isna(p_over)) else "—"
    align_note = " (aligned control window)" if align_control else ""
    tk = effects.get("treatment", {}).get("k", 0)
    tn = effects.get("treatment", {}).get("n", 0)
    tr = _fmt_pct(effects.get("treatment", {}).get("rate"), tn)
    ck = effects.get("control", {}).get("k", 0)
    cn = effects.get("control", {}).get("n", 0)
    cr = _fmt_pct(effects.get("control", {}).get("rate"), cn)
    overall_text = f"Overall{align_note}: T={tk}/{tn} ({tr}), C={ck}/{cn} ({cr}); {effects.get('test','Not applicable')} p={p_str}"
    plt.figtext(0.5, 0.06, overall_text, ha="center", va="bottom", fontsize=10)

    plt.savefig(chart_path, dpi=200)
    plt.close()

    # monthly summary
    month_summ = agg.pivot(index=col_month, columns="_GROUP", values=["patients","readmits","readmits_kpi","rate"]).sort_index()
    if isinstance(month_summ.columns, pd.MultiIndex):
        month_summ.columns = [f"{lvl2}_{lvl1}" for (lvl1, lvl2) in month_summ.columns]
    else:
        month_summ.columns = [str(c) for c in month_summ.columns]
    month_summ = month_summ.reset_index().rename(columns={col_month:"Month"})
    month_summ = month_summ.merge(pd.DataFrame(p_rows), how="left", on="Month")

    return {
        "month_summary": month_summ,
        "overall_summary": overall.rename(columns={"_GROUP":"Group"}),
        "chart_path": chart_path,
        "overall_test": {"test": effects.get("test"), "p_value": p_over},
        "effects": effects,
        "diagnostics": {
            "per_month": diag_month,
            "radmit_col": col_radm
        }
    }
