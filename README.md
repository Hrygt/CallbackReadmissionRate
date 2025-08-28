# FastAPI Readmissions App

## Run locally
```bash
pip install -r requirements.txt
uvicorn app:app --reload --port 8000
```
Then open http://localhost:8000 in your browser.

## Usage
1. Upload your Hospitalist Scorecard (the app will internally restrict to the `Details` sheet and `GROUP_NAME = METRO GROUP OK`, or the group you type).
2. Upload your Clinical Interventions file (only the EMRN column is used; other rows/columns are ignored).
3. Click **Analyze** to see:
   - Bar chart of unplanned readmission rate by month (Treatment vs Control)
   - Monthly counts, readmits, rates, and per-month p-values
   - Overall counts, rates, and overall p-value
