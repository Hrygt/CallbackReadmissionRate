from fastapi import FastAPI, UploadFile, File, Form
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
import pandas as pd
import numpy as np
import tempfile, os, base64

from readmission_analysis import analyze_readmissions

app = FastAPI(title="Readmissions: Treatment vs Control")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

INDEX_HTML = """
<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Readmissions: Treatment vs Control</title>
  <style>
    :root { --btn:#111827; --btn-active:#0ea5e9; }
    body { font-family: system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif; margin:24px; }
    .card { max-width:1100px; margin:0 auto; padding:20px; border:1px solid #e5e7eb; border-radius:12px; }
    h1 { margin-top:0; }
    .row { display:flex; gap:16px; flex-wrap:wrap; }
    .col { flex:1 1 260px; min-width:260px; }
    input[type=file], input[type=text] { width:100%; padding:10px; border:1px solid #d1d5db; border-radius:8px; }
    label { font-weight:600; display:inline-block; margin-bottom:6px; }
    .muted { color:#6b7280; font-size:14px; }
    .inline { display:flex; align-items:center; gap:10px; margin-top:10px; }
    button { background:var(--btn); color:#fff; border:none; padding:10px 16px; border-radius:10px; cursor:pointer; font-weight:600; transition:background .2s ease, transform .05s ease; }
    button:active { transform: translateY(1px); }
    button.loading { background:var(--btn-active); }
    .footer { margin-top:10px; font-size:14px; color:#374151; }
    .overlay { position:fixed; inset:0; background:rgba(255,255,255,0.75); display:none; align-items:center; justify-content:center; z-index:9999; }
    body.loading .overlay { display:flex; }
    .spinner { width:84px; height:84px; border-radius:50%;
      background: radial-gradient(farthest-side,#0ea5e9 94%,#0000) top/16px 16px no-repeat,
                  conic-gradient(#0ea5e9 10%,#0000 0) content-box;
      -webkit-mask: radial-gradient(farthest-side,#0000 calc(100% - 16px),#000 0);
      animation: rotate 1s infinite linear; padding:8px; }
    @keyframes rotate { to { transform: rotate(1turn); } }
  </style>
</head>
<body>
  <div class="card">
    <h1>Readmissions: Treatment vs Control</h1>
    <p class="muted">Upload the <b>Hospitalist Scorecard</b> (Details → <b>METRO GROUP OK</b>) and <b>Clinical Interventions</b> (with <code>eMRN</code> & <code>Date</code>). Treatment readmits must occur <b>after</b> the intervention; controls can optionally be aligned to the treated lag.</p>
    <form id="frm" action="/analyze" method="post" enctype="multipart/form-data">
      <div class="row">
        <div class="col">
          <label>Hospitalist Scorecard (.xlsx/.xlsm)</label>
          <input type="file" name="hospitalist_file" required />
        </div>
        <div class="col">
          <label>Interventions (.xlsx)</label>
          <input type="file" name="intervention_file" required />
        </div>
        <div class="col">
          <label>Group name</label>
          <input type="text" name="group_name" placeholder="METRO GROUP OK" />
        </div>
        <div class="col">
          <label>Window (± days)</label>
          <input type="text" name="window_days" value="10" />
        </div>
      </div>
      <div class="inline">
        <input id="align" type="checkbox" name="align_control" />
        <label for="align" style="margin:0;">Align control window to treated lag (median per month)</label>
      </div>
      <div class="inline">
        <label style="margin:0;">Fixed lag for controls (days, optional)</label>
        <input type="text" name="fixed_lag_days" placeholder="e.g., 7" style="width:120px;" />
        <span class="muted">If set, overrides the median-by-month approach.</span>
      </div>
      <div style="height:16px"></div>
      <button id="analyzeBtn" type="submit">Analyze</button>
    </form>
    <div class="footer">
      <p>Denominator uses <code>USE_FOR_READMISSION == 1</code>. If “align control” is checked, only control readmits with admit date ≥ the cutoff are counted.</p>
    </div>
  </div>

  <div class="overlay"><div class="spinner" title="Crunching..."></div></div>

  <script>
    const frm = document.getElementById('frm');
    const btn = document.getElementById('analyzeBtn');
    frm.addEventListener('submit', () => {
      document.body.classList.add('loading');
      btn.classList.add('loading');
      btn.textContent = 'Analyzing…';
      btn.disabled = true;
    });
  </script>
</body>
</html>
"""

def _to_base64(path: str) -> str:
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")

@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse(INDEX_HTML)

