#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <map>
#include <set>
#include <vector>
struct Position {int stock,due; double units;};
struct Event {int sleeve,stock,old_due,due;double old_units,units,target,flow,blocked;};
using Book=std::vector<Position>;
extern "C" int renew(int n,int start,int end,int width,const int* rank,const double* op,const double* cl,
        const unsigned char* buy,const unsigned char* sell,const int* act,int na,
        int hold,int sleeves,const int* schedule,const int* denom,const double* gate,double retention,double bf,double sf,double* out,const char* filepath){
    FILE* file=filepath?std::fopen(filepath,"w"):nullptr;
    if(filepath && !file)return -1;
    std::vector<Book> books(sleeves);
    std::vector<double> cash(sleeves,1.0/sleeves);
    double prev=1;
    for(int i=start;i<=end;i++){
        const double* price=op+size_t(i)*n;
        auto canbuy=buy+size_t(i)*n;auto cansell=sell+size_t(i)*n;
        double empty_cash=0,active_seats=0,held_lots=0;
        double open=0,planned=0,blocked=0,bought=0,sold=0,fees=0,crossed=0;
        std::map<int,double> buys,sells;
        std::vector<Event> events;
        for(int p=0;p<sleeves;p++){
            auto &book=books[p];
            for(auto &lot:book){
                for(int z=0;z<na;z++)if(i>=act[z*3+2] && lot.stock==act[z*3]){
                    int next=act[z*3+1];
                    if(!(price[next]>0 && price[lot.stock]>0)){if(file)std::fclose(file);return i;}
                    events.push_back({p,lot.stock,lot.due,-1,lot.units,0,0,0,0});
                    lot.units*=price[lot.stock]/price[next];lot.stock=next;
                    events.push_back({p,next,-1,lot.due,0,lot.units,0,0,0});
                }
            }
            const bool decide=schedule[i]==p && i+hold<=end && denom[i]>0 && std::none_of(book.begin(),book.end(),[i](Position lot){return lot.due>i;});
            double equity=cash[p]; for(auto lot:book)equity+=lot.units*price[lot.stock];
            open+=equity;
            if(!decide && std::none_of(book.begin(),book.end(),[i](Position l){return l.due<=i;}))continue;
            if(!std::isfinite(equity)){if(file)std::fclose(file);return i;}
            if(!decide){
                Book carry;
                for(auto lot:book){
                    if(lot.due>i){carry.push_back(lot);continue;}
                    double value=lot.units*price[lot.stock];
                    bool exit=cansell[lot.stock];
                    double flow=exit?-value:0;
                    events.push_back({p,lot.stock,lot.due,exit?-1:lot.due,lot.units,exit?0.:lot.units,0,flow,exit?0.:-value});
                    if(exit)sells[lot.stock]+=value;else carry.push_back(lot);
                }
                book.swap(carry);continue;
            }
            std::map<int,double> holdings;std::map<int,int> due;
            for(auto lot:book){holdings[lot.stock]+=lot.units;due[lot.stock]=lot.due;}
            std::set<int> targets;
            const int* picks=rank+size_t(i)*width;
            int count=0;while(count<width && picks[count]>=0)count++;
            if(decide){
                int cutoff=std::min(count,std::max(denom[i],int(std::ceil(retention*count))));
                for(int k=0;k<cutoff && int(targets.size())<denom[i];k++)
                    if(holdings.count(picks[k]))targets.insert(picks[k]);
                for(int k=0;k<count && int(targets.size())<denom[i];k++)targets.insert(picks[k]);
            }
            double locked=0,proceeds=0;
            for(auto &h:holdings)if(!targets.count(h.first)){
                if(due[h.first]<=i && cansell[h.first])proceeds+=h.second*price[h.first];
                else locked+=h.second*price[h.first];
            }
            auto remaining=[&](double target){
                double c=cash[p]+proceeds*(1-sf);
                for(int j:targets){
                    auto it=holdings.find(j); double diff=target-(it==holdings.end()?0:it->second*price[j]);
                    if(diff>0 && canbuy[j])c-=diff*(1+bf);
                    if(diff<0 && cansell[j])c-=diff*(1-sf);
                }
                return c;
            };
            double target=targets.empty()?0:(equity-locked)/denom[i];
            if(remaining(target)<0){
                double low=0,high=target;
                for(int k=0;k<48;k++){double mid=(low+high)/2;if(remaining(mid)>=0)low=mid;else high=mid;}
                target=low;
            }
            active_seats=targets.size();
            empty_cash=target*gate[i]*(denom[i]-active_seats);
            target*=gate[i];
            planned+=target*targets.size();
            for(int j:targets)holdings.try_emplace(j,0.);
            Book next;
            for(auto h:holdings){
                int j=h.first;double before=h.second,old=before>0?before*price[j]:0;
                bool selected=targets.count(j);int prior=before>0?due[j]:-1;
                double wanted=selected?target:(prior>i?old:0);
                double delta=wanted-old;
                double flow=(delta>0?canbuy[j]:cansell[j])?delta:0;
                if(flow!=0 && !(price[j]>0)){if(file)std::fclose(file);return i;}
                double units=flow==0?before:std::max(0.,(old+flow)/price[j]);
                int expiry=units>0?(selected?i+hold:prior):-1;
                if(units>0)next.push_back({j,expiry,units});
                double unfilled=delta-flow;
                if(unfilled>0)blocked+=unfilled;
                events.push_back({p,j,prior,expiry,before,units,wanted,flow,unfilled});
                if(flow>0)buys[j]+=flow;else sells[j]-=flow;
            }
            book.swap(next);
        }
        for(auto e:events){
            double b=buys[e.stock],s=sells[e.stock],cross=std::min(b,s);
            double ext=e.flow>0?e.flow*(1-cross/b):(s?e.flow*(1-cross/s):0);
            double fee=ext>0?bf*ext:-sf*ext;
            bought+=std::max(0.,ext);sold+=std::max(0.,-ext);fees+=fee;
            if(e.flow>0)crossed+=e.flow-ext;
            cash[e.sleeve]-=e.flow+fee;
            if(file)std::fprintf(file,"%d,%d,%d,%d,%d,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g,%.17g\n",i,e.sleeve,e.stock,e.old_due,e.due,e.old_units,e.units,e.target,e.flow,ext,fee,e.blocked);
        }
        double nav=0,c=0,hhi=0,maximum=0;std::map<int,double> values;
        auto mark=(i==end?op:cl)+size_t(i)*n;
        for(int p=0;p<sleeves;p++){
            if(cash[p]<-1e-8){if(file)std::fclose(file);return -2;}
            c+=cash[p];held_lots+=books[p].size();
            for(auto h:books[p]){
                double val=h.units*mark[h.stock];
                if(!std::isfinite(val)){if(file)std::fclose(file);return i;}
                values[h.stock]+=val;
            }
        }
        nav=c;for(auto v:values)nav+=v.second;
        for(auto v:values){double w=v.second/nav;hhi+=w*w;maximum=std::max(maximum,w);}
        double row[]={nav,c,fees,crossed,bought,sold,planned,blocked,open,nav-prev+fees,hhi,maximum,double(values.size()),double(denom[i]),active_seats,empty_cash,held_lots};
        std::copy(row,row+17,out+size_t(i-start)*17);prev=nav;
    }
    if(file)std::fclose(file);return end+1;
}
