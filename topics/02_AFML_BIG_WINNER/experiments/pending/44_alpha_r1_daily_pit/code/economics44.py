"""Match dates for annual contrasts and for the seats-by-holding-period experiment."""
from functools import lru_cache
from pathlib import Path
import numpy as np
import pandas as pd

from paired44 import ROOT, SUMMARY, OUT, KEY, stats

@lru_cache(maxsize=128)
def nav(path):
    return pd.read_parquet(path,columns=['nav']).nav


def annual_pairs():
    annual=pd.read_csv(SUMMARY/'annual.csv',dtype={'pool':str})
    result=[]
    for gr,g in annual[annual.segment.ne(2025)&annual.seats.ne('Pool')].groupby(KEY+['segment','year']):
        meta=dict(zip(KEY+['segment','year'],gr))
        paths=ROOT/'outputs/accounts'/meta['family']/meta['pool']/f"h{meta['signal_h']}"/f"H{meta['hold']}"/meta['seats']
        by_arm=g.set_index('arm')
        filename=f"daily_{meta['segment']}.parquet"
        for arm,base in [('state','rolling'),('state','random')]+[(a,'static') for a in by_arm.index if a!='static']:
            if arm not in by_arm.index or base not in by_arm.index:
                continue
            start=pd.Timestamp(max(by_arm.at[arm,'start'],by_arm.at[base,'start']))
            end=pd.Timestamp(min(by_arm.at[arm,'end'],by_arm.at[base,'end']))
            if end<start:
                continue
            returns=[]
            for a in [arm,base]:
                curve=nav(paths/a/meta['fee_scheme']/filename)
                k=curve.index.get_loc(start)
                returns.append(curve.at[end]/(curve.iloc[k-1] if k else 1.)-1)
            result.append(dict(meta,arm=arm,baseline=base,start=start,end=end,arm_net=returns[0],
                               baseline_net=returns[1],paired_net=returns[0]-returns[1]))
    pd.DataFrame(result).to_csv(OUT/'annual_pairs.csv',index=False)


def factorial():
    monthly=pd.read_csv(SUMMARY/'monthly.csv',dtype={'pool':str})
    x=monthly.query("signal_h==10 and segment!=2025 and seats!='Pool' and fee_scheme=='project'")
    rows=[]
    for (family,pool,arm),g in x.groupby(['family','pool','arm']):
        f=g.pivot(index=['segment','month'],columns=['seats','hold'],values='net').dropna().sort_index()
        if f.empty:
            continue
        for seg,sub in [('all',f),*f.groupby(level=0)]:
            means={f'{seat}_H{h}_bp':sub[(seat,h)].mean()*1e4 for seat,h in f.columns}
            row=dict(family=family,pool=pool,arm=arm,segment=seg,months=len(sub),**means)
            for h in (5,10):
                row[f'D10_minus_Top10_H{h}_bp']=means[f'D10_H{h}_bp']-means[f'Top10_H{h}_bp']
            for seat in ['Top10','D10']:
                row[f'H10_minus_H5_{seat}_bp']=means[f'{seat}_H10_bp']-means[f'{seat}_H5_bp']
            row['interaction_bp']=row['D10_minus_Top10_H10_bp']-row['D10_minus_Top10_H5_bp']
            rows.append(row)
    pd.DataFrame(rows).to_csv(OUT/'factorial_common_months.csv',index=False)


def prices():
    rows=[]
    for path in sorted((ROOT/'outputs/daily_vwap').glob('monthly_*.csv')):
        f=pd.read_csv(path)
        for scheme,g in f.groupby('fee_scheme'):
            dataset=g.pivot(index=['segment','month'],columns='arm',values='net').dropna().reset_index()
            dataset['diff_bp']=(dataset['state']-dataset['rolling'])*1e4
            for seg,sub in [('all',dataset),*dataset.groupby('segment')]:
                rows.append(dict(family=f.family.iloc[0],fee_scheme=scheme,segment=seg,
                                  **stats(sub,True)))
    pd.DataFrame(rows).to_csv(OUT/'daily_vwap_contrasts.csv',index=False)


def figure():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.family':'Noto Sans CJK JP','font.size':10,'axes.spines.top':False,'axes.spines.right':False})
    fig,axs=plt.subplots(1,2,figsize=(12.5,4.1),sharey=True,layout='constrained')
    root=ROOT/'outputs/accounts/r78/300/h10/H10'
    for seg,ax in enumerate(axs,1):
        for arm,name,color in [('state','状态条件','#125d91'),('rolling','滚动60日','#cc602e'),('static','季度静态','#71658a'),('equal','同池等权','#72856d')]:
            s=nav(root/('Pool' if arm=='equal' else 'D10')/arm/'project'/f'daily_{seg}.parquet')
            ax.plot(s.index,s,label=name,color=color,lw=1.65 if arm in ['state','rolling'] else 1,alpha=1 if arm in ['state','rolling'] else .85)
        ax.axhline(1,lw=.6,color='#9fa5aa',ls=':')
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3,maxticks=7))
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
        ax.tick_params(axis='x',rotation=25)
        ax.grid(axis='y',alpha=.23)
        ax.set_title(f'第{seg}段　{s.index[0]:%Y-%m-%d} 起账',loc='left',fontsize=11)
    axs[0].set_ylabel('净值（各段期初 = 1）')
    axs[0].legend(loc='lower left',frameon=False,ncols=2,fontsize=9)
    fig.suptitle('沪深300 · R78 · D10/H10　项目费率下的实际净值',fontsize=15)
    fig.savefig(OUT/'primary_nav.png',dpi=165)
    plt.close(fig)

if __name__=='__main__':
    OUT.mkdir(parents=True,exist_ok=True)
    annual_pairs()
    factorial()
    prices()
    figure()
