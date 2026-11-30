"""Single-account frequency comparison from the frozen EP42 ETF basket targets."""
from pathlib import Path
import ctypes as ct
import subprocess
import sys
import tempfile

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.font_manager import FontProperties

HERE = Path(__file__).resolve().parent
ETFS = HERE.parent / 'results/etf'
EXPERIMENTS = HERE.parents[2]
sys.path.insert(0, str(next(EXPERIMENTS.glob('41_*')) / 'p1'))
import engine

ARM = 'nativeindustry_ridge'
NAMES = ['原十袖错峰', '每10个交易日整仓', '每自然月整仓']


def single_account_kernel(m, tmp):
    # Keep the full EP41 mark, fill, delayed-sale, action and fee implementation.
    # Supply the due date for each decision as an extra array; phase 0 owns all capital.
    src = (engine.HERE / 'book.cpp').read_text()
    edits = {
        'const char *orderlog) {': 'const char *orderlog, const int *next_due) {',
        'int active=(i-start)%10;': 'int active=0;',
        'i+10<=end': 'next_due[i]>i && next_due[i]<=end',
        'allocation/price[j],i+10': 'allocation/price[j],next_due[i]',
    }
    for old, new in edits.items():
        assert src.count(old) == 1, old
        src = src.replace(old, new)
    file = Path(tmp) / 'calendar.cpp'
    file.write_text(src)
    lib = file.with_suffix('.so')
    subprocess.run(['g++','-O2','-std=c++17','-shared','-fPIC',str(file),'-o',str(lib)],check=True)
    fn = ct.CDLL(str(lib)).replay
    fn.argtypes = [*m.kernel.argtypes, ct.c_void_p]
    return fn


def schedule(days, start, monthly):
    due = np.full(len(days), -1, dtype=np.int32)
    if monthly:
        months = days.to_period('M')
        first = np.flatnonzero(months[1:] != months[:-1]) + 1
        entries = np.r_[start, first[first > start]]
        due[entries[:-1]] = entries[1:]
    else:
        entries = np.arange(start, len(days), 10)
        due[entries] = entries + 10
    return due


def run():
    m = engine.load()
    old = m.kernel
    tg = pd.read_parquet(ETFS/'targets.parquet', filters=[('arm','=',ARM)])
    groups = tg.groupby('entry_idx')
    np.testing.assert_array_equal(groups.size(),groups.denominator.first())
    packed = engine.pack(m, {k:g.security_idx.to_numpy() for k,g in groups})
    original = pd.read_parquet(ETFS/'daily.parquet',filters=[('arm','=',ARM)])
    ix = pd.read_parquet(next(EXPERIMENTS.glob('38_*/three_track/results/index800.parquet')))
    assert set(ix.ts_code)=={'H00906.CSI'}
    index = ix.set_index(pd.to_datetime(ix.trade_date)).close
    frames,orders = [],[]
    with tempfile.TemporaryDirectory() as tmp:
        single = single_account_kernel(m,tmp)
        for seg,span in enumerate(engine.RANGES,1):
            start,end,stop = m.days.get_indexer(pd.to_datetime(span))
            m.kernel = old
            ref = original[original.stage==seg].set_index('date').sort_index()
            baseline = engine.simulate(m,packed,span)
            pd.testing.assert_frame_equal(baseline,ref[baseline.columns],rtol=1e-11,atol=1e-12)
            frames.append(baseline.assign(stage=seg,strategy=NAMES[0]))
            ten = engine.simulate(m,packed,span,phase=0)
            for name,monthly in zip(NAMES[1:],[False,True]):
                due = schedule(m.days,start,monthly)
                m.kernel = lambda *args: single(*args,due.ctypes.data)
                frame = engine.simulate(m,packed,span,phase=0)
                if not monthly:
                    pd.testing.assert_frame_equal(frame,ten,rtol=1e-11,atol=1e-12)
                assert frame.index.equals(ref.index), (name,seg,frame.index[-1])
                np.testing.assert_allclose(frame.fee,.001*frame.buy+.002*frame.sell,atol=1e-12)
                frames.append(frame.assign(stage=seg,strategy=name))
                for i in np.flatnonzero(due[start:stop+1]>0)+start:
                    orders.append((name,seg,m.days[i],m.days[i-1],m.days[due[i]] if due[i]<len(m.days) else pd.NaT,
                                   int(packed[1][i]),bool(due[i]<=end),frame.at[m.days[i],'planned']))
        m.kernel = old
    d = pd.concat(frames).reset_index()
    d['equity_yuan'] = d.nav*1e6
    d['index_nav'] = d.groupby(['strategy','stage']).date.transform(lambda dates:index.loc[dates].values/index.at[dates.iloc[0]])
    d['drawdown'] = d.nav / d.groupby(['strategy','stage']).nav.cummax().clip(lower=1)-1
    d.to_csv(HERE/'daily.csv',index=False,float_format='%.10f')
    pd.DataFrame(orders,columns='strategy stage entry signal nominal_exit seats due_within_contract planned'.split()).to_csv(HERE/'schedule.csv',index=False)
    metrics=[]
    for name,g in d.groupby('strategy',sort=False):
        parts=[]; bounds=[]
        for seg,x in g.groupby('stage'):
            x=x.copy()
            pre=x.nav.shift(fill_value=1.)
            x['r']=x.nav/pre-1
            x['idx_r']=x.index_nav/x.index_nav.shift(fill_value=1.)-1
            x['fee_rate']=x.fee/pre
            x['turn_rate']=(x.buy+x.sell)/pre
            for period,s in [('segment',x), *x.groupby(x.date.dt.year)]:
                basis=pre.at[s.index[0]]
                dd=(s.nav/s.nav.cummax().clip(lower=basis)-1).min()
                metrics.append(row(name,seg,period,s,dd))
            parts.append(x); bounds.append(x.drawdown.min())
        metrics.append(row(name,'all','covered_days',pd.concat(parts),min(bounds)))
    summary=pd.DataFrame(metrics)
    summary.to_csv(HERE/'metrics.csv',index=False,float_format='%.10f')
    plot(d)
    print(summary[summary.period.isin(['segment','covered_days'])].round(4).to_string(index=False))


