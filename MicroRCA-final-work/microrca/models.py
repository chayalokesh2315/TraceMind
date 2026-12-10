"""The default learned ranker: gradient boosting trained on simulated single- and two-fault incidents, cached on disk."""
import os, pickle

import numpy as np
import sklearn

from .eval_multi import sim_training_sets
from .rank import Ranker

CACHE_VERSION = "v2-gb-single+multi-api"


def load_or_train(path="models/gb_multi.pkl"):
    """Load the cached model if it matches this library version, otherwise train (about 20-60 s) and cache it."""
    key = {"v": CACHE_VERSION, "sklearn": sklearn.__version__, "numpy": np.__version__}
    try:
        with open(path, "rb") as fh:
            blob = pickle.load(fh)
        if blob["key"] == key:
            return blob["model"]
    except Exception:  # missing, corrupt or from another version: retrain
        pass
    _, mixed = sim_training_sets()
    model = Ranker(dropout=0.35).fit(mixed)
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "wb") as fh:
            pickle.dump({"key": key, "model": model}, fh)
    except OSError:
        pass
    return model
