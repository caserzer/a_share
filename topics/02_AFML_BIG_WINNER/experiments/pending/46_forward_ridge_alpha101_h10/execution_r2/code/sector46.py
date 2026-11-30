"""Accumulate industry capital, old-to-open plus open-to-mark P&L and actual fees in the I1 kernel."""
from context46 import np, pd


def instrument(source):
    edits={
        'const int *calendar) {':'const int *calendar,const int *sectors,int ng,double *exposure) {',
        'int active=calendar?0:':'double *sector=exposure+size_t(i-start)*ng*4; const int *group=sectors+size_t(i)*n; int active=calendar?0:',
        'if(trace)for(const auto &h:lots[p])prior[p][h.first]=h.second.units;':
            'for(auto h:lots[p]) sector[group[h.first]*4+2]+=h.second.units*(price[h.first]-cl[size_t(i-1)*n+h.first]);\n            if(trace)for(const auto &h:lots[p])prior[p][h.first]=h.second.units;',
        'wanted[p][j]=allocation;':'wanted[p][j]=allocation; sector[group[j]*4]+=allocation;',
        'if(trace)paid[p][j]=fee;':'sector[group[j]*4+3]+=fee; if(trace)paid[p][j]=fee;',
        'positions[h.first]+=value;nav+=value;':'sector[group[h.first]*4+1]+=value; sector[group[h.first]*4+2]+=h.second.units*(mark[h.first]-price[h.first]); positions[h.first]+=value;nav+=value;'
    }
    for old,new in edits.items():
        assert source.count(old)==1,old
        source=source.replace(old,new)
    return source


def summarize(df,values,sectors,tag):
    np.testing.assert_allclose(values[:,:,3].sum(axis=1),df.fee,rtol=0,atol=1e-9)
    np.testing.assert_allclose(values[:,:,1].sum(axis=1)+df.cash.to_numpy(),df.nav.to_numpy(),rtol=0,atol=1e-9)
    np.testing.assert_allclose(values[:,:,2].sum(axis=1),df.gross_pnl,rtol=0,atol=1e-9)
    nav=df.nav.to_numpy()[:,None]
    funded=(values[:,:,1]/nav).mean(axis=0)
    out=pd.DataFrame({'sector':sectors,'planned':values[:,:,0].sum(axis=0),'mean_stock_weight':funded,'gross_pnl':values[:,:,2].sum(axis=0),'fees':values[:,:,3].sum(axis=0)})
    return out[(out.planned!=0)|(out.mean_stock_weight!=0)|(out.gross_pnl!=0)].assign(**tag)
