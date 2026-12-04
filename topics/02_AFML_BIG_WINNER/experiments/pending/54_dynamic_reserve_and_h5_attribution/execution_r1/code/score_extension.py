"""Keep current four-dimensional market states available before their own labels mature."""
import extended_ranks_v2 as runner
from extended_market import *
from rank_overlap import h5_scores
def predict(feats,states,ic,maturity,folds):
    all_dates=ic.index.union(pd.DatetimeIndex(feats.signal_date.unique())).sort_values()
    return h5_scores(feats,states,ic.reindex(all_dates),maturity.reindex(all_dates),folds)
if __name__=="__main__":
    record=dict(immutable_model_inputs=digest(RUN/"seals/scoring_inputs_v2.json"),adapter=digest(Path(__file__)),
                eligible_labels="maturity <= signal; an immature date contributes only its currently observed state")
    seal=RUN/"seals/scoring_complete_inputs.json"
    if seal.exists():assert json.loads(seal.read_text())==record
    else:jsonout(seal,record)
    runner.h5_scores=predict;runner.main()
