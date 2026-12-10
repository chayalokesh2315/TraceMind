import os, tempfile, unittest

import numpy as np

from microrca.loaders import load_dir
from microrca.models import load_or_train


class ModelCache(unittest.TestCase):
    def test_train_cache_and_reload_give_same_scores(self):
        path = os.path.join(tempfile.mkdtemp(), "m.pkl")
        m1 = load_or_train(path)
        self.assertTrue(os.path.exists(path))
        m2 = load_or_train(path)                      # loaded from disk, not retrained
        inc = load_dir("data/incidents")[0]
        np.testing.assert_allclose(m1.score(inc)[0], m2.score(inc)[0])
        with open(path, "wb") as fh:                  # a corrupt cache is ignored and rebuilt
            fh.write(b"not a pickle")
        self.assertEqual(len(load_or_train(path).score(inc)[0]), len(inc["names"]))


if __name__ == "__main__":
    unittest.main()
