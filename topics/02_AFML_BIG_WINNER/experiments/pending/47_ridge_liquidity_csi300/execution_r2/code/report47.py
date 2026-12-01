from paths47 import *
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

def fmt(x,n=2):
    return f'{x:,.{n}f}' if pd.notna(x) else '—'
def table(headers,rows):
    return '\n'.join(['| '+' | '.join(headers)+' |','|'+'|'.join(['---']*len(headers))+'|',*['| '+' | '.join(map(str,r))+' |' for r in rows]])
def run():
    s=pd.read_csv(OUT/'account_summary.csv');stats=pd.read_csv(OUT/'paired_statistics.csv');ic=pd.read_parquet(OUT/'daily_ic_300.parquet').groupby('arm').rankic.mean()
    h=pd.read_parquet(OUT/'h1_date_cells.parquet')
    prime=s[(s.pool=='300') & (s.capital==5000000)&s.arm.isin(['A','B'])]
    primary=stats[(stats.pool=='300')&(stats.capital==5000000)&(stats.comparison=='B-A')&(stats.stage=='all')]
    complete=len(prime)==4 and prime.status.eq('complete').all() and len(primary)==1 and primary.n.iloc[0]==67
    gate=complete and prime.fill_ratio.min()>=.9 and primary.bp.iloc[0]>0 and primary.lower.iloc[0]>0 and primary.drop3.iloc[0]>0
    obs=primary.iloc[0] if len(primary) else None
    summary='当前未达到前瞻提名条件。' if not gate else '满足历史提名条件。独立前瞻样本从另行登记并封存后的信号起算。'
    primary_line=(f'500 万元主账有 {int(obs.n)} 个成对完整月，B 减 A 月均 {fmt(obs.bp)} bp。' if obs is not None else '500 万元主账尚无可估的成对完整月。')
    if complete:primary_line+=f'三月块重抽样的 95% 区间为 [{fmt(obs.lower)}, {fmt(obs.upper)}] bp，各段分别删去最强三月后为 {fmt(obs.drop3)} bp/月。'
    body=['# EP47 第 2 版执行报告',f'2026-12-01，北京时间。{primary_line}A、B 两阶段最低成交比例为 {fmt(100*prime.fill_ratio.min())}%。{summary}',
    '## L1　新增流动性特征是否提高费后收益',
    'A 用原 78 列。B 追加成交额波动、换手波动、Amihud 冲击的当日池内百分秩。B_raw 追加同三项原值。A_level 追加日均成交额、日均换手的百分秩。两段分别起账。1 bp 等于 0.01 个百分点。',
    table(['资本（万元）','对比','完整月','月均差 bp','95% 区间 bp','分段删三后 bp'],[[int(r.capital/1e4),r.comparison,r.n,fmt(r.bp),f'[{fmt(getattr(r,"lower",np.nan))}, {fmt(getattr(r,"upper",np.nan))}]' if r.complete else '仅描述',fmt(getattr(r,'drop3',np.nan))] for r in stats[(stats.pool=='300')&(stats.stage=='all')].itertuples()]),
    table(['500 万主账','区间','日数 / 应有','已估区间净收益','实付费用（元）','成交率','平均现金占比','主动 IR'],[[r.arm,r.seg,f'{r.days}/{r.expected_days}',fmt(r.net_return*100)+'%',fmt(r.fees_cny),fmt(r.fill_ratio*100)+'%',fmt(r.mean_cash_fraction*100)+'%',fmt(r.active_ir)] for r in s[(s.pool=='300')&(s.capital==5000000)].itertuples()]),
    '月度比较按同一历史段的两个普通月末估值。完整主账用段内连续三月块重抽样 10,000 次，种子 4601。成交率分母是取整前已轧差的计划外部金额。主动 IR 使用普通收盘到收盘的日主动收益。逐年表同时列出账户区间净收益、相同收盘起止日的指数和账户收益、最大回撤。[逐月配对](results/paired_monthly.csv) · [分段区间与删月日期](results/paired_statistics.csv) · [各档执行率](results/account_summary.csv) · [逐年收益和回撤](results/account_years.csv) · [逐日净值与基准](results/benchmark_daily.parquet)',
    f'在 {pd.read_parquet(OUT/"daily_ic_300.parquet").date.nunique():,} 个有效信号日，日均 H10 RankIC 为 A {fmt(ic.A,5)}、B {fmt(ic.B,5)}、B_raw {fmt(ic.B_raw,5)}、A_level {fmt(ic.A_level,5)}。月度配对统计按同段内标签成熟、信号交易日齐全的月份汇总。[日 RankIC、Pearson IC](results/daily_ic_300.parquet) · [成对 RankIC 区间](results/ic_monthly_paired_statistics.csv) · [逐股持仓和实付费用归因](results/l1_stock_daily_pnl.parquet) · [未成交机会损益](results/unfilled_h10_opportunity.parquet)',
    '![两段各自以五百万元起账](account_paths.png)']
    bridge=pd.read_csv(OUT/'legacy_bridge.csv');fold=pd.read_csv(OUT/'folds_300.csv')
    body+=['## F0　原始输入、换手分母与基线核验',
    f'原训练源从 2017 年开始，首个合资格周信号为 2017-04-07；登记提及的 2015–2016 年无原训练行。回看 20 个交易所日历格，每项至少 15 个可核实观测，当日有效截面至少 30 只。停牌与缺报价单列，复牌首日保留可核成交额与换手，排除跨停牌收益。普通日使用未复权相邻收盘；除权日用此前已发布的实施条款重建含现金、送转的总回报。条款不明、配股或未解释的复权因子跳变均排除该日收益。历史快照属于 Historical-proxy，公告日期只使用到前一日，缺少盘中首发时刻。',
    f'按季共享成熟样本，每折 {int(fold.training_rows.min()):,} 至 {int(fold.training_rows.max()):,} 行。基线分数最大误差 {fold.score_error.max():.2e}。两段 {bridge.days.sum():,} 个账户日、{bridge.targets_and_trade_rows.sum():,} 条目标／交易记录核平。逐袖现金最大绝对误差 {bridge.sleeve_cash_error.max():.2e}，总净值误差 {bridge.nav_error.max():.2e}。两倍秩映射的真实折预测最大误差 {fold.rank_mapping_prediction_error.max():.2e}。[逐折记录](results/folds_300.csv) · [旧账复现](results/legacy_bridge.csv)',
    '成交额原单位为元，输入按百万元计算。证券成交股数除以面板换手比例，和同日快照的流通股数相符。自由流通市值使用严格早于信号日、最多七个交易日的股本快照乘当日原收盘。金融与非金融的排名偏移只使用两种分母均可估的证券。原数据缺少逐日可追溯的央国企实控人标签，央国企拆分留缺。[换手分母核对](results/denominator_300.csv) · [每日训练覆盖](results/f0_coverage_300_train.csv) · [每日评分覆盖](results/f0_coverage_300_daily.csv) · [截面相关](results/f0_correlations_300_daily.csv) · [换手排名偏移](results/free_turnover_shift_300.csv)']
    hsum=h.groupby(['scheme','band','stratum']).agg(first=('pool_excess_0','mean'),last=('pool_excess_5','mean'),valid=('pool_excess_0','count'),index_dates=('index_excess_0','count'))
    body+=['## H1　前十名与第 11–30 名的收益路径',
    '下表给出相对同窗合资格股票等权收益的差值，单位 bp。先在信号日内对股票等权，再对有观测的信号日等权。低、中、高分别表示非流动性由低至高。指数超额只在三个可核开盘端点齐备时计算。',
    table(['分层','名次','非流动性','前五日 bp','后五日 bp','股票窗口日数','指数窗口日数'],[[scheme,band,level,fmt(row['first']*10000),fmt(row['last']*10000),int(row.valid),int(row.index_dates)] for (scheme,band,level),row in hsum.iterrows() if level!='missing']),
    '旧项目账逐日核对实际持仓的隔夜、日内损益和按单费用。续持时重置该批持仓的入组选股标签，逾期受阻仍记在原批次。机会损益仅作诊断，重复受阻的逐日机会额不能相加为账户收益。[逐股冻结名次与缺失原因](results/h1_cohorts.parquet) · [名次、分层、订单与费用](results/h1_orders.csv) · [实仓逐日归因](results/h1_actual_daily.parquet) · [两窗含指数的全部分层](results/h1_summary.csv)']
    mid=pd.read_parquet(OUT/'daily_ic_mid.parquet').groupby('arm').rankic.mean();pairs=pd.read_csv(OUT/'m1_summary.csv')
    body+=['## M1　行业内换股、中盘迁移与交互项',
    table(['换股子域','配对数','有 H10 的配对数','配对权重加权换入减换出 H10'],[[r.slice,r.pairs,r.known_h10,fmt(100*r.weighted_h10_spread,3)+'%'] for r in pairs.itertuples()]),
    '按同日、同一活跃袖的目标权重差，在当时申万一级行业内，以自由流通市值及 ADV 百分秩差各不超过 0.10 做无放回匹配。2021 年 12 月为申万版本切换未知区间。配对权重只覆盖成功匹配的换股，未匹配金额逐股列明。[逐对目标与成交](results/m1_pairs.parquet) · [未配预算和原因](results/m1_unmatched.parquet) · [每日覆盖](results/m1_coverage.csv)',
    table(['中证800剔除同日沪深300','有效完整月','月均费后差 bp','95% 区间 bp','日均 RankIC，A → B'],[[('直接迁移' if r.comparison.startswith('transfer') else '本域重训'),r.n,fmt(r.bp),f'[{fmt(getattr(r,"lower",np.nan))}, {fmt(getattr(r,"upper",np.nan))}]' if r.complete else '仅描述',f'{fmt(mid.transfer_A if r.comparison.startswith("transfer") else mid.A,5)} → {fmt(mid.transfer_B if r.comparison.startswith("transfer") else mid.B,5)}'] for r in stats[(stats.pool=='mid')&(stats.stage=='all')].itertuples()]),
    '中盘成员与沪深300按日核对，目标池内独立秩化。本域重训使用当时中盘池内成熟的周度 H10 标签。原登记的三个交互项另算日度 RankIC、同时控制 A 和 B 的偏 RankIC，并附控制两个乘数主效应的敏感性。该项没有资金账。[成员逐日审计](results/membership_mid.csv) · [中盘逐折与原值迁移尺度](results/folds_mid.csv) · [沪深300的交互项](results/interactions_300.csv) · [中盘交互项](results/interactions_mid.csv)']
    body+=['## 执行边界与复核',
    '人民币账各自反馈实际资金。外部买入按板块取整，科创板最低 200 股、其后以 1 股递增；主板与创业板 100 股。可卖零股按券商总库存清仓处理，内部按委托占比分摊。同券同日外部净额只计一次双边 3 bp、最低 5 元佣金，另计成交日过户费及卖出印花税。毛额现金股利按登记日持股确定，在除息日计入应收，在支付日收盘入可用现金；送转在上市日前计待到账市值，按券商总持股整股向下取整。内部整股及各笔费用按占比分配，余数采用最大余数法。现金不足时先缩减买单，整手约束仍导致超支时减少当袖金额最大的可成交买单。现金股利未模拟账户特有的持有期税收。未另行发出配股认购指令。正式停牌按上游估值口径沿用最近收盘至多 20 日，继续持有的证券缺少可核估值时按段截断。10 袖均从相同现金起账，未投入的余现收益为零。以上属于日线执行假设。',
    'E2b 使用本地补齐的 6 只股票、3 段历史试点的逐根五分钟量额。500 万元 A、B 合计 91,558 笔外部成交中，117 笔可核对开盘后前 5 分钟和前 15 分钟，占 0.128%。这些订单在 10% 参与率上限下均可按原成交股数执行。前 15 分钟以量额加权价计，相对 E2a 开盘成交，A 的覆盖订单成本增加 14.68 bp，B 的覆盖订单成本减少 12.64 bp；各自按覆盖成交金额加权。两臂涉及不同订单，不能由这两个数字推算整本账户的收益差。竞价量缺失，未另加竞价成交。[逐单 VWAP、TWAP 与容量](results/e2b_matched_orders.parquet) · [各臂两窗覆盖与价差](results/e2b_raw_windows.csv) · [另有日汇总的覆盖](results/e2b_coverage.csv) · [资金与费用核对](results/pnl_reconciliation.csv)',
    '执行顺序及可复现入口见 [执行说明](RUN.md)。[登记协议](../README.md) · [登记修订](../REVISION_2.md) · [逐项执行状态](run_register.csv) · [输入 SHA-256](input_sha256.csv) · [产物 SHA-256](artifact_sha256.csv)']
    month=pd.read_csv(OUT/'account_months.csv')
    month=month[(month.pool=='300')&(month.capital==5000000)].pivot(index=['seg','month'],columns='arm',values=['fee','gross','turnover'])
    delta=(month.xs('B',axis=1,level=1)-month.xs('A',axis=1,level=1)).mean()
    body.insert(body.index('## F0　原始输入、换手分母与基线核验'),f'完整月内，B 的实仓毛损益比 A 低 {fmt(-delta.gross*10000)} bp/月，交易费用少 {fmt(-delta.fee*10000)} bp/月，费后差为 {fmt((delta.gross-delta.fee)*10000)} bp/月。B 的成交率在第一段低于门槛，两段平均现金占比均高于 A。三档资金中，只有 2,000 万元档的 A、B 在两段都达到 90% 成交门槛。各档费后增量的区间都跨过零。')
    body.insert(body.index('## M1　行业内换股、中盘迁移与交互项'),'前十名中，价格冲击最高一档相对等权池在前五日为正，后五日转负；按纯成交额分层，最清淡一档也出现同方向变化。低冲击组的后五日仍为正。该比较按不同股票与信号日分组，不能把差异归因为冲击成本。')
    allmatched=pairs[pairs['slice']=='all'].iloc[0]
    sw=pd.read_csv(OUT/'m1_coverage.csv')
    body.insert(body.index('## 执行边界与复核'),f'行业内匹配覆盖累计增配权重的 {fmt(allmatched.matched_weight/sw.increase_weight.sum()*100)}%。可估配对的换入股 H10 平均优于换出股，但覆盖范围较窄。中盘两条轨道的费后均值均为负，沪深300与中盘的结果都未支持单独增加流动性列能提高实际费后收益的判断。')
    body.insert(-1,'完整性复核覆盖 28 本分段账。逐笔检验外部净成交股数、板块整手、佣金最低额、印花税切换日、过户费及资金核平。宝丰能源 2024-07-24 按实施公告披露的中小股东每股 0.3158 元入账；有多条实施记录时按经济条款去重，并核对开盘前除权参考。中盘池另有一条送转上市日未知，未中断任何实际持仓账。[逐账复核](results/independent_book_checks.csv) · [公司行动分歧](results/distribution_ambiguities.csv) · [分红原响应回执](dividend_receipts.csv)')
    reg=[('F0','EXECUTED_WITH_COVERAGE', '两池、训练及评分；2015–2016 无原训练行，实控人历史覆盖缺失'),('L1.bridge','PASS','A分数、名单、交易、逐袖现金净值、两种秩映射'),('L1.E2a','COMPLETE' if complete else 'PARTIAL_DATA',primary_line),('L1.sensitivity','COMPLETE' if s[s.pool=='300'].status.eq('complete').all() else 'PARTIAL_DATA','四臂及200万、2000万独立回流'),('L1.E2b','EXECUTED_MATCHED_RAW_5MIN','6只股票逐根五分钟量额，列前5/15分钟；竞价量缺失'),('H1','EXECUTED_WITH_COVERAGE','双轨三层、完整端点、实仓与自然队列'),('M1.1','EXECUTED_WITH_COVERAGE','申万一级双卡尺及余量'),('M1.2','COMPLETE' if s[s.pool=='mid'].status.eq('complete').all() else 'PARTIAL_DATA','直接迁移与本域重训三段'),('M1.3','COMPLETE','两池三个交互项及偏RankIC'),('decision','HISTORICAL_NOMINATION' if gate else 'NO_NOMINATION',summary)]
    reg.extend([('F0.paper_extensions','DEFERRED_IN_REGISTRATION','论文换手加权零交易与事件调整异常换手为登记列明的后续扩展'),('forward','NOT_TRIGGERED' if not gate else 'REQUIRES_SEPARATE_REVISION','本登记止于历史提名判定')])
    pd.DataFrame(reg,columns=['item','status','detail']).to_csv(RUN/'run_register.csv',index=False)
    gaps=s[s.status.ne('complete')]
    if len(gaps):body.insert(-1,table(['池','臂','起始资本','段','最后可估日','阻断证据'],[[r.pool,r.arm,r.capital,r.seg,r.last,r.status] for r in gaps.itertuples()]))
    (RUN/'REPORT.md').write_text('\n\n'.join(body)+'\n')
    fig,axes=plt.subplots(1,2,figsize=(10,4),layout='constrained')
    for seg,ax in enumerate(axes,1):
        for arm,clr in [('A','#35617b'),('B','#b05232')]:
            z=pd.read_parquet(OUT/f'books/300/{arm}/5000000/{seg}/daily.parquet')
            ax.plot(pd.to_datetime(z.date),z.nav/1e6,label=arm,lw=1.25,color=clr)
        ax.set_title('Segment '+str(seg));ax.grid(alpha=.22);ax.legend();ax.tick_params(axis='x',rotation=25)
    axes[0].set_ylabel('Account NAV (CNY million)');fig.savefig(RUN/'account_paths.png',dpi=150);plt.close(fig)
if __name__=='__main__':run()
