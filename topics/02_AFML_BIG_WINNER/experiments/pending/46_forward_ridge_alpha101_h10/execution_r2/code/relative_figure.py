"""Market-relative wealth shown within each independently funded historical segment."""
from context46 import RESULT,RUN,pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.font_manager import FontProperties


def run():
    plt.rcParams['font.family']=FontProperties(fname='/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc').get_name()
    data=pd.read_parquet(RESULT/'mix_daily.parquet')
    fig,axes=plt.subplots(2,2,figsize=(11.7,6.7),sharex='col',sharey='row',
                         gridspec_kw={'width_ratios':[2.1,1]})
    for c,(scope,g) in enumerate(data.groupby('scope',sort=True)):
        g=g.set_index('date')
        axes[0,c].set_title(f'{g.index[0]:%Y.%m.%d} — {g.index[-1]:%Y.%m.%d}',loc='left',fontsize=11)
        for y,curves in enumerate([[('H5_T10','原 H5 / Top10','#147465'),('H10_T30','新 H10 / Top30','#ae572a')],
                                   [('mix_H5','70% Ridge 缓冲 ＋ 30% 原 H5','#147465'),('mix_H10','70% Ridge 缓冲 ＋ 30% 新 H10','#ae572a'),('Rbuf','Ridge 缓冲','#626e80')]]):
            ax=axes[y,c]
            for key,label,color in curves:
                v=g[key]/g.market
                ax.plot(v.index,100*v/v.iloc[0],label=label,color=color,linewidth=1.5 if key!='Rbuf' else 1.,ls='--' if key=='Rbuf' else '-')
            ax.axhline(100,c='#8d9398',lw=.8)
            ax.grid(axis='y',alpha=.18)
            ax.spines[['top','right']].set_visible(False)
            ax.set_xlim(g.index.min(),g.index.max())
            ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[1,7]))
            ax.xaxis.set_major_formatter(mdates.DateFormatter('%y.%m'))
            if not c:ax.legend(loc='upper left',fontsize=9,frameon=False)
    axes[0,0].set_ylabel('B10 相对净值')
    axes[1,0].set_ylabel('组合相对净值')
    fig.suptitle('同一笔资金，相对沪深300全收益指数的表现',x=.07,ha='left',fontsize=17)
    fig.subplots_adjust(left=.08,bottom=.13,top=.87,hspace=.27,wspace=.07)
    fig.text(.08,.035,'每段首个共同收盘归一为 100，买 10、卖 20 bp。组合按段初 70/30 出资，使用独立成交账。',fontsize=9)
    fig.savefig(RUN/'relative_wealth.png',dpi=150)
    plt.close(fig)


if __name__=='__main__':run()
