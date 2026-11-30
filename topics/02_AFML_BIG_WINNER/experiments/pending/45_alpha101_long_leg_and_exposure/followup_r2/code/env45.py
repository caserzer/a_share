from pathlib import Path
import sys

FOLLOW = Path(__file__).resolve().parents[1]
BASE = FOLLOW.parent
RES = FOLLOW / "results"
sys.path.insert(0, str(BASE / "code"))
sys.path.insert(0, str(BASE.parents[2] / "src"))
from common import *
from books import windows
from gate import gate_series
from account_summary44 import total_return_indices, period


def full_index():
    import gzip, json

    base = total_return_indices()["300"]
    file = next((FOLLOW / "sources/raw").glob("index_daily-*"))
    data = json.loads(gzip.decompress(file.read_bytes()))["data"]
    frame = pd.DataFrame(data["items"], columns=data["fields"])
    warm = frame.set_index(pd.to_datetime(frame.trade_date)).close.sort_index()
    shared = base.index.intersection(warm.index)
    assert len(shared) > 0
    np.testing.assert_allclose(base.loc[shared], warm.loc[shared], atol=1e-8, rtol=0)
    return pd.concat([warm.loc[warm.index < base.index[0]], base]).sort_index()
