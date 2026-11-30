"""Prepare a local RFC3161 request; verify a separately obtained reply before recording inception.

No network access. The local manifest, query, or host wall clock alone cannot start an account.
"""
from datetime import datetime,timezone
from pathlib import Path
import argparse
import os
import json
import hashlib
import re
import subprocess
import tempfile
import gzip
import pandas as pd

RUN=Path(__file__).resolve().parents[1]
REG=RUN.parent


def sha(file):
    with file.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def write_once(path,body):
    if path.exists():
        if path.read_bytes()!=body:raise ValueError(f'conflicting immutable receipt {path}')
        return
    with tempfile.NamedTemporaryFile(dir=path.parent) as temp:
        temp.write(body);temp.flush();os.fsync(temp.fileno())
        try:os.link(temp.name,path)
        except FileExistsError:
            if path.read_bytes()!=body:raise


def material(signal):
    src=RUN/'forward/input_checks'/signal
    prepared=RUN/'forward/preparation'/signal
    root=RUN/'forward/inception'/signal
    root.mkdir(parents=True,exist_ok=True)
    required=['models.json','scores.csv','targets.csv','inventory.json','order_plan.json']
    assert all((prepared/k).is_file() for k in required)
    files=list(p for p in src.rglob('*') if p.is_file())+sorted(prepared.glob('*'))
    for file in [REG/'registration.sha256',REG/'config.yaml',*[RUN/'code'/k for k in ['context46.py','scores46.py','equity46.py','stepping.py','crossing.py','forward_features.py','forward_decisions.py','receipt46.py','live_inputs.py','forward_bars.py','membership_probe.py','forward_supplement.py']],*sorted((RUN/'results').glob('folds_h*.parquet'))]:
        files.append(file)
    def record(file):return {'path':os.path.relpath(file,REG),'sha256':sha(file)}
    # Tie local derived live inputs to both the original registration and the exact sources consumed.
    for line in (REG/'registration.sha256').read_text().splitlines():
        digest,path=line.split(maxsplit=1);assert sha(REG/path)==digest
    frozen=next(REG.parent.glob('36_*/private'))
    sources=[frozen/(k+'.parquet') for k in ['qfq_open','qfq_close','qfq_high','qfq_low','open','close','high','low','volume','money','turnover_rate','daily_members','market','features','labels']]
    files.extend(sources)
    for spec in ['36_*/src/features.py','40_*/train.py','37_*/extensions/original78*/model.py','44_*/alpha101/materialize.py',
                 '44_*/alpha101/formula_engine.py','44_*/code/signal_engine.py','44_*/code/prepare_signals.py','30_*/src/v5_factors.py',
                 '43_*/code/book43.py','42_*/state/weighted.cpp','44_*/outputs/signals/alpha101/h*/daily_training_factor_ic.parquet']:
        files.extend(REG.parent.glob(spec))
    files.extend(REG.parent.glob('43_*/outputs/sources/cap_*.parquet'))
    files.extend([Path.home()/'.cache/a_share/ep32'/name for name in ['industry_v1/members.parquet','extension_v2/sources/legacy_members.parquet','extension_v2/sources/legacy_catalog.parquet']])
    for p in [next(REG.parent.glob('44_*/outputs/features/alpha101/300.parquet')),next(REG.parent.glob('44_*/outputs/features/r78/300.parquet')),next(REG.parent.glob('44_*/alpha101/formulae.json'))]:
        files.append(p)
    refs=[record(p) for p in sorted(set(files))]
    inventory=record(prepared/'inventory.json')
    tradefile=next(src.glob('trade_cal-*.json.gz'))
    d=json.loads(gzip.decompress(tradefile.read_bytes()))['data']
    cal=pd.DataFrame(d['items'],columns=d['fields'])
    dates=sorted(pd.to_datetime(cal.loc[cal.is_open.astype(str)=='1','cal_date']))
    t=pd.Timestamp(signal)
    assert t in dates
    entry=min(x for x in dates if x>t)
    manifest=dict(experiment='EP46',revision=2,asof=signal,entry_open=str(entry.date())+'T09:30:00+08:00',
          previous_receipt_sha256=None,scope='inception_only',files=refs,opening_inventory=inventory,
          scores=record(prepared/'scores.csv'),targets=record(prepared/'targets.csv'),orders=record(prepared/'order_plan.json'),
          model=record(prepared/'models.json'),config=record(REG/'config.yaml'))
    path=root/'manifest.json'
    write_once(path,(json.dumps(manifest,sort_keys=True,ensure_ascii=False,indent=1)+'\n').encode())
    query=root/'digest.tsq'
    if not query.exists():
        data=subprocess.check_output(['openssl','ts','-query','-sha256','-cert','-data',str(path)],stderr=subprocess.DEVNULL)
        write_once(query,data)
    return path


def accept(manifest,reply):
    data=json.loads(manifest.read_text())
    for rec in data['files']:
        if sha(REG/rec['path'])!=rec['sha256']:raise ValueError('source hash changed')
    query=manifest.with_name('digest.tsq')
    for binding in [['-queryfile',str(query)],['-data',str(manifest)]]:
        subprocess.run(['openssl','ts','-verify','-in',str(reply),'-CApath','/etc/ssl/certs',*binding],check=True,capture_output=True)
    text=subprocess.check_output(['openssl','ts','-reply','-in',str(reply),'-text'],stderr=subprocess.DEVNULL,text=True)
    stamp=re.search(r'^Time stamp: (.+)$',text,re.M).group(1)
    stamp=datetime.strptime(re.sub(r'(\d\d:\d\d:\d\d)\.\d+',r'\1',stamp),'%b %d %H:%M:%S %Y GMT').replace(tzinfo=timezone.utc)
    open_time=datetime.fromisoformat(data['entry_open'])
    close_time=datetime.fromisoformat(data['asof']+'T15:00:00+08:00')
    if not close_time<=stamp<open_time:raise ValueError('timestamp outside the admissible preopen window')
    accepted=RUN/'forward'/'accepted'
    accepted.mkdir(exist_ok=True)
    # The registry is for a single inception. Later days require the existing inventory and receipt chain.
    write_once(manifest.with_name('external.tsr'),reply.read_bytes())
    write_once(accepted/'inception.json',json.dumps(dict(entry=data['entry_open'],timestamp=stamp.isoformat(),
        manifest_sha256=sha(manifest),external_sha256=sha(reply),manifest=str(manifest.relative_to(RUN))),sort_keys=True).encode())


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('signal');p.add_argument('--reply',type=Path)
    args=p.parse_args()
    manifest=material(args.signal)
    if args.reply:accept(manifest,args.reply)
    print(manifest)
