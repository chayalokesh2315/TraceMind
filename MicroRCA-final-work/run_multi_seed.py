import pandas as pd
from microrca.evaluate import run_multi_seed

g = run_multi_seed()
g.to_csv("results/multi_seed.csv", index=False)
pd.set_option("display.width", 220)
cols = ["method", "top1_mean", "top1_std", "mrr_mean"]
for sc, d in g.groupby("scenario", sort=False):
    print(f"\n== {sc} ==\n" + d[cols].round(3).to_string(index=False))
