"""Normalize an Arrow list cell before comparing a dated corridor allocation across table encodings."""
import extension_replay as replay
from extended_market import *
original=replay.canonical
def canonical(values):
    if "tranche" in values:
        values=values.copy()
        values["tranche"]=values.tranche.map(lambda parts:json.dumps([int(n) for n in parts],separators=(",",":")))
    return original(values)
def main(mode):
    path=RUN/"seals/extension_list_comparison.json"
    record=dict(prefix_contract=digest(RUN/"seals/extension_prefix.json"),implementation=digest(Path(__file__)),
                representation="ordered list of allocated integer cents, compared element for element")
    if path.exists(): assert json.loads(path.read_text())==record
    else:jsonout(path,record)
    if mode=="run":
        h=json.loads((RUN/"seals/history_A.json").read_text())
        contract=RUN/"seals/extension_unblinding.json"
        refs=[EXT/"prefix"/f"p{ph}"/n/"receipt.json" for n in h["selected"] for ph in (0,1)]
        record=dict(inputs=digest(RUN/"seals/scoring_complete_inputs.json"),normalization=digest(path),
                    history=digest(RUN/"seals/history_A.json"),prefix_receipts={str(x.relative_to(EXT)):digest(x) for x in refs})
        if contract.exists():assert json.loads(contract.read_text())==record
        else:jsonout(contract,record)
    replay.canonical=canonical;replay.main(mode)
if __name__=="__main__": main(sys.argv[1])