def row(name,seg,period,x,dd):
    def perf(r,power):
        return np.expm1(np.log1p(r).sum()*power)
    n=len(x); a=perf(x.r,252/n);bench=perf(x.idx_r,252/n);vol=x.r.std()*np.sqrt(252)
    return dict(strategy=name,stage=seg,period=period,start=x.date.iloc[0],end=x.date.iloc[-1],days=n,
                net=perf(x.r,1) if seg!='all' else np.nan,ann_net=a,ann_index=bench,ann_excess=a-bench,
                vol=vol,sharpe0=x.r.mean()*252/vol if vol>1e-10 else np.nan,mdd=dd,
                annual_two_way_turnover=x.turn_rate.mean()*252,annual_fees=x.fee_rate.mean()*252)


def plot(d):
    plt.rcParams['font.family']=FontProperties(fname='/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc').get_name()
    fig,axes=plt.subplots(1,3,sharey=True,figsize=(14,5.6),gridspec_kw={'width_ratios':[589,411,391]})
    fig.subplots_adjust(left=.063,right=.978,top=.72,bottom=.20,wspace=.075)
    colors=['#536e80','#007d70','#b05d28']
    for ax,(seg,z) in zip(axes,d.groupby('stage')):
        for name,color in zip(NAMES,colors):
            x=z[z.strategy==name]
            ax.plot(x.date,x.nav*100,color=color,lw=1.35,label=name)
        ax.axhline(100,color='#b8c4cb',lw=.8,ls='--');ax.set_xlim(x.date.min(),x.date.max())
        ax.set_title(f'{x.date.min():%Y.%m.%d} — {x.date.max():%Y.%m.%d}',loc='left',fontsize=10)
        ax.spines[['top','right','left']].set_visible(False);ax.grid(axis='y',alpha=.2)
        ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[4,10]))
        ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y.%m'));ax.tick_params(labelsize=8)
    axes[0].set_ylabel('账户权益（万元）')
    fig.text(.063,.92,'行业 ETF 篮子内 R78 头部组合 · 不同换仓频率的逐日权益',size=21,weight='bold')
    fig.legend(*axes[0].get_legend_handles_labels(),loc='upper left',bbox_to_anchor=(.056,.86),ncol=3,frameon=False)
    fig.text(.063,.073,'每段初始本金 100 万元。整仓策略在段首启动，此后每 10 个交易日或每月首个交易日开盘调仓；实际成交扣费。',fontsize=10)
    fig.savefig(HERE/'equity.png',dpi=175);plt.close(fig)


if __name__=='__main__':
    run()
