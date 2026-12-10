import pandas as pd
from microrca.evaluate import run_all

df, _ = run_all()
df.to_csv("results/results.csv", index=False)
pd.set_option("display.width", 200)
for sc, g in df.groupby("scenario", sort=False):
    print(f"\n== {sc} ==")
    print(g.drop(columns="scenario").round(3).to_string(index=False))
