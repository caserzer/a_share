"""Verify the registered run, inventory evidence and materialize the execution register."""
from common import *
import json,re

def main():
    subprocess.run(['sha256sum','--quiet','-c','registration.sha256'],cwd=ROOT,check=True)
    cfg=(ROOT/'config.yaml').read_text().split('\nitems:\n')[1].split('\nincremental_residual:')[0]
    ids=re.findall(r'^  (\w+):',cfg,flags=re.M)
    methods={'V0':('四个原账冻结记录','复现','8 个分段账户','v0.csv'),
             'A1':('同覆盖近邻 RankIC','A1 - A1_ref','月净收益差','contrasts.csv'),
             'A2':('项目筛选执行同步 减 仅执行用项目费率','A2_project - A2_paperbridge','月净收益差','contrasts.csv'),
             'B1':('分段实际仓位匹配固定比例','B1_saving','指数下跌日减损','B1.csv'),
             'B2':('B1 趋势门控','B2_minus_B1_saving','指数下跌日减损','gate_trim.csv'),
             'C1':('原近邻','C1 - state','月净收益差','contrasts.csv'),
             'C2':('同秩输入系数加权','C2 - C2_ref','月净收益差','contrasts.csv'),
             'C3':('原近邻','C3 - state','月净收益差','contrasts.csv'),
             'D1':('近期近邻','D1_all_nearest - D1_recent_nearest','月净收益差','contrasts.csv'),
             'E1':('同内核精确 Top10','E1 - E_ref','月净收益差','contrasts.csv'),
             'AB1':('原排序 B1 门控','AB1 - B1','月净收益差','contrasts.csv'),
             'ABE1':('同内核门控精确 Top10','ABE1 - ABE_ref','月净收益差','contrasts.csv'),
             'F1':('登记后实际盘前封存','真实成熟窗口','成熟窗口数','forward_seals.csv')}
    for i in range(2,5):methods[f'D{i}']=('同覆盖四维',f'D{i}_all_nearest - D{i}_all_base','月净收益差','contrasts.csv')
    rows=[];contrast=pd.read_csv(OUT/'contrasts.csv');fees=['zero','paper','project']
    for item in ids:
        control,comp,endpoint,file=methods[item]
        row=dict(item=item,status='HISTORICAL_EXECUTED',baseline=control,contrast=comp,metric=endpoint,fee='project' if item=='A2' else 'paper',observations=67,unit='bp',artifact='outputs/'+file)
        if file=='contrasts.csv':
            v=contrast[(contrast.fee==row['fee'])&(contrast.contrast==comp)].set_index('segment')
            assert int(v.at['all','months'])==67
            row.update(seg1=v.at['1','mean_bp'],seg2=v.at['2','mean_bp'],combined=v.at['all','mean_bp'])
        if item=='B1':
            b=pd.read_csv(OUT/file).query("fee=='paper'").set_index('segment').down_saving_bp
            row.update(seg1=b['1'],seg2=b['2'],combined=b['all'])
        if item=='B2':
            b=pd.read_csv(OUT/file).query("fee=='paper' and contrast==@comp").set_index('segment')
            row.update(seg1=b.at[1,'mean_bp'],seg2=b.at[2,'mean_bp'],combined=np.average(b.mean_bp,weights=b.months))
        if item=='V0':row.update(status='PARITY_PASSED',observations=len(pd.read_csv(OUT/file)),unit='segment_accounts')
        if item in ('A1','B1'):row['status']='PRIMARY_CRITERIA_NOT_MET'
        if item=='F1':
            assert pd.read_csv(OUT/file).empty
            row.update(status='FORWARD_PENDING',observations=0,unit='mature_disjoint_H5',fee='paper')
        rows.append(row)
    assert set(ids)==set(methods)
    pd.DataFrame(rows).to_csv(ROOT/'run_register.csv',index=False)
    annual=pd.read_csv(OUT/'annual.csv');spans=pd.read_csv(OUT/'segments.csv')
    assert len(annual)==40*3*6 and len(spans)==40*3*2
    assert annual.next_missing_day.isna().all() and spans.next_missing_day.isna().all()
    files=list((OUT/'books').glob('*/*/*.parquet'))
    assert len(files)==2*(len(annual)+len(spans))
    assert pd.read_csv(OUT/'E_acceptance.csv').passed.all() and len(pd.read_csv(OUT/'E_checks.csv'))==96
    artifacts=[]
    for p in sorted(ROOT.rglob('*')):
        if p.is_file() and '__pycache__' not in p.parts and p.name!='artifact_sha256.csv':
            with p.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
            artifacts.append((str(p.relative_to(ROOT)),p.stat().st_size,digest))
    pd.DataFrame(artifacts,columns=['path','bytes','sha256']).to_csv(ROOT/'artifact_sha256.csv',index=False)
    for href in re.findall(r'\[[^\]]+\]\(([^)]+)\)',(ROOT/'REPORT.md').read_text()):
        assert (ROOT/href.split('#')[0]).exists(),href
    print(len(ids),'items;',len(files)//2,'accounts;',len(artifacts),'fingerprints')
if __name__=='__main__':main()
