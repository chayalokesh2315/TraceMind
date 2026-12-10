from microrca.simulator import make_dataset
from microrca.rank import Ranker

train = make_dataset(12, 8, 40, seed=1)
model = Ranker(dropout=0.35).fit(train)
inc = make_dataset(12, 1, 1, seed=42)[0]
print(f"Ground truth: svc-{inc['root']} ({inc['fault']} fault)\n")
print("--- all signals ---\n" + model.explain(inc))
print("\n--- traces missing ---\n" + model.explain(inc, drop=("traces",)))
