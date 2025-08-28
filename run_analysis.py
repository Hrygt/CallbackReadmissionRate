from readmission_analysis import analyze_readmissions

res = analyze_readmissions(
    hospitalist_path="Hospitalist Scorecard - Vizient thru 202505 - Clarity thru 202505 - Prepared 2025-06-18.xlsm",
    intervention_path="Clinical Interventions 2025.xlsx",
    group_name="METRO GROUP OK",  # change if needed in future years
)

# Save outputs
res["month_summary"].to_csv("month_summary.csv", index=False)
res["overall_summary"].to_csv("overall_summary.csv", index=False)

print("Chart saved to:", res["chart_path"])
print("Overall test:", res["overall_test"])
