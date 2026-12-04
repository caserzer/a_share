"""Comparable daily net asset paths and underwater depth for the four primary rules."""
from env54 import *
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
def main():
    f=pd.read_parquet(OUT/"daily_accounts.parquet");colors={"P_LEG":"#172c46","H5_SPLIT":"#bb562a","RIDGE_SPLIT":"#007e7b","DELAY3":"#795fa5","CAP125":"#b68a07"}
    fig,axes=plt.subplots(2,2,figsize=(12,6.8),sharex=True,sharey="row",gridspec_kw={"height_ratios":[2,1]})
    for ph in (0,1):
        for n,col in colors.items():
            z=f[(f.phase==ph)&(f.arm==n)].set_index("date").nav
            nav=pd.concat([pd.Series([CAP],index=[DAYS[A-1]]),z])/1e6
            axes[0,ph].plot(nav.index,nav,color=col,label=n,linewidth=1.5 if n=="P_LEG" else 1,alpha=.96)
            axes[1,ph].plot(nav.index,nav/nav.cummax()-1,color=col,linewidth=.82)
        axes[0,ph].set_title("Phase "+str(ph),loc="left",fontweight="bold")
        for ax in axes[:,ph]:
            ax.grid(axis="y",alpha=.21);ax.spines[["top","right"]].set_visible(False)
            ax.axvline(DAYS[MID],linestyle="--",color="#75818b",lw=.7)
        axes[1,ph].yaxis.set_major_formatter(PercentFormatter(1,decimals=0))
    axes[0,0].set_ylabel("Net assets  /  CNY million");axes[1,0].set_ylabel("Drawdown")
    handles,labels=axes[0,0].get_legend_handles_labels()
    fig.legend(handles,labels,ncol=5,loc="upper center",bbox_to_anchor=(.5,.946),frameon=False)
    fig.suptitle("EP54   |   Dynamic reserve repayments",fontsize=17,fontweight="bold",y=.995)
    fig.subplots_adjust(top=.84,bottom=.10,left=.078,right=.98,wspace=.10,hspace=.21)
    fig.savefig(OUT/"primary_daily_nav.png",dpi=156,facecolor="white");plt.close(fig)
if __name__=="__main__":main()
