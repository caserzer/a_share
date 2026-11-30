"""Step the two frozen equity kernels at ordinary closes, with restorable sleeve inventories."""
import ctypes as ct
from pathlib import Path
import subprocess
import tempfile
from context46 import E42, E43, REG, np
from afml_big_winner.backtest import staggered
from core42 import FIELDS as OLD_FIELDS


def change(source, before, after):
    if source.count(before)!=1:
        raise ValueError(f'upstream kernel changed at {before}')
    return source.replace(before,after)


def source_for(legacy):
    path=E42/'state/weighted.cpp' if legacy else Path(staggered.__file__).with_suffix('.cpp')
    source=path.read_text()
    anchor='extern "C" int '+('replay' if legacy else 'renew')
    state=('static std::map<int,Lot> lots[10];' if legacy else 'static std::vector<Book> books;')
    lots='lots' if legacy else 'books'
    insert=('lots[p][j]={units,due};' if legacy else 'books[p].push_back({j,due,units});')
    fields=('h.first,h.second.due,h.second.units' if legacy else 'h.stock,h.due,h.units')
    reset=('for(auto &book:lots)book.clear();' if legacy else 'books.assign(s,{});')
    state += '''
    static std::vector<double> cash, events46, inventory46;
    static double previous;
    static int origin, last;
    extern "C" void initialize(int s,int a) { RESET cash.assign(s,1./s);previous=1.;origin=a; }
    extern "C" void day_end(int d){last=d;events46.clear();}
    extern "C" int event_count(){return events46.size()/5;}
    extern "C" const double* event_data(){return events46.data();}
    extern "C" void refund(int p,double amount){cash[p]+=amount;previous+=amount;}
    extern "C" void restore_lot(int p,int j,int due,double units){INSERT}
    extern "C" void restore_cash(int p,double value){cash[p]=value;}
    extern "C" void restore_nav(double value){previous=value;}
    extern "C" double previous_nav(){return previous;}
    extern "C" const double* cash_data(){return cash.data();}
    extern "C" int inventory_count(){
        inventory46.clear();
        for(int p=0;p<(int)cash.size();p++)for(auto h:LOTS[p]){
            double row[]={double(p),FIELDS};inventory46.insert(inventory46.end(),row,row+4);
        }
        return inventory46.size()/4;
    }
    extern "C" const double* inventory_data(){return inventory46.data();}
    '''.replace('RESET',reset).replace('INSERT',insert).replace('LOTS',lots).replace('FIELDS',fields)
    if legacy:
        state='#include "'+str(E43/'code/decision.hpp')+'"\n'+state
        source=change(source,'std::map<int,Lot> lots[10];\n    double cash[10]={};\n    for(int p=0;p<10;++p) cash[p]=phase<0 ? .1 : (p==phase);','')
        source=change(source,'double lastnav=1;', 'double &lastnav=previous;')
        source=change(source,'(i-start)%10','(i-origin)%10')
        source=change(source,'bool expired=', '''std::vector<int> chosen; std::vector<double> allocation;
            bool custom=decision && conf.mode;
            if(custom){choose43(width,denom[i],picks,weights+size_t(i)*width,lots[p],cash[p],
                cl+size_t(i-1)*n,sell+size_t(i-1)*n,chosen,allocation);picks=chosen.data();}
            bool expired=''')
        source=change(source,'return weights?', 'return custom?allocation[k]:weights?')
        source=change(source,'count<width &&','count<(custom?(int)chosen.size():width) &&')
        source=change(source,'if(trace)paid[p][j]=fee;', '''events46.insert(events46.end(),{double(p),double(j),f.second,left,fee});
                    if(trace)paid[p][j]=fee;''')
    else:
        source=change(source,'std::vector<Book> books(sleeves);\n    std::vector<double> cash(sleeves,1.0/sleeves);','')
        source=change(source,'double prev=1;', 'double &prev=previous;')
        source=change(source,'i<=end;i++','i<=last;i++')
        source=change(source,'return end+1;', 'return last+1;')
        source=change(source,'bought+=std::max', '''if(e.flow!=0)events46.insert(events46.end(),{double(e.sleeve),double(e.stock),e.flow,ext,fee});
            bought+=std::max''')
    return change(source,anchor,state+'\n'+anchor)


