"""Verify immutable input references and every locally inventoried execution artifact."""
import argparse
import csv
import gzip
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
import pandas as pd

RUN=Path(__file__).resolve().parents[1]
REG=RUN.parent
P=REG.parent


def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def write_index(dest,files):
    with dest.open('w') as handle:
        w=csv.writer(handle)
        w.writerow(['path','bytes','sha256'])
        for p in sorted(set(x.resolve() for x in files)):
            w.writerow([os.path.relpath(p,RUN),p.stat().st_size,sha(p)])


def verify(path):
    for row in csv.DictReader(path.open()):
        p=RUN/row['path']
        assert p.stat().st_size==int(row['bytes']) and sha(p)==row['sha256'],p


def build():
    mf=RUN/'forward/inception/2026-11-30/manifest.json'
    data=json.loads(mf.read_text())
    files=[]
    for r in data['files']:
        f=(REG/r['path']).resolve()
        assert sha(f)==r['sha256'],f
        if not f.is_relative_to(RUN):files.append(f)
    for line in (REG/'registration.sha256').read_text().splitlines():
        expected,ref=line.split(maxsplit=1);p=(REG/ref).resolve()
        assert sha(p)==expected
        files.append(p)
    for spec in ['42_*/state/*.cpp','42_*/state/core42.py','41_*/p1/book.cpp','41_*/p1/engine.py',
        '41_*/p1/matching.py','42_*/events/event_account.py','42_*/events/industry_rebalance/replay.py',
        '42_*/events/industry_rebalance/daily.csv','42_*/events/unit_history.csv','42_*/events/results/etf/opportunities.parquet',
        '42_*/events/results/*5120*parquet','42_*/events/results/*5128*parquet',
        '43_*/outputs/fundamental/strict/*.parquet','43_*/outputs/fundamental/strict/issuer_status.csv',
        '43_*/outputs/fundamental/primary_cells/*.json','43_*/outputs/fundamental/primary_cells/*.pdf',
        '45_*/outputs/scores.parquet','45_*/followup_r2/results/defensive_inputs.parquet','45_*/followup_r2/results/books/B10/*/*.parquet',
        '45_*/outputs/books/C1/*/*.parquet','45_*/outputs/books/equal/*/*.parquet','43_*/outputs/accounts/300/W/buf/*/transactions.parquet',
        '43_*/outputs/accounts/300/W/R/*/transactions.parquet','36_*/private/net_excess_20261116/H00300.CSI.json',
        '38_*/three_track/results/index800.parquet','42_*/state/results/states.parquet','44_*/outputs/features/r78/states.parquet']:
        files.extend(P.glob(spec))
    market=Path.home()/'.cache/a_share/ep38_three_track/market'
    files.extend(market/name for name in ['open.parquet','close.parquet','qfq_open.parquet','qfq_close.parquet','money.parquet','daily_members.parquet'])
    write_index(RUN/'input_sha256.csv',files)
    text=subprocess.check_output(['openssl','ts','-query','-in',str(mf.with_name('digest.tsq')),'-text'],stderr=subprocess.DEVNULL,text=True)
    digestbytes=[]
    for line in text.splitlines():
        match=re.search(r'^\s*[0-9a-f]{4}\s+-\s+(.*)$',line,re.I)
        if match:digestbytes.extend(re.findall(r'\b[0-9a-fA-F]{2}\b',match.group(1)[:49]))
    assert ''.join(digestbytes).lower()==sha(mf)
    assert not (RUN/'forward/accepted/inception.json').exists()
    assert len(pd.read_csv(RUN/'run_register.csv'))==11
    for row in pd.read_csv(RUN/'run_register.csv').itertuples():
        assert (RUN/row.evidence).exists()
    for link in re.findall(r'\]\(([^)]+)\)',(RUN/'REPORT.md').read_text()):
        if link!='artifact_sha256.csv':assert (RUN/link).is_file(),link
    files=[p for p in RUN.rglob('*') if p.is_file() and '__pycache__' not in p.parts
           and '.pytest_cache' not in p.parts and p.name!='artifact_sha256.csv']
    write_index(RUN/'artifact_sha256.csv',files)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--build',action='store_true')
    if parser.parse_args().build:build()
    for name in ['input_sha256.csv','artifact_sha256.csv']:verify(RUN/name)
    print('Input and execution hashes verified.')
