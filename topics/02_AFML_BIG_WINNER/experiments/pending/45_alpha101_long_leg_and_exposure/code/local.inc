// Independent one-sleeve diagnostic: preposition five sessions before entry.
extern "C" void local_books(int n,int days,int width,const int *ids,const int *den,
    const double *op,const double *cl,const unsigned char *buy,const unsigned char *sell,
    const int *actions,int na,double bf,double sf,double *result){
    for(int e=5;e+5<days;e++){
        if(!den[e-5] || !den[e])continue;
        double marks[11*13]={};
        int cut=replay(n,e-5,e+5,e+5,width,ids,den,op,cl,buy,sell,actions,na,0,1,bf,sf,marks,"",nullptr,"");
        double *row=result+size_t(e)*5;
        row[4]=cut;
        if(cut!=e+6)continue;
        row[0]=marks[5*13+8];row[1]=marks[10*13+8];
        for(int k=5;k<10;k++){
            if(k==5){row[2]=0;row[3]=0;}
            row[2]+=bf*marks[k*13+4];row[3]+=sf*marks[k*13+5];
        }
    }
}
