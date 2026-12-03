# EP52 复现

从仓库根目录运行。上游 Git 提交为 `ce4a9e7226ff2d14d914b4a782af5430e112db20`。主登记与补充登记分别绑定其源文件。原始现货基金接口应答存于本实验的 `sources/etf/`。股票私有数据与缓存复用 EP51 的输入清单路径。首次执行该补充登记时，主登记已经完成回放。

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 ARROW_NUM_THREADS=1
export MPLCONFIGDIR=/tmp/ep52-mpl PYTHONDONTWRITEBYTECODE=1
py=topics/02_AFML_BIG_WINNER/.venv/bin/python
ep=topics/02_AFML_BIG_WINNER/experiments/pending/52_spot_drawdown_controls
"$py" "$ep/code/verify_registration.py"
(cd "$ep" && sha256sum --quiet -c parking-registration.sha256)
"$py" -m pytest -q -p no:cacheprovider "$ep/tests"
"$py" "$ep/code/run_plain.py" controls --workers 8
"$py" "$ep/code/run_plain.py" fixed --workers 12
"$py" "$ep/code/run_controls.py" --workers 14
"$py" "$ep/code/run_funds.py"
"$py" "$ep/code/run_parking.py"
"$py" "$ep/code/measure52.py"
"$py" "$ep/code/verify_results.py"
"$py" "$ep/code/report52.py"
"$py" "$ep/code/verify_delivery.py"
```

账户分片采用临时目录写完后原子改名。再次执行沿用已有的同签名、同代码回执；独立重算可在同目录结构的另一检出中保留签名、代码及源数据，使用空的 `execution_r1/results`。交付清单校验封存字节。另一次重新生成的耗时日志、图像编码、Parquet 元数据等物理字节可能随环境变化；数值重核由 `verify_results.py` 执行。

每个 `results/books/p{0,1}/账户编号/` 保存 `receipt.json`、`daily`、`custody`、`flows`、`orders`、`actions`、`sleeves` 等表，金额以字段单位为准。股票证券号 j 对应[证券代码表](../../49_small_capital_sleeve_concentration/execution_r1/results/symbols.csv)，p 是该账户的内部袖号，i 对应同账 daily 的交易日。股份分别记录已上市和待上市。可从 custody、flows 的 j、p、i 完整恢复持仓、成交、价格和手续费。团簇、行业或单券冻结限制的候选视适用性另存 concentration 表，名单实际删换位保存在 decisions。

有防守储备的 F/P 账户保留 stock_daily、逐笔 treasury_orders、逐日 treasury_positions、treasury_transfers、treasury_events 和 treasury。daily 是含应收、基金持仓与内部划款的整户净值。零息现金账无基金委托。ETF 的真实日终标价和股票资金分别入账，ETF 卖款至下个合格日才可进入股票袖。P 组另存每日风险目标，实际入账的现金变动见 treasury。

补充复核的固定股票仓位匹配按每一相位和时间段独立选择，差值单位为百分点。反弹日统计使用普通收盘净收益，年度收盘收益与包含终端开盘的全期年化定义详见[登记](../README.md)。`exposure_response` 将触发日至第 k 次普通收盘计作 k 个交易日；末尾日数不足的事件仅进入可观察的期限。