@app.post("/analyze", response_class=HTMLResponse)
async def analyze(
    hospitalist_file: UploadFile = File(...),
    intervention_file: UploadFile = File(...),
    group_name: str = Form("METRO GROUP OK"),
    window_days: str = Form("10"),
    align_control: str = Form(None),  # "on" if checked
    fixed_lag_days: str = Form(None),
):
    # save uploads
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(hospitalist_file.filename)[-1]) as hf:
        hf.write(await hospitalist_file.read()); hospitalist_path = hf.name
    with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(intervention_file.filename)[-1]) as inf:
        inf.write(await intervention_file.read()); intervention_path = inf.name

    # parse inputs
    try:
        wd = int(window_days.strip())
    except Exception:
        wd = 10
    align = bool(align_control)
    try:
        fixed_lag = float(fixed_lag_days) if fixed_lag_days and fixed_lag_days.strip() != "" else None
    except Exception:
        fixed_lag = None

    # run
    try:
        out = analyze_readmissions(
            hospitalist_path=hospitalist_path,
            intervention_path=intervention_path,
            group_name=(group_name or "METRO GROUP OK").strip(),
            chart_path=os.path.join(tempfile.gettempdir(), "readmissions_comparison.png"),
            window_days=wd,
            align_control=align,
            fixed_lag_days=fixed_lag,
        )
    except Exception as e:
        return HTMLResponse(f"<pre style='color:red'>Error: {e}</pre>")

    # results
    chart_b64 = _to_base64(out["chart_path"])
    effects = out.get("effects", {})
    t = effects.get("treatment", {})
    c = effects.get("control", {})
    rd = effects.get("risk_difference", {})
    rr = effects.get("risk_ratio", {})

    def pct(x):
        return "—" if (x is None or (isinstance(x, float) and np.isnan(x))) else f"{x*100:.1f}%"

    test_over = effects.get("test", "—")
    p_over = effects.get("p_value", None)
    p_str = "—" if (p_over is None or (isinstance(p_over, float) and np.isnan(p_over))) else f"{p_over:.4f}"
    align_note = "Yes (median lag by month)" if effects.get("aligned_control") and effects.get("fixed_lag_days") is None else ("Yes (fixed lag)" if effects.get("aligned_control") else "No")

    # tables
    month_df = out["month_summary"].copy()
    if "p_value" in month_df.columns:
        month_df["p_value"] = month_df["p_value"].apply(lambda v: "—" if pd.isna(v) else f"{v:.4f}")
    if "Test" in month_df.columns:
        month_df["Test"] = month_df["Test"].fillna("—")
    for col in month_df.columns:
        if col not in ("Month", "Test", "p_value") and pd.api.types.is_float_dtype(month_df[col]):
            month_df[col] = month_df[col].round(3)
    month_html = month_df.to_html(index=False)

    overall_df = out["overall_summary"].copy()
    for col in overall_df.columns:
        if pd.api.types.is_float_dtype(overall_df[col]):
            overall_df[col] = overall_df[col].round(3)
    overall_html = overall_df.to_html(index=False)

    # diagnostics (if aligned)
    diag_html = ""
    diag = out.get("diagnostics", {})
    diag_month = diag.get("per_month")
    if isinstance(diag_month, pd.DataFrame) and not diag_month.empty:
        dm = diag_month.copy()
        for col in dm.columns:
            if pd.api.types.is_float_dtype(dm[col]):
                dm[col] = dm[col].round(2)
        diag_html = f"<h2>Diagnostics (Aligned Control)</h2>{dm.to_html(index=False)}<p class='muted'>Readmit-admit column used: <code>{diag.get('radmit_col')}</code></p>"

    # effect block
    effects_html = f"""
    <div style="margin-top:18px;padding:14px;border:1px solid #e5e7eb;border-radius:10px;">
      <h2 style="margin-top:0;">Effect Size Summary</h2>
      <p class="muted">Control window aligned: <b>{align_note}</b></p>
      <ul>
        <li><b>Treatment:</b> {t.get('k',0)}/{t.get('n',0)} = {pct(t.get('rate'))} (95% CI {pct((t.get('ci') or (np.nan, np.nan))[0])} – {pct((t.get('ci') or (np.nan, np.nan))[1])})</li>
        <li><b>Control:</b> {c.get('k',0)}/{c.get('n',0)} = {pct(c.get('rate'))} (95% CI {pct((c.get('ci') or (np.nan, np.nan))[0])} – {pct((c.get('ci') or (np.nan, np.nan))[1])})</li>
        <li><b>Risk difference (T − C):</b> {pct(rd.get('estimate'))} (95% CI {pct((rd.get('ci') or (np.nan, np.nan))[0])} – {pct((rd.get('ci') or (np.nan, np.nan))[1])})</li>
        <li><b>Risk ratio (T / C):</b> {("—" if rr.get('estimate') is None or (isinstance(rr.get('estimate'), float) and np.isnan(rr.get('estimate'))) else f"{rr.get('estimate'):.2f}")} (95% CI {("—" if rr.get('ci') is None else f"{rr['ci'][0]:.2f} – {rr['ci'][1]:.2f}")})</li>
        <li><b>Test:</b> {test_over}; <b>p</b> = {p_str}</li>
      </ul>
    </div>
    """

    html = f"""
    <html><head><meta charset='utf-8'><title>Results</title>
    <style>
      body {{ font-family: system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif; margin: 24px; }}
      .card {{ max-width: 1200px; margin: 0 auto; padding: 20px; border: 1px solid #e5e7eb; border-radius: 12px; }}
      h1 {{ margin-top: 0; }}
      table {{ border-collapse: collapse; width: 100%; }}
      th, td {{ border: 1px solid #e5e7eb; padding: 8px 10px; text-align: left; }}
      th {{ background: #f3f4f6; }}
      img {{ max-width: 100%; height: auto; border: 1px solid #e5e7eb; border-radius: 8px; }}
      a.button {{ display:inline-block; margin: 12px 0; background:#111827; color:white; padding:8px 12px; border-radius:8px; text-decoration:none; }}
      .muted {{ color:#6b7280; font-size:14px; }}
    </style></head><body>
    <div class='card'>
      <h1>Results: Treatment vs Control</h1>
      <img src="data:image/png;base64,{chart_b64}" alt="Readmissions Chart" />
      {effects_html}
      <h2>Monthly Summary</h2>
      {month_html}
      {diag_html}
      <h2>Overall Summary</h2>
      {overall_html}
      <p><a class="button" href="/">Run another analysis</a></p>
    </div>
    </body></html>
    """
    return HTMLResponse(html)