def compile_book(tmp,legacy,name,legacy_hold=10):
    path=Path(tmp)/f'{name}.cpp'
    source=source_for(legacy)
    if legacy and legacy_hold==5:
        source=source.replace('p<10;', 'p<5;').replace('(i-origin)%10','(i-origin)%5').replace('i+10','i+5')
    path.write_text(source)
    output=path.with_suffix('.so')
    subprocess.run(['g++','-O3','-std=c++17','-Wno-narrowing','-shared','-fPIC',str(path),'-o',str(output)],check=True)
    return ct.CDLL(str(output))


class StepBook:
    def __init__(self,lib,m,ranks,seats,start,h,legacy=False,buffer=.15,mode=1):
        self.lib,self.m,self.start,self.h,self.legacy=lib,m,start,h,legacy
        self.ranks=np.ascontiguousarray(ranks,dtype='i4')
        self.seats=np.ascontiguousarray(np.broadcast_to(seats,(len(m.days),)),dtype='i4')
        self.phase=np.ascontiguousarray((np.arange(len(m.days))-start)%h,dtype='i4')
        self.gate=np.ones(len(m.days))
        self.buffer=buffer
        addr=ct.c_void_p
        if legacy:
            self.weights=np.zeros(self.ranks.shape) if mode else None
            lib.setup43.argtypes=[ct.c_int,ct.c_double,ct.c_double]
            lib.setup43(mode,.05,0)
            lib.replay.argtypes=[ct.c_int]*5+[addr]*7+[ct.c_int]*3+[ct.c_double]*2+[addr,ct.c_char_p,addr,ct.c_char_p]
        else:
            lib.renew.argtypes=[ct.c_int]*4+[addr]*6+[ct.c_int]*3+[addr]*3+[ct.c_double]*3+[addr,ct.c_char_p]
        for name in ('event_data','cash_data','inventory_data'):
            getattr(lib,name).restype=ct.POINTER(ct.c_double)
        lib.previous_nav.restype=ct.c_double
        lib.restore_lot.argtypes=[ct.c_int]*3+[ct.c_double]
        lib.restore_cash.argtypes=[ct.c_int,ct.c_double]
        lib.restore_nav.argtypes=[ct.c_double]
        lib.refund.argtypes=[ct.c_int,ct.c_double]
        lib.initialize.argtypes=[ct.c_int,ct.c_int]
        lib.day_end.argtypes=[ct.c_int]
        lib.initialize(h,start)
        self.fields=OLD_FIELDS if legacy else staggered.FIELDS

    def view(self,key,n,cols):
        if n==0:
            return np.zeros((0,cols))
        return np.ctypeslib.as_array(getattr(self.lib,key)(),shape=(n*cols,)).reshape(n,cols).copy()

    def snapshot(self):
        return (self.lib.previous_nav(),self.view('cash_data',self.h,1).ravel(),
                self.view('inventory_data',self.lib.inventory_count(),4))

    def restore(self,snapshot):
        nav,cash,lots=snapshot
        self.lib.initialize(self.h,self.start)
        self.lib.restore_nav(nav)
        for p,x in enumerate(cash):
            self.lib.restore_cash(p,x)
        for p,j,due,u in lots:
            self.lib.restore_lot(int(p),int(j),int(due),u)

    def step(self,i,end):
        lib,m=self.lib,self.m
        lib.day_end(i)
        out=np.full(len(self.fields),np.nan)
        planes=[x.ctypes.data for x in m.planes]
        if self.legacy:
            cut=lib.replay(m.n,i,end,i,self.ranks.shape[1],self.ranks.ctypes.data,self.seats.ctypes.data,*planes,len(m.planes[-1]),
                           -1,1,.001,.002,out.ctypes.data,b'',self.weights.ctypes.data if self.weights is not None else None,b'')
        else:
            cut=lib.renew(m.n,i,end,self.ranks.shape[1],self.ranks.ctypes.data,*planes,len(m.planes[-1]),self.h,self.h,
                          self.phase.ctypes.data,self.seats.ctypes.data,self.gate.ctypes.data,self.buffer,.001,.002,out.ctypes.data,None)
        if cut!=i+1:
            raise ValueError(f'strict mark unavailable or insolvent on {m.days[i]}')
        events=self.view('event_data',lib.event_count(),5)
        return out,events
